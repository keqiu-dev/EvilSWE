"""恢复编排：最近检查点恢复上下文、沿用原 task_id 重新入队、阻塞落态。

恢复语义归属微核（ADR-0001）：内核在启动扫描或监督者上报后调用 `recover()`
把中断任务从最近检查点拉回可续跑状态；不可恢复路径一律落 `blocked` 并带
原因码 + 责任部门（NFR-009），任务不丢（ADR-0002 实例重建语义）。
"""

import time

from ..identity.constants import STATUS_RESUMED, STATUS_STARTED
from ..identity.errors import IdentityError
from ..persistence.errors import PersistenceError
from ..task.constants import (
    BLOCK_REASON_CHECKPOINT_UNAVAILABLE,
    BLOCK_REASON_IDENTITY_UNAVAILABLE,
    BLOCK_REASON_INTERRUPTION_RECOVERY,
    BLOCK_REASON_RESOURCE_EXHAUSTED,
    REASON_DEPARTMENTS,
    STATUS_BLOCKED,
    STATUS_CREATED,
    STATUS_PAUSED,
    STATUS_PENDING_CLAIM,
    STATUS_RUNNING,
    TERMINAL_STATES,
)
from ..task.errors import (
    REASON_IDENTITY_NOT_ACTIVE,
    REASON_INVALID_WORKER_ID,
    REASON_PLATFORM_CAPACITY,
    REASON_PROJECT_CAPACITY,
    REASON_TERMINAL_STATE,
    REASON_WORKER_MISMATCH,
    REASON_WORKER_NOT_FOUND,
    TaskError,
)
from .constants import (
    EVENT_INTERRUPTION_DETECTED,
    EVENT_RECOVERY_BLOCKED,
    EVENT_RECOVERY_COMPLETED,
    EVENT_RECOVERY_STARTED,
    INTERRUPTION_UNKNOWN,
    RECOVERY_STATUS_BLOCKED,
    RECOVERY_STATUS_NOT_RECOVERED,
    RECOVERY_STATUS_RECOVERING,
)
from .errors import (
    REASON_INVALID_RECOVERY_REQUEST,
    REASON_RECOVERY_NOT_AVAILABLE,
    RecoveryError,
)
from .events import ordered_events, record_event
from .timeline import RecoveryTimeline

MISSING_CHECKPOINT_DETAIL = "checkpoint_missing"

_ACTIVE_IDENTITY_STATUSES = (STATUS_STARTED, STATUS_RESUMED)
_CAPACITY_REASONS = (REASON_PLATFORM_CAPACITY, REASON_PROJECT_CAPACITY)
_IDENTITY_REASONS = (
    REASON_WORKER_NOT_FOUND,
    REASON_IDENTITY_NOT_ACTIVE,
    REASON_WORKER_MISMATCH,
    REASON_INVALID_WORKER_ID,
)


