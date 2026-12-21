"""上下文快照存储：context_snapshots 命名空间 + tmp/fsync/os.replace 原子写。

与持久化构件**共用同一个库文件**（`evilswe-state.json`）：既有四个命名空间与
memory 构件的五个 `memory_*` 命名空间原样保留，本构件持有 `context_snapshots`
命名空间（快照随检查点通道保存的落点）。读取经 `JsonPersistenceStore.
load_document()`（沿用其 schema 校验与空文档形态），写入沿用同一原子写纪律
——失败时旧库不被覆盖，也不遗留半写记录（NFR-006）。

`NAMESPACES` 固定且 `_require_namespace` 拒绝未知空间，故 context 自带本存储
承载自有命名空间，既有微核模块零改动（NFR-004；与 memory 构件同模式）。
"""

import copy
import json
import os

from ..persistence.constants import STATE_FILE_NAME
from ..persistence.store import JsonPersistenceStore
from .constants import NAMESPACE_CONTEXT_SNAPSHOTS
from .errors import (
    REASON_INVALID_CONTEXT,
    REASON_STORE_ERROR,
    ContextError,
    ContextStoreError,
)

SNAPSHOT_NAMESPACES = (NAMESPACE_CONTEXT_SNAPSHOTS,)


class ContextSnapshotStore:
    """任务上下文快照存储（同一库文件，独立 context_snapshots 命名空间）。"""

    def __init__(self, base_dir):
        self.base_dir = os.path.abspath(base_dir)
        os.makedirs(self.base_dir, exist_ok=True)
        self.state_path = os.path.join(self.base_dir, STATE_FILE_NAME)
        # 复用持久化构件的文档形态与 schema 校验（只读复用，不改既有模块）
        self._document_api = JsonPersistenceStore(self.base_dir)

    # ---- 文档读写 ----

    def checkpoint_record(self, checkpoint_id):
        """只读取得持久化库中的检查点记录（快照关联校验用，跨构件公共通道）。"""
        return self._document_api.get("checkpoints", checkpoint_id)

    def load_document(self):
        document = self._document_api.load_document()
        namespaces = document["namespaces"]
        if not isinstance(namespaces.get(NAMESPACE_CONTEXT_SNAPSHOTS), dict):
            namespaces[NAMESPACE_CONTEXT_SNAPSHOTS] = {}
        return document

    def _write_atomic(self, document):
        tmp = "%s.context.tmp" % self.state_path
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(
                    document, fh, ensure_ascii=False, indent=2, sort_keys=True
                )
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.state_path)
        except (OSError, TypeError, ValueError) as exc:
            raise ContextStoreError(
                REASON_STORE_ERROR, "上下文快照库写盘失败：%s" % exc, path=self.state_path
            )
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    # ---- 校验 ----

    def _require_namespace(self, namespace):
        if namespace not in SNAPSHOT_NAMESPACES:
            raise ContextError(
                REASON_INVALID_CONTEXT,
                "未知上下文快照命名空间：%r" % (namespace,),
                namespace=namespace,
            )
        return namespace

    @staticmethod
    def _require_key(key):
        if not isinstance(key, str) or not key.strip():
            raise ContextError(
                REASON_STORE_ERROR,
                "快照键必须为非空字符串：%r" % (key,),
                key=key,
            )
        return key

    # ---- 命名空间 CRUD ----

    def put(self, namespace, key, value):
        namespace = self._require_namespace(namespace)
        key = self._require_key(key)
        if not isinstance(value, dict):
            raise ContextError(
                REASON_STORE_ERROR,
                "快照记录必须为对象：%r" % (type(value).__name__,),
                namespace=namespace,
                key=key,
            )
        document = self.load_document()
        document["namespaces"][namespace][key] = copy.deepcopy(value)
        self._write_atomic(document)
        return copy.deepcopy(value)

    def get(self, namespace, key):
        namespace = self._require_namespace(namespace)
        key = self._require_key(key)
        document = self.load_document()
        value = document["namespaces"][namespace].get(key)
        return None if value is None else copy.deepcopy(value)

    def delete(self, namespace, key):
        namespace = self._require_namespace(namespace)
        key = self._require_key(key)
        document = self.load_document()
        existed = document["namespaces"][namespace].pop(key, None) is not None
        if existed:
            self._write_atomic(document)
        return existed

    def list_keys(self, namespace=None):
        namespace = self._require_namespace(namespace or NAMESPACE_CONTEXT_SNAPSHOTS)
        return sorted(self.load_document()["namespaces"][namespace])

    def list_values(self, namespace=None):
        namespace = self._require_namespace(namespace or NAMESPACE_CONTEXT_SNAPSHOTS)
        bucket = self.load_document()["namespaces"][namespace]
        return [copy.deepcopy(bucket[key]) for key in sorted(bucket)]

    def next_seq(self):
        highest = 0
        for entry in self.list_values():
            seq = entry.get("seq") if isinstance(entry, dict) else None
            if isinstance(seq, int) and not isinstance(seq, bool) and seq > highest:
                highest = seq
        return highest + 1

    def latest(self, task_id=None):
        """按任务取最新快照（seq 最大）；无快照返回 None。"""
        entries = self.list_values()
        if task_id is not None:
            entries = [
                entry
                for entry in entries
                if isinstance(entry, dict) and entry.get("task_id") == task_id
            ]
        if not entries:
            return None
        latest = max(entries, key=lambda entry: entry.get("seq", 0))
        return copy.deepcopy(latest)
