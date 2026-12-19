"""恢复时间线：中断-恢复 episode 聚合、RTO 统计、检查点序列与留证查询。

只读门面：输入为 `work_records`（心跳/中断/恢复/步骤事件）与 `checkpoints`
（时间戳序列），不修改任何状态。时间口径统一取 payload 中的数值字段
（`interrupted_at` / `detected_at` / `started_at` / `rto_seconds`），与写入侧
共用同一 `now_fn`。
"""

import statistics

from ..persistence.constants import CHECKPOINT_INTERVAL_SECONDS
from ..persistence.errors import PersistenceError
from .events import ordered_events, record_event
from .constants import (
    EPISODE_EVENT_KINDS,
    EVENT_INTERRUPTION_DETECTED,
    EVENT_RECOVERY_BLOCKED,
    EVENT_RECOVERY_COMPLETED,
    EVENT_RECOVERY_SKIPPED,
    EVENT_RECOVERY_STARTED,
    EVENT_STEP_CONFIRMED,
    EVENT_STEP_EXECUTED,
    EVENT_STEP_SKIPPED,
    RECOVERY_EVENT_KINDS,
    RECOVERY_STATUS_BLOCKED,
    RECOVERY_STATUS_DETECTED,
    RECOVERY_STATUS_RECOVERED,
    RECOVERY_STATUS_RECOVERING,
    RECOVERY_STATUS_SUPERSEDED,
    RTO_BUDGET_SECONDS,
    STEP_STATUS_SUCCEEDED,
)


