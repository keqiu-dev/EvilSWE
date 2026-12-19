"""恢复事件写入与排序：统一给事件打 payload.seq，保证时间线可复原顺序。

`work_records` 底层按键存放（键为随机 `record_id`），读回顺序不保证等于写入
顺序；恢复链路的事件聚合（中断 → 恢复开始 → 阻塞/完成 → 步骤）必须按写入
先后还原，因此写入时打上一个按任务单调递增的 `seq`，读回时按
`(at, seq)` 排序。
"""


def record_event(persistence, task_id, kind, payload=None):
    """写一条恢复类工作记录，并附加按任务单调递增的 `payload.seq`。"""
    body = dict(payload or {})
    body["seq"] = len(persistence.work_records.list(task_id)) + 1
    return persistence.work_records.record(task_id, kind, payload=body)


def event_sort_key(record):
    payload = record.get("payload") or {}
    return (record.get("at") or "", payload.get("seq") or 0)


def ordered_events(persistence, task_id=None, kinds=None):
    """按写入顺序返回恢复类事件（可按任务与 kind 过滤）。"""
    records = persistence.work_records.list(task_id)
    if kinds is not None:
        wanted = set(kinds)
        records = [item for item in records if item.get("kind") in wanted]
    return sorted(records, key=event_sort_key)