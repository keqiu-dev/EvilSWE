"""中断检测：心跳登记、实例失联标记、running 任务扫描与监督者上报。

检测结果一律落 `work_records`（`kind=heartbeat` / `interruption_detected`），
不改单库 schema；事件按 (task_id, instance_id, 中断时间) 幂等去重，
重复登记/重复扫描不会膨胀事件集（NFR-009 可观测口径）。
"""

import time

from ..persistence.errors import PersistenceError
from ..task.constants import STATUS_RUNNING
from ..task.model import require_task_id
from .constants import (
    DETECTION_SCAN_INTERVAL_SECONDS,
    EVENT_HEARTBEAT,
    EVENT_INTERRUPTION_DETECTED,
    HEARTBEAT_TIMEOUT_SECONDS,
    INTERRUPTION_HEARTBEAT_TIMEOUT,
    INTERRUPTION_INSTANCE_LOST,
    INTERRUPTION_REASON_CODES,
    INTERRUPTION_UNKNOWN,
)
from .events import ordered_events, record_event
from .errors import (
    REASON_INVALID_INTERRUPTION_REASON,
    REASON_INVALID_RECOVERY_REQUEST,
    RecoveryError,
)


class InterruptionDetector:
    """中断检测门面：心跳 + 扫描 + 上报，无状态机副作用（只写事件）。

    内核启动即调用 `scan()` 一次，之后按 ≤`DETECTION_SCAN_INTERVAL_SECONDS`
    的周期重复扫描；监督者观察到执行进程死亡时调用 `report_interruption()`。
    """

    def __init__(
        self,
        persistence,
        task_registry=None,
        now_fn=None,
        heartbeat_timeout=HEARTBEAT_TIMEOUT_SECONDS,
        scan_interval=DETECTION_SCAN_INTERVAL_SECONDS,
    ):
        if not isinstance(heartbeat_timeout, (int, float)) or heartbeat_timeout <= 0:
            raise RecoveryError(
                REASON_INVALID_RECOVERY_REQUEST,
                "心跳阈值必须为正数：%r" % (heartbeat_timeout,),
                heartbeat_timeout=heartbeat_timeout,
            )
        self.persistence = persistence
        self.task_registry = task_registry
        self._now_fn = now_fn or time.time
        self.heartbeat_timeout = float(heartbeat_timeout)
        self.scan_interval = float(scan_interval)
        # 已判失联的实例（实例级证据：不再等待该实例的任何心跳）
        self._lost_instances = {}

    # ---- 心跳 ----

    def record_heartbeat(self, task_id, instance_id, worker_id=None, at=None):
        """登记一次任务心跳；同一 (task_id, instance_id, 心跳时间) 幂等。"""
        task_id = require_task_id(task_id)
        if not isinstance(instance_id, str) or not instance_id.strip():
            raise RecoveryError(
                REASON_INVALID_RECOVERY_REQUEST,
                "心跳必须携带非空 instance_id",
                instance_id=instance_id,
            )
        heartbeat_at = self._timestamp(at)
        existing = self._heartbeats(task_id)
        for record in existing:
            payload = record.get("payload") or {}
            if (
                payload.get("instance_id") == instance_id
                and payload.get("heartbeat_at") == heartbeat_at
            ):
                return record
        return record_event(
            self.persistence,
            task_id,
            EVENT_HEARTBEAT,
            payload={
                "task_id": task_id,
                "instance_id": instance_id,
                "worker_id": worker_id,
                "heartbeat_at": heartbeat_at,
            },
        )

    def latest_heartbeat(self, task_id):
        """返回该任务最新一次心跳记录（无心跳返回 None）。"""
        task_id = require_task_id(task_id)
        heartbeats = self._heartbeats(task_id)
        if not heartbeats:
            return None
        return max(heartbeats, key=lambda item: (item.get("payload") or {}).get("heartbeat_at", 0.0))

    # ---- 实例失联 ----

    def mark_instance_lost(self, instance_id, at=None):
        """标记实例失联（实例级证据，优先于心跳超时判定）。"""
        if not isinstance(instance_id, str) or not instance_id.strip():
            raise RecoveryError(
                REASON_INVALID_RECOVERY_REQUEST,
                "失联实例标识必须为非空字符串",
                instance_id=instance_id,
            )
        lost_at = self._timestamp(at)
        self._lost_instances[instance_id] = lost_at
        return {"instance_id": instance_id, "lost_at": lost_at}

    def is_instance_lost(self, instance_id):
        return instance_id in self._lost_instances

    # ---- 扫描 ----

    def scan(self, now=None):
        """扫描 running 任务并写入中断事件；返回本次新检测到的事件列表。

        判定优先级：实例失联 > 心跳超时 > 无心跳（unknown_interruption）；
        存活任务不产生事件。重复扫描按事件幂等去重。
        """
        scan_at = self._timestamp(now)
        detected = []
        for task in self._running_tasks():
            latest = self.latest_heartbeat(task.get("task_id"))
            verdict = self._verdict(latest, scan_at)
            if verdict is None:
                continue
            reason_code, interrupted_at, heartbeat_at, instance_id = verdict
            event = self.report_interruption(
                task.get("task_id"),
                reason_code=reason_code,
                instance_id=instance_id,
                detected_at=scan_at,
                interrupted_at=interrupted_at,
                heartbeat_at=heartbeat_at,
                task_status=task.get("status"),
            )
            if event is not None:
                detected.append(event)
        return detected

    def start(self, now=None):
        """内核启动路径：立即扫描一次（保证事件可见延迟 ≤30 s）。"""
        return self.scan(now=now)

    # ---- 上报 ----

    def report_interruption(
        self,
        task_id,
        reason_code,
        instance_id=None,
        detected_at=None,
        interrupted_at=None,
        heartbeat_at=None,
        task_status=None,
    ):
        """写一条 `interruption_detected` 事件（按中断时间幂等）；重复返回 None。"""
        task_id = require_task_id(task_id)
        if reason_code not in INTERRUPTION_REASON_CODES:
            raise RecoveryError(
                REASON_INVALID_INTERRUPTION_REASON,
                "中断原因码不在闭集内：%r" % (reason_code,),
                reason_code=reason_code,
                allowed=list(INTERRUPTION_REASON_CODES),
            )
        detected = self._timestamp(detected_at)
        latest = self.latest_heartbeat(task_id)
        if heartbeat_at is None and latest is not None:
            heartbeat_at = (latest.get("payload") or {}).get("heartbeat_at")
        if instance_id is None and latest is not None:
            instance_id = (latest.get("payload") or {}).get("instance_id")
        if interrupted_at is None:
            interrupted_at = (
                heartbeat_at if heartbeat_at is not None else detected
            )
        interrupted_at = self._timestamp(interrupted_at)
        if detected < interrupted_at:
            detected = interrupted_at
        for record in self.interruptions(task_id):
            payload = record.get("payload") or {}
            if (
                payload.get("instance_id") == instance_id
                and payload.get("interrupted_at") == interrupted_at
            ):
                return None
            # 无心跳证据（heartbeat_at=None）时中断时间取检测时间，重复扫描会
            # 得到不同 interrupted_at；此类条件没有新证据，按 (原因码, 实例) 幂等
            if (
                heartbeat_at is None
                and payload.get("heartbeat_at") is None
                and payload.get("reason_code") == reason_code
                and payload.get("instance_id") == instance_id
            ):
                return None
        if task_status is None:
            task_status = self._task_status(task_id)
        return record_event(
            self.persistence,
            task_id,
            EVENT_INTERRUPTION_DETECTED,
            payload={
                "task_id": task_id,
                "reason_code": reason_code,
                "instance_id": instance_id,
                "worker_id": self._worker_of(latest),
                "interrupted_at": interrupted_at,
                "detected_at": detected,
                "heartbeat_at": heartbeat_at,
                "status_before": task_status,
            },
        )

    # ---- 查询 ----

    def interruptions(self, task_id=None):
        """中断事件查询（可按任务过滤），按中断时间升序。"""
        events = ordered_events(self.persistence, task_id, kinds=(EVENT_INTERRUPTION_DETECTED,))
        events.sort(
            key=lambda item: (item.get("payload") or {}).get("interrupted_at", 0.0)
        )
        return events

    def latest_interruption(self, task_id):
        events = self.interruptions(task_id)
        return events[-1] if events else None

    # ---- 内部 ----

    def _timestamp(self, value):
        return float(value if value is not None else self._now_fn())

    def _verdict(self, latest, scan_at):
        """判定一次中断；存活返回 None。"""
        if latest is None:
            return INTERRUPTION_UNKNOWN, scan_at, None, None
        payload = latest.get("payload") or {}
        heartbeat_at = payload.get("heartbeat_at")
        instance_id = payload.get("instance_id")
        if self.is_instance_lost(instance_id):
            return INTERRUPTION_INSTANCE_LOST, heartbeat_at, heartbeat_at, instance_id
        threshold_crossed_at = heartbeat_at + self.heartbeat_timeout
        if scan_at >= threshold_crossed_at:
            return (
                INTERRUPTION_HEARTBEAT_TIMEOUT,
                threshold_crossed_at,
                heartbeat_at,
                instance_id,
            )
        return None

    def _heartbeats(self, task_id):
        heartbeats = ordered_events(self.persistence, task_id, kinds=(EVENT_HEARTBEAT,))
        heartbeats.sort(key=lambda item: (item.get("payload") or {}).get("heartbeat_at", 0.0))
        return heartbeats

    @staticmethod
    def _worker_of(heartbeat_record):
        if heartbeat_record is None:
            return None
        return (heartbeat_record.get("payload") or {}).get("worker_id")

    def _running_tasks(self):
        if self.task_registry is not None:
            tasks = self.task_registry.list(status=STATUS_RUNNING)
            return [task.to_dict() for task in tasks]
        try:
            store_values = self.persistence.store.list_values("tasks")
        except PersistenceError:
            return []
        return [task for task in store_values if task.get("status") == STATUS_RUNNING]

    def _task_status(self, task_id):
        if self.task_registry is not None:
            try:
                return self.task_registry.get(task_id).status
            except Exception:
                return None
        try:
            data = self.persistence.task_store().load(task_id)
        except Exception:
            return None
        return data.get("status") if data else None