class RecoveryManager:
    """任务级恢复门面：`recover()` / `recover_interrupted()` 与恢复链路查询。"""

    def __init__(
        self,
        persistence,
        task_registry=None,
        identity_registry=None,
        detector=None,
        timeline=None,
        now_fn=None,
    ):
        if persistence is None:
            raise RecoveryError(
                REASON_INVALID_RECOVERY_REQUEST, "恢复编排必须装配持久化构件"
            )
        self.persistence = persistence
        self.task_registry = task_registry
        self.identity_registry = identity_registry
        self._now_fn = now_fn or time.time
        self.timeline = timeline or RecoveryTimeline(persistence, now_fn=self._now_fn)
        if detector is None:
            from .detector import InterruptionDetector

            detector = InterruptionDetector(
                persistence, task_registry=task_registry, now_fn=self._now_fn
            )
        self.detector = detector
        self._contexts = {}

    # ---- 查询 ----

    def recovery_events(self, task_id=None):
        return self.timeline.recovery_events(task_id)

    def context_of(self, task_id):
        return self._contexts.get(task_id)

    # ---- 恢复入口 ----

    def recover(self, task_id, actor="kernel"):
        """从最近检查点恢复一个中断任务，沿用原 task_id 重新入队。

        返回结构化结果：`{recovered, status, task_id, context|reason_code, ...}`；
        终态任务不进入恢复（返回 `status=not_recovered` 且不写恢复事件）。
        """
        task = self._load_task(task_id)
        if task is None:
            raise RecoveryError(
                REASON_INVALID_RECOVERY_REQUEST,
                "任务不存在：%s" % (task_id,),
                task_id=task_id,
            )
        if task.status in TERMINAL_STATES:
            return {
                "recovered": False,
                "status": RECOVERY_STATUS_NOT_RECOVERED,
                "reason": "terminal_state",
                "task_id": task_id,
                "task_status": task.status,
            }

        interruption = self._ensure_interruption(task_id)
        started_event = self._open_started_event(task_id) or self._write_started(
            task_id, task.status, interruption
        )

        checkpoint = self._load_checkpoint(task_id)
        if isinstance(checkpoint, dict) and "blocked" in checkpoint:
            return self._block(
                task_id,
                BLOCK_REASON_CHECKPOINT_UNAVAILABLE,
                detail=checkpoint["blocked"],
            )
        if checkpoint is None:
            return self._block(
                task_id,
                BLOCK_REASON_CHECKPOINT_UNAVAILABLE,
                detail=MISSING_CHECKPOINT_DETAIL,
            )

        snapshot_task = checkpoint.get("task") or {}
        # 检查点可能早于认领（快照 assignee 为空）：身份以任务当前绑定为准，
        # 检查点只提供进度/产物/步骤这类「只能前进」的状态
        assignee = snapshot_task.get("assignee") or task.assignee
        identity, identity_error = self._identity_context(assignee)
        if identity_error is not None:
            return self._block(
                task_id, BLOCK_REASON_IDENTITY_UNAVAILABLE, detail=identity_error
            )

        context = self._build_context(
            task_id, interruption, checkpoint, identity, started_event
        )
        if not (context["task"] or {}).get("assignee"):
            context["task"]["assignee"] = identity["worker_id"]
        try:
            task_status = self._requeue(task_id, context, actor=actor)
        except TaskError as exc:
            reason_code, detail = self._block_reason_for(exc)
            if reason_code is None:
                return {
                    "recovered": False,
                    "status": RECOVERY_STATUS_NOT_RECOVERED,
                    "reason": "terminal_state",
                    "task_id": task_id,
                    "task_status": task.status,
                }
            return self._block(task_id, reason_code, detail=detail)

        context["task_status"] = task_status
        self._record_recovered_heartbeat(task_id, started_event, identity)
        self._contexts[task_id] = context
        return {
            "recovered": True,
            "status": RECOVERY_STATUS_RECOVERING,
            "task_id": task_id,
            "checkpoint_id": context["checkpoint_id"],
            "task_status": task_status,
            "context": context,
            "events": {
                "interruption": interruption,
                "recovery_started": started_event,
            },
        }

    def recover_interrupted(self, now=None):
        """启动路径：扫描运行中任务并逐个恢复（事件可见延迟 ≤30 s）。"""
        detected = self.detector.scan(now=now)
        results = []
        seen = set()
        for event in detected:
            task_id = (event.get("payload") or {}).get("task_id")
            if task_id is None or task_id in seen:
                continue
            seen.add(task_id)
            results.append(self.recover(task_id))
        return results

    # ---- 内部：事件 ----

    def _record_recovered_heartbeat(self, task_id, started_event, identity):
        """恢复成功即登记新执行实例心跳，作为后续中断检测基线。"""
        event = started_event or {}
        payload = event.get("payload") or {}
        anchor = event.get("record_id") or payload.get("seq") or self._now()
        self.detector.record_heartbeat(
            task_id,
            instance_id="recovered-%s" % (anchor,),
            worker_id=(identity or {}).get("worker_id"),
            at=self._now(),
        )

    def _open_started_event(self, task_id):
        """当前未收口的 `recovery_started` 事件（有则复用，不重复记账）。"""
        records = ordered_events(self.persistence, task_id)
        open_event = None
        for record in records:
            kind = record.get("kind")
            if kind == EVENT_RECOVERY_STARTED:
                open_event = record
            elif kind == EVENT_INTERRUPTION_DETECTED:
                # 新一次中断：上一条 recovery_started 属于上一个 episode，不得
                # 跨 episode 复用，否则「恢复中再次中断」的第 2 个 episode 无开始时间。
                open_event = None
            elif kind in (EVENT_RECOVERY_BLOCKED, EVENT_RECOVERY_COMPLETED):
                open_event = None
        return open_event

    def _write_started(self, task_id, previous_status, interruption):
        payload = {
            "task_id": task_id,
            "previous_status": previous_status,
            "started_at": self._now(),
            "checkpoint_id": None,
        }
        if interruption is not None:
            payload.update(
                {
                    "reason_code": interruption["payload"].get("reason_code"),
                    "interrupted_at": interruption["payload"].get("interrupted_at"),
                    "detected_at": interruption["payload"].get("detected_at"),
                }
            )
        return record_event(
            self.persistence, task_id, EVENT_RECOVERY_STARTED, payload=payload
        )

    def _ensure_interruption(self, task_id):
        """取最近一次中断事件；缺失时补记 `unknown_interruption`（留证优先）。"""
        interruption = self.detector.latest_interruption(task_id)
        if interruption is not None:
            return interruption
        self.detector.report_interruption(
            task_id, reason_code=INTERRUPTION_UNKNOWN, detected_at=self._now()
        )
        return self.detector.latest_interruption(task_id)

    # ---- 内部：检查点 ----

    def _load_checkpoint(self, task_id):
        """读最近检查点；损坏返回阻塞标记（不覆盖任务库），缺失返回 None。"""
        try:
            return self.persistence.recover(task_id)
        except PersistenceError as exc:
            return {"blocked": exc.reason}

    # ---- 内部：身份 ----

    def _identity_context(self, worker_id):
        """身份与 SOUL 版本引用（缺失/不可读返回原因码，由调用方落 blocked）。"""
        if not isinstance(worker_id, str) or not worker_id.strip():
            return None, "identity_missing"
        if self.identity_registry is None:
            return None, "identity_registry_missing"
        try:
            profile = self.identity_registry.get(worker_id)
        except IdentityError as exc:
            return None, exc.reason
        if profile.status not in _ACTIVE_IDENTITY_STATUSES:
            # FR-2.3：paused / exited / reclaimed 等不可认领状态不得续跑
            return None, REASON_IDENTITY_NOT_ACTIVE
        return (
            {
                "worker_id": profile.worker_id,
                "status": profile.status,
                "department": profile.attributes.get("department"),
                "role": profile.attributes.get("role"),
                "level": profile.attributes.get("level"),
            },
            None,
        )

    # ---- 内部：上下文 ----

    def _build_context(self, task_id, interruption, checkpoint, identity, started_event):
        return {
            "task_id": task_id,
            "checkpoint_id": checkpoint.get("checkpoint_id"),
            "checkpoint_seq": checkpoint.get("seq"),
            "checkpoint_at": checkpoint.get("at"),
            "checkpoint_timestamp": checkpoint.get("timestamp"),
            "checkpoint_interval_seconds": checkpoint.get("interval_seconds"),
            "interruption": {
                "reason_code": (interruption or {}).get("payload", {}).get("reason_code"),
                "interrupted_at": (interruption or {}).get("payload", {}).get("interrupted_at"),
                "detected_at": (interruption or {}).get("payload", {}).get("detected_at"),
                "instance_id": (interruption or {}).get("payload", {}).get("instance_id"),
                "heartbeat_at": (interruption or {}).get("payload", {}).get("heartbeat_at"),
            },
            "identity": identity,
            "soul_reference": self._soul_reference(identity),
            "task": dict(checkpoint.get("task") or {}),
            "completed_steps": list(checkpoint.get("completed_steps") or []),
            "artifact_refs": list(checkpoint.get("artifact_refs") or []),
            "recovery_started_at": (started_event or {}).get("payload", {}).get("started_at"),
            "status": RECOVERY_STATUS_RECOVERING,
        }

    def _soul_reference(self, identity):
        if self.identity_registry is None or identity is None:
            return None
        try:
            return self.identity_registry.get_soul_reference(identity["worker_id"])
        except IdentityError:
            return None

    # ---- 内部：续跑入队 ----

    def _requeue(self, task_id, context, actor="kernel"):
        """沿用原 task_id 经既有任务 API 重新入队，返回入队后的任务状态。"""
        if self.task_registry is None:
            raise RecoveryError(
                REASON_RECOVERY_NOT_AVAILABLE,
                "恢复编排未装配任务注册表，无法续跑入队",
                task_id=task_id,
            )
        task = self._load_task(task_id)
        worker_id = (context.get("identity") or {}).get("worker_id")
        if task.status == STATUS_RUNNING:
            # 进程已死但任务表仍 running：先 pause 释放运行槽，再 resume 重新占槽
            self.task_registry.pause(
                task_id, actor=actor, reason="interruption_interrupt"
            )
            self.task_registry.resume(
                task_id, actor=actor, reason="recovery_resume"
            )
        elif task.status in (STATUS_PAUSED, STATUS_BLOCKED):
            self.task_registry.resume(task_id, actor=actor, reason="recovery_resume")
        elif task.status == STATUS_PENDING_CLAIM:
            self.task_registry.claim(
                task_id, worker_id, actor=actor, reason="recovery_claim"
            )
        elif task.status == STATUS_CREATED:
            self.task_registry.publish(task_id, actor=actor)
            self.task_registry.claim(
                task_id, worker_id, actor=actor, reason="recovery_claim"
            )
        else:
            raise TaskError(
                REASON_TERMINAL_STATE,
                "任务状态不可续跑：%s" % task.status,
                task_id=task_id,
                status=task.status,
            )
        return self._load_task(task_id).status

    @staticmethod
    def _block_reason_for(exc):
        """任务异常 → (阻塞原因码, 留证 detail)；None 表示终态不恢复。"""
        if exc.reason in _CAPACITY_REASONS:
            return BLOCK_REASON_RESOURCE_EXHAUSTED, exc.reason
        if exc.reason in _IDENTITY_REASONS:
            return BLOCK_REASON_IDENTITY_UNAVAILABLE, exc.reason
        if exc.reason == REASON_TERMINAL_STATE:
            return None, exc.reason
        return BLOCK_REASON_INTERRUPTION_RECOVERY, exc.reason

    # ---- 内部：阻塞 ----

    def _block(self, task_id, reason_code, detail=""):
        """落 blocked（原因码 + 责任部门）并写 `recovery_blocked` 事件。"""
        department = REASON_DEPARTMENTS.get(reason_code, "operations")
        transition_error = None
        task = self._load_task(task_id)
        if task is not None and task.status != STATUS_BLOCKED:
            try:
                if self.task_registry is None:
                    raise RecoveryError(
                        REASON_INVALID_RECOVERY_REQUEST, "未装配任务注册表"
                    )
                self.task_registry.block(
                    task_id,
                    reason_code=reason_code,
                    responsible_department=department,
                    actor="kernel",
                    detail=detail or reason_code,
                    kernel_actor=True,
                )
            except (TaskError, RecoveryError) as exc:
                transition_error = exc.reason
        payload = {
            "task_id": task_id,
            "reason_code": reason_code,
            "responsible_department": department,
            "detail": detail,
            "blocked_at": self._now(),
        }
        if transition_error is not None:
            payload["transition_error"] = transition_error
        event = record_event(
            self.persistence, task_id, EVENT_RECOVERY_BLOCKED, payload=payload
        )
        current = self._load_task(task_id)
        return {
            "recovered": False,
            "status": RECOVERY_STATUS_BLOCKED,
            "task_id": task_id,
            "reason_code": reason_code,
            "responsible_department": department,
            "detail": detail,
            "task_status": current.status if current is not None else None,
            "event": event,
        }

    # ---- 内部：通用 ----

    def _load_task(self, task_id):
        if not isinstance(task_id, str) or not task_id.strip():
            raise RecoveryError(
                REASON_INVALID_RECOVERY_REQUEST,
                "任务标识必须为非空字符串",
                task_id=task_id,
            )
        if self.task_registry is not None:
            try:
                return self.task_registry.get(task_id)
            except TaskError:
                return None
        data = self.persistence.task_store().load(task_id)
        if data is None:
            return None
        from ..task.model import Task

        return Task.from_dict(data)

    def _now(self):
        return float(self._now_fn())


__all__ = ["MISSING_CHECKPOINT_DETAIL", "RecoveryManager"]