class RecoveryTimeline:
    """时间线门面：`episodes()` / `timeline()` / `recovery_events()`。"""

    def __init__(self, persistence, now_fn=None):
        self.persistence = persistence
        self._now_fn = now_fn

    # ---- 事件查询 ----

    def recovery_events(self, task_id=None):
        """恢复类事件（心跳 / 中断 / 恢复 / 步骤），按写入顺序返回。"""
        return ordered_events(self.persistence, task_id, kinds=RECOVERY_EVENT_KINDS)

    def step_records(self, task_id=None):
        kinds = (EVENT_STEP_EXECUTED, EVENT_STEP_SKIPPED, EVENT_STEP_CONFIRMED)
        return [
            item
            for item in self.persistence.work_records.list(task_id)
            if item.get("kind") in kinds
        ]

    def duplicate_executions(self, task_id):
        """已确认步骤被重复执行的次数（目标 0，M1 判据 ④ 去重比对输入）。"""
        counts = {}
        for record in self.persistence.work_records.list(task_id):
            if record.get("kind") != EVENT_STEP_EXECUTED:
                continue
            payload = record.get("payload") or {}
            if payload.get("status") != STEP_STATUS_SUCCEEDED:
                continue
            counts[payload.get("step_id")] = counts.get(payload.get("step_id"), 0) + 1
        return sum(count - 1 for count in counts.values() if count > 1)

    # ---- episode 聚合 ----

    def episodes(self, task_id):
        """把中断-恢复链路聚合成 episode（一次中断一条）。"""
        episodes = []
        current = None
        for record in ordered_events(
            self.persistence, task_id, kinds=EPISODE_EVENT_KINDS
        ):
            kind = record.get("kind")
            payload = record.get("payload") or {}
            if kind == EVENT_INTERRUPTION_DETECTED:
                if current is not None and current.get("recovery_status") not in (
                    RECOVERY_STATUS_RECOVERED,
                    RECOVERY_STATUS_BLOCKED,
                    RECOVERY_STATUS_SUPERSEDED,
                ):
                    # 旧 episode 尚未收口即被新一次中断覆盖：标记 superseded，
                    # 避免永久停留在 recovering。
                    current["recovery_status"] = RECOVERY_STATUS_SUPERSEDED
                current = self._new_episode(len(episodes) + 1, payload)
                episodes.append(current)
                continue
            if current is None:
                continue
            if kind == EVENT_RECOVERY_STARTED:
                current["attempts"] += 1
                current["recovery_started_at"] = payload.get("started_at")
                current["recovery_status"] = RECOVERY_STATUS_RECOVERING
                if payload.get("checkpoint_id"):
                    current["checkpoint_id"] = payload["checkpoint_id"]
            elif kind == EVENT_RECOVERY_BLOCKED:
                current["blocked"] = {
                    "reason_code": payload.get("reason_code"),
                    "responsible_department": payload.get("responsible_department"),
                    "detail": payload.get("detail"),
                }
                current["recovery_status"] = RECOVERY_STATUS_BLOCKED
            elif kind == EVENT_RECOVERY_COMPLETED:
                current["blocked"] = None
                current["first_step_at"] = payload.get("first_step_at")
                current["rto_seconds"] = payload.get("rto_seconds")
                current["recovery_status"] = RECOVERY_STATUS_RECOVERED
                if payload.get("checkpoint_id"):
                    current["checkpoint_id"] = payload["checkpoint_id"]
            elif kind == EVENT_RECOVERY_SKIPPED:
                current["recovery_status"] = payload.get("status") or current["recovery_status"]
        self._fill_delays(episodes)
        return episodes

    def latest_episode(self, task_id):
        episodes = self.episodes(task_id)
        return episodes[-1] if episodes else None

    def close_episode(self, task_id, now, checkpoint_id=None):
        """恢复后首个确认步骤：收口当前未收口 episode 并计算 RTO。

        无未收口 episode（任务未中断过或已收口）时返回 None，不产生事件。
        """
        episode = self.latest_episode(task_id)
        if episode is None or episode["recovery_status"] != RECOVERY_STATUS_RECOVERING:
            return None
        interrupted_at = episode.get("interrupted_at")
        rto = None
        if interrupted_at is not None:
            rto = max(0.0, float(now) - float(interrupted_at))
        payload = {
            "task_id": task_id,
            "interrupted_at": interrupted_at,
            "detected_at": episode.get("detected_at"),
            "recovery_started_at": episode.get("recovery_started_at"),
            "first_step_at": float(now),
            "rto_seconds": rto,
            "checkpoint_id": checkpoint_id,
            "rto_budget_seconds": RTO_BUDGET_SECONDS,
        }
        if rto is not None and rto > RTO_BUDGET_SECONDS:
            payload["rto_exceeded"] = True
        return record_event(
            self.persistence, task_id, EVENT_RECOVERY_COMPLETED, payload=payload
        )

    # ---- 汇总留证 ----

    def timeline(self, task_id):
        """中断-恢复全链路留证：episode + 检查点序列 + RTO 统计 + 去重计数。"""
        episodes = self.episodes(task_id)
        checkpoint_timestamps, checkpoint_error = self._checkpoint_series(task_id)
        intervals = [
            checkpoint_timestamps[index] - checkpoint_timestamps[index - 1]
            for index in range(1, len(checkpoint_timestamps))
        ]
        rto_values = [
            episode["rto_seconds"]
            for episode in episodes
            if episode.get("rto_seconds") is not None
        ]
        return {
            "task_id": task_id,
            "episodes": episodes,
            "latest_episode": episodes[-1] if episodes else None,
            "recovery_status": (
                episodes[-1]["recovery_status"] if episodes else None
            ),
            "interruption_started_at": (
                episodes[0]["interrupted_at"] if episodes else None
            ),
            "worst_rto": max(rto_values) if rto_values else None,
            "median_rto": statistics.median(rto_values) if rto_values else None,
            "rto_budget_seconds": RTO_BUDGET_SECONDS,
            "checkpoint_timestamps": checkpoint_timestamps,
            "checkpoint_intervals": intervals,
            "max_checkpoint_gap": max(intervals) if intervals else 0.0,
            "checkpoint_interval_limit": CHECKPOINT_INTERVAL_SECONDS,
            "checkpoint_error": checkpoint_error,
            "duplicate_step_executions": self.duplicate_executions(task_id),
            "completed_steps": self._completed_steps(task_id),
            "event_kinds": [item["kind"] for item in self.recovery_events(task_id)],
        }

    # ---- 内部 ----

    @staticmethod
    def _new_episode(index, payload):
        return {
            "episode": index,
            "interruption_reason_code": payload.get("reason_code"),
            "interrupted_at": payload.get("interrupted_at"),
            "detected_at": payload.get("detected_at"),
            "detection_delay_seconds": None,
            "heartbeat_at": payload.get("heartbeat_at"),
            "instance_id": payload.get("instance_id"),
            "worker_id": payload.get("worker_id"),
            "recovery_started_at": None,
            "first_step_at": None,
            "rto_seconds": None,
            "recovery_status": RECOVERY_STATUS_DETECTED,
            "blocked": None,
            "checkpoint_id": None,
            "attempts": 0,
        }

    @staticmethod
    def _fill_delays(episodes):
        for episode in episodes:
            interrupted_at = episode.get("interrupted_at")
            detected_at = episode.get("detected_at")
            if interrupted_at is None or detected_at is None:
                continue
            episode["detection_delay_seconds"] = max(
                0.0, float(detected_at) - float(interrupted_at)
            )

    def _completed_steps(self, task_id):
        """已完成步骤 = 内存标记 ∪ 最近检查点标记（与 StepGuard 同口径）。

        时间线是只读门面，检查点损坏时无法采信其内容，退回内存标记而不抛错，
        损坏信息由 `checkpoint_error` 字段单独暴露。
        """
        steps = set(self.persistence.checkpoints.completed_steps(task_id))
        try:
            latest = self.persistence.load_latest(task_id)
        except PersistenceError:
            return sorted(steps)
        if latest is not None:
            steps.update(latest.get("completed_steps") or [])
        return sorted(steps)

    def _checkpoint_series(self, task_id):
        try:
            self.persistence.load_latest(task_id)  # 校验和/结构完整性
            checkpoints = self.persistence.list_checkpoints(task_id)
        except PersistenceError as exc:
            return [], exc.reason
        timestamps = []
        for checkpoint in checkpoints:
            timestamp = checkpoint.get("timestamp")
            if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
                timestamps.append(float(timestamp))
        return sorted(timestamps), None


__all__ = ["RecoveryTimeline"]