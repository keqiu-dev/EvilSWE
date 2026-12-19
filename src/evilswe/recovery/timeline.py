"""恢复时间线：中断-恢复事件查询（episode 聚合与 RTO 统计在后续切片补齐）。"""

from .constants import RECOVERY_EVENT_KINDS


class RecoveryTimeline:
    """只读门面：从 `work_records` / `checkpoints` 汇总恢复链路留证。"""

    def __init__(self, persistence, now_fn=None):
        self.persistence = persistence
        self._now_fn = now_fn

    def recovery_events(self, task_id=None):
        """该任务的恢复类事件（心跳 / 中断 / 恢复 / 步骤），按写入顺序返回。"""
        records = self.persistence.work_records.list(task_id)
        return [item for item in records if item.get("kind") in RECOVERY_EVENT_KINDS]