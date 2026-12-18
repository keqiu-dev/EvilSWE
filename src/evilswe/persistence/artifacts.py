"""产物目录：产物记录落库、绑定纪律与游离产物扫描（NFR-006）。"""

import copy
import uuid

from ..identity.clock import utc_now
from .constants import ARTIFACT_ID_PREFIX, SCHEMA_VERSION
from .errors import (
    REASON_ARTIFACT_UNBOUND,
    REASON_INVALID_ARTIFACT,
    PersistenceError,
)
from .model import is_bound, validate_binding


class ArtifactCatalog:
    """产物记录存取与绑定校验；游离产物 = 缺少 git_sha 或 doc_version。"""

    def __init__(self, store, now_fn=None):
        self.store = store
        self._now_fn = now_fn or utc_now

    def record(
        self,
        task_id,
        name,
        kind,
        git_sha,
        doc_version,
        path="",
        artifact_id=None,
    ):
        if not isinstance(task_id, str) or not task_id.strip():
            raise PersistenceError(
                REASON_INVALID_ARTIFACT,
                "产物必须关联 task_id",
                task_id=task_id,
            )
        if not isinstance(name, str) or not name.strip():
            raise PersistenceError(
                REASON_INVALID_ARTIFACT, "产物 name 必须为非空字符串", name=name
            )
        if not isinstance(kind, str) or not kind.strip():
            raise PersistenceError(
                REASON_INVALID_ARTIFACT, "产物 kind 必须为非空字符串", kind=kind
            )
        git_sha, doc_version = validate_binding(git_sha, doc_version)
        artifact_id = artifact_id or (ARTIFACT_ID_PREFIX + uuid.uuid4().hex)
        record = {
            "schema_version": SCHEMA_VERSION,
            "artifact_id": artifact_id,
            "task_id": task_id,
            "name": name,
            "kind": kind,
            "path": path or "",
            "git_sha": git_sha,
            "doc_version": doc_version,
            "created_at": self._now_fn(),
        }
        self.store.put("artifacts", artifact_id, record)
        return copy.deepcopy(record)

    def get(self, artifact_id):
        return self.store.get("artifacts", artifact_id)

    def list_ids(self):
        return self.store.list_keys("artifacts")

    def list(self, task_id=None):
        records = self.store.list_values("artifacts")
        if task_id is not None:
            records = [item for item in records if item.get("task_id") == task_id]
        return records

    def is_bound(self, record):
        return is_bound(record)

    def scan(self):
        """扫描产物清单：返回总数、已绑定数、游离产物计数与 ID 列表。"""
        records = self.store.list_values("artifacts")
        orphan_ids = []
        for record in records:
            if not is_bound(record):
                orphan_ids.append(record.get("artifact_id", "<unknown>"))
        bound = len(records) - len(orphan_ids)
        return {
            "total": len(records),
            "bound": bound,
            "orphan_count": len(orphan_ids),
            "orphan_ids": sorted(orphan_ids),
        }