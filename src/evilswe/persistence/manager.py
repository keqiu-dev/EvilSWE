"""持久化管理器门面：统一落库、检查点、恢复与 task 钩子/完成态门禁。"""

import time
from datetime import datetime, timezone

from .artifacts import ArtifactCatalog
from .checkpoint import CheckpointManager
from .constants import CHECKPOINT_INTERVAL_SECONDS
from .errors import REASON_INVALID_PERSISTENCE_RECORD, PersistenceError
from .model import validate_artifact_refs
from .store import JsonPersistenceStore
from .task_store import PersistentTaskStore
from .work_records import WorkRecordLog


class PersistenceManager:
    """微核持久化门面；可注入 `TaskRegistry` 的事件钩子与完成态校验器。"""

    def __init__(
        self,
        root,
        interval_seconds=CHECKPOINT_INTERVAL_SECONDS,
        now_fn=None,
        max_checkpoints=None,
    ):
        self.root = root
        self.store = JsonPersistenceStore(root)
        self._now_fn = now_fn or time.time
        iso_now = lambda: datetime.fromtimestamp(  # noqa: E731
            self._now_fn(), timezone.utc
        ).isoformat(timespec="seconds")
        self.artifacts = ArtifactCatalog(self.store, now_fn=iso_now)
        self.work_records = WorkRecordLog(self.store, now_fn=iso_now)
        self.checkpoints = CheckpointManager(
            self.store,
            interval_seconds=interval_seconds,
            now_fn=self._now_fn,
            max_checkpoints=max_checkpoints,
        )
        self._task_store = PersistentTaskStore(self.store)

    # ---- 存储与查询门面 ----

    def task_store(self):
        return self._task_store

    def record_artifact(self, task_id, name, kind, git_sha, doc_version, path="", artifact_id=None):
        return self.artifacts.record(
            task_id=task_id,
            name=name,
            kind=kind,
            git_sha=git_sha,
            doc_version=doc_version,
            path=path,
            artifact_id=artifact_id,
        )

    def record_work(self, task_id, kind, payload=None):
        return self.work_records.record(task_id, kind, payload=payload)

    # ---- 检查点与恢复 ----

    def mark_step(self, task_id, step_id):
        return self.checkpoints.mark_step(task_id, step_id)

    def write_checkpoint(self, task_or_dict, now=None):
        return self.checkpoints.write_checkpoint(task_or_dict, now=now)

    def maybe_checkpoint(self, task_or_dict, now=None):
        return self.checkpoints.maybe_checkpoint(task_or_dict, now=now)

    def load_latest(self, task_id=None):
        return self.checkpoints.load_latest(task_id)

    def list_checkpoints(self, task_id=None):
        return self.checkpoints.list_checkpoints(task_id)

    def recover(self, task_id=None):
        return self.checkpoints.recover(task_id)

    def tick(self, now=None):
        """周期调度入口：对所有已落库任务按间隔写检查点。

        无写入返回 None；有写入返回本次生成的检查点列表。
        """
        written = []
        for task in self.store.list_values("tasks"):
            checkpoint = self.checkpoints.maybe_checkpoint(task, now=now)
            if checkpoint is not None:
                written.append(checkpoint)
        return written or None

    # ---- TaskRegistry 钩子与完成态门禁 ----

    def on_task_event(self, event_type, task_dict, payload=None):
        """状态机落盘后事件钩子：写工作记录 + 标记步骤 + 按间隔写检查点。"""
        if not isinstance(task_dict, dict) or not task_dict.get("task_id"):
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD, "事件缺少任务快照/task_id"
            )
        task_id = task_dict["task_id"]
        payload = payload if isinstance(payload, dict) else {}
        work_payload = dict(payload)
        if event_type == "created" and "reason" not in work_payload:
            work_payload["reason"] = "created"
        self.record_work(task_id, event_type, payload=work_payload)
        if event_type == "transition":
            transition_seq = len(task_dict.get("transitions") or [])
            self.mark_step(
                task_id,
                "transition:%d:%s" % (transition_seq, payload.get("to", "unknown")),
            )
        self.maybe_checkpoint(task_dict)

    def validate_completion(self, task_dict, artifact_refs):
        """NFR-006 完成态门禁：未绑定产物（缺 git sha/文档版本）阻断完成。"""
        validate_artifact_refs(artifact_refs)