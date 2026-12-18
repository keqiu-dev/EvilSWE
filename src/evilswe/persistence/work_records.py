"""工作记录落库：任务状态迁移与执行过程事件。"""

import copy
import uuid

from ..identity.clock import utc_now
from .constants import SCHEMA_VERSION, WORK_RECORD_ID_PREFIX
from .errors import REASON_INVALID_PERSISTENCE_RECORD, PersistenceError


class WorkRecordLog:
    def __init__(self, store, now_fn=None):
        self.store = store
        self._now_fn = now_fn or utc_now

    def record(self, task_id, kind, payload=None, record_id=None):
        if not isinstance(task_id, str) or not task_id.strip():
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD,
                "工作记录必须关联 task_id",
                task_id=task_id,
            )
        if not isinstance(kind, str) or not kind.strip():
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD,
                "工作记录 kind 必须为非空字符串",
                kind=kind,
            )
        if payload is not None and not isinstance(payload, dict):
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD,
                "工作记录 payload 必须为对象",
                payload=payload,
            )
        record_id = record_id or (WORK_RECORD_ID_PREFIX + uuid.uuid4().hex)
        entry = {
            "schema_version": SCHEMA_VERSION,
            "record_id": record_id,
            "task_id": task_id,
            "kind": kind,
            "at": self._now_fn(),
            "payload": copy.deepcopy(payload or {}),
        }
        self.store.put("work_records", record_id, entry)
        return copy.deepcopy(entry)

    def get(self, record_id):
        return self.store.get("work_records", record_id)

    def list(self, task_id=None):
        records = self.store.list_values("work_records")
        if task_id is not None:
            records = [item for item in records if item.get("task_id") == task_id]
        return records