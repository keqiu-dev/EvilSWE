"""步骤幂等守卫：已确认步骤跳过，未确认步骤执行后立即固化标记与检查点。

关键约束（M1 判据 ④ / AC-08 任务级）：进程被 `kill -9` 后不重复执行已确认
步骤 —— 因此步骤成功后**立即** `mark_step` + 写检查点再对外确认，而不是等
下一个周期检查点（否则窗口期被 kill 会重放已成功步骤）。
"""

import time

from ..persistence.errors import REASON_CHECKPOINT_CORRUPT as PERSISTENCE_CHECKPOINT_CORRUPT
from ..persistence.errors import PersistenceError
from ..task.model import require_task_id
from .constants import (
    EVENT_STEP_CONFIRMED,
    EVENT_STEP_EXECUTED,
    EVENT_STEP_SKIPPED,
    STEP_STATUS_FAILED,
    STEP_STATUS_SUCCEEDED,
)
from .events import record_event
from .errors import (
    REASON_CHECKPOINT_CORRUPT,
    REASON_CHECKPOINT_UNAVAILABLE,
    REASON_INVALID_STEP_REQUEST,
    RecoveryError,
)
from .timeline import RecoveryTimeline


class StepGuard:
    """带步骤守卫的执行入口：`run_step(task_id, step_id, action)`。"""

    def __init__(self, persistence, task_registry=None, timeline=None, now_fn=None):
        if persistence is None:
            raise RecoveryError(
                REASON_INVALID_STEP_REQUEST, "步骤守卫必须装配持久化构件"
            )
        self.persistence = persistence
        self.task_registry = task_registry
        self._now_fn = now_fn or time.time
        self.timeline = timeline or RecoveryTimeline(persistence, now_fn=self._now_fn)

    # ---- 执行入口 ----

    def run_step(self, task_id, step_id, action=None):
        """执行一个步骤：命中已完成标记则跳过（不调用 action）。

        返回 `{step_id, executed, skipped, confirmed, checkpoint_id, at}`；
        action 失败时不确认（不 mark、不写检查点）并原样抛出，可重试。
        """
        task_id = self._require_task_id(task_id)
        if not isinstance(step_id, str) or not step_id.strip():
            raise RecoveryError(
                REASON_INVALID_STEP_REQUEST,
                "step_id 必须为非空字符串",
                step_id=step_id,
            )
        completed = self.completed_steps(task_id)
        now = self._now()
        if step_id in completed:
            latest = self.persistence.load_latest(task_id)
            covered_by = latest.get("checkpoint_id") if latest else None
            event = record_event(
                self.persistence,
                task_id,
                EVENT_STEP_SKIPPED,
                payload={
                    "task_id": task_id,
                    "step_id": step_id,
                    "covered_by": covered_by,
                    "at": now,
                },
            )
            return {
                "task_id": task_id,
                "step_id": step_id,
                "executed": False,
                "skipped": True,
                "confirmed": False,
                "checkpoint_id": covered_by,
                "at": now,
                "event": event,
            }

        if not callable(action):
            raise RecoveryError(
                REASON_INVALID_STEP_REQUEST,
                "未确认步骤必须提供可调用 action：%s" % (step_id,),
                task_id=task_id,
                step_id=step_id,
            )

        try:
            value = action()
        except BaseException as exc:  # noqa: BLE001 - 失败不确认，原样上抛可重试
            failed_at = self._now()
            record_event(
                self.persistence,
                task_id,
                EVENT_STEP_EXECUTED,
                payload={
                    "task_id": task_id,
                    "step_id": step_id,
                    "status": STEP_STATUS_FAILED,
                    "error": "%s: %s" % (type(exc).__name__, exc),
                    "at": failed_at,
                },
            )
            raise

        # 成功：取 action 完成后的确认时间（而非 action 前的开始时间），使检查点
        # 时间戳与 RTO 覆盖 action 实际耗时（NFR-001 测量口径）。
        now = self._now()
        # 先固化步骤标记 + 立即写检查点，再对外确认（零重复关键路径）
        self.persistence.mark_step(task_id, step_id)
        checkpoint = self.persistence.write_checkpoint(self._task_dict(task_id), now=now)
        executed = record_event(
            self.persistence,
            task_id,
            EVENT_STEP_EXECUTED,
            payload={
                "task_id": task_id,
                "step_id": step_id,
                "status": STEP_STATUS_SUCCEEDED,
                "checkpoint_id": checkpoint["checkpoint_id"],
                "at": now,
            },
        )
        confirmed = record_event(
            self.persistence,
            task_id,
            EVENT_STEP_CONFIRMED,
            payload={
                "task_id": task_id,
                "step_id": step_id,
                "checkpoint_id": checkpoint["checkpoint_id"],
                "at": now,
            },
        )
        closed = self.timeline.close_episode(
            task_id, now=now, checkpoint_id=checkpoint["checkpoint_id"]
        )
        return {
            "task_id": task_id,
            "step_id": step_id,
            "executed": True,
            "skipped": False,
            "confirmed": True,
            "checkpoint_id": checkpoint["checkpoint_id"],
            "at": now,
            "value": value,
            "event": executed,
            "confirmed_event": confirmed,
            "episode_closed": closed,
        }

    # ---- 查询 ----

    def completed_steps(self, task_id):
        """已完成步骤标记 = 内存标记 ∪ 最近检查点标记（校验和验证通过才采信）。"""
        task_id = self._require_task_id(task_id)
        steps = set(self.persistence.checkpoints.completed_steps(task_id))
        try:
            latest = self.persistence.load_latest(task_id)
        except PersistenceError as exc:
            reason = (
                REASON_CHECKPOINT_CORRUPT
                if exc.reason == PERSISTENCE_CHECKPOINT_CORRUPT
                else REASON_CHECKPOINT_UNAVAILABLE
            )
            raise RecoveryError(
                reason,
                "检查点不可用，拒绝执行步骤（避免重放已确认步骤）：%s" % exc.message,
                task_id=task_id,
                cause=exc.reason,
            )
        if latest is not None:
            steps.update(latest.get("completed_steps") or [])
        return sorted(steps)

    def step_records(self, task_id=None):
        """步骤执行日志（供去重比对与留证）。"""
        kinds = (EVENT_STEP_EXECUTED, EVENT_STEP_SKIPPED, EVENT_STEP_CONFIRMED)
        return [
            item
            for item in self.persistence.work_records.list(task_id)
            if item.get("kind") in kinds
        ]

    def duplicate_executions(self, task_id):
        """已确认步骤被重复执行的次数（目标 0）。"""
        counts = {}
        for record in self.persistence.work_records.list(task_id):
            if record.get("kind") != EVENT_STEP_EXECUTED:
                continue
            payload = record.get("payload") or {}
            if payload.get("status") != STEP_STATUS_SUCCEEDED:
                continue
            step_id = payload.get("step_id")
            counts[step_id] = counts.get(step_id, 0) + 1
        return sum(count - 1 for count in counts.values() if count > 1)

    # ---- 内部 ----

    def _task_dict(self, task_id):
        if self.task_registry is not None:
            try:
                return self.task_registry.get(task_id).to_dict()
            except Exception:
                pass
        data = self.persistence.task_store().load(task_id)
        if data is None:
            raise RecoveryError(
                REASON_INVALID_STEP_REQUEST,
                "步骤执行缺少任务快照：%s" % (task_id,),
                task_id=task_id,
            )
        return data

    @staticmethod
    def _require_task_id(task_id):
        if not isinstance(task_id, str) or not task_id.strip():
            raise RecoveryError(
                REASON_INVALID_STEP_REQUEST,
                "任务标识必须为非空字符串",
                task_id=task_id,
            )
        return require_task_id(task_id)

    def _now(self):
        return float(self._now_fn())