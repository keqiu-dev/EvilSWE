"""五层记忆存储：单库多命名空间 + tmp/fsync/os.replace 原子写（ADR-0004 方案 A）。

与持久化构件**共用同一个库文件**（`evilswe-state.json`）：既有四个命名空间
（`tasks/artifacts/work_records/checkpoints`）原样保留，本构件持有五个 `memory_*`
命名空间。读取经 `JsonPersistenceStore.load_document()`（沿用其 schema 校验与
空文档形态），写入沿用同一原子写纪律——失败时旧库不被覆盖，也不遗留半写记录。

`NAMESPACES` 固定且 `_require_namespace` 拒绝未知空间，故 memory 自带本存储承载
自有命名空间，既有微核模块零改动（NFR-004）。归属校验（条目层级 ↔ 命名空间）
在存储层强制（ADR-0004 §9「ACL 在存储层强制」）。
"""

import copy
import json
import os

from ..persistence.constants import STATE_FILE_NAME
from ..persistence.store import JsonPersistenceStore
from .catalog import MemoryCatalog
from .constants import MEMORY_NAMESPACES
from .errors import (
    REASON_INVALID_NAMESPACE,
    REASON_NAMESPACE_MISMATCH,
    REASON_STORE_ERROR,
    MemoryError,
    MemoryStoreError,
)


class MemoryStore:
    """五层记忆命名空间存储（同一库文件，独立命名空间集合）。"""

    def __init__(self, base_dir, catalog=None):
        self.base_dir = os.path.abspath(base_dir)
        os.makedirs(self.base_dir, exist_ok=True)
        self.state_path = os.path.join(self.base_dir, STATE_FILE_NAME)
        # 复用持久化构件的文档形态与 schema 校验（只读复用，不改既有模块）
        self._document_api = JsonPersistenceStore(self.base_dir)
        # 归属校验在存储层强制（ADR-0004 §9）：未显式注入目录时回落到默认模型，
        # 不因 catalog=None 跳过校验——否则越层写入会 fail-open 通过。
        self.catalog = catalog if catalog is not None else MemoryCatalog.load()

    # ---- 文档读写 ----

    def load_document(self):
        document = self._document_api.load_document()
        namespaces = document["namespaces"]
        for name in MEMORY_NAMESPACES:
            if not isinstance(namespaces.get(name), dict):
                namespaces[name] = {}
        return document

    def _write_atomic(self, document):
        tmp = "%s.memory.tmp" % self.state_path
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(document, fh, ensure_ascii=False, indent=2, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.state_path)
        except (OSError, TypeError, ValueError) as exc:
            raise MemoryStoreError(
                REASON_STORE_ERROR, "记忆库写盘失败：%s" % exc, path=self.state_path
            )
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    # ---- 校验 ----

    def _require_namespace(self, namespace):
        if namespace not in MEMORY_NAMESPACES:
            raise MemoryError(
                REASON_INVALID_NAMESPACE,
                "未知记忆命名空间：%r" % (namespace,),
                namespace=namespace,
            )
        return namespace

    @staticmethod
    def _require_key(key):
        if not isinstance(key, str) or not key.strip():
            raise MemoryError(
                REASON_STORE_ERROR, "记忆键必须为非空字符串：%r" % (key,), key=key
            )
        return key

    def _require_ownership(self, namespace, value):
        """存储层强制归属：条目层级必须映射到本命名空间（NFR-008，fail-closed）。"""
        if self.catalog is None:
            raise MemoryStoreError(
                REASON_STORE_ERROR,
                "记忆存储缺少模型目录，无法校验条目归属",
                namespace=namespace,
            )
        if not isinstance(value, dict):
            raise MemoryError(
                REASON_STORE_ERROR,
                "记忆记录必须为对象：%r" % (type(value).__name__,),
                namespace=namespace,
            )
        layer = value.get("layer")
        expected = self.catalog.namespace_for(layer)
        if expected is None or expected != namespace:
            raise MemoryError(
                REASON_NAMESPACE_MISMATCH,
                "条目层级 %r 不属于命名空间 %s" % (layer, namespace),
                layer=layer,
                namespace=namespace,
                expected=expected,
            )

    # ---- 命名空间 CRUD ----

    def put(self, namespace, key, value):
        namespace = self._require_namespace(namespace)
        key = self._require_key(key)
        if not isinstance(value, dict):
            raise MemoryError(
                REASON_STORE_ERROR,
                "记忆记录必须为对象：%r" % (type(value).__name__,),
                namespace=namespace,
                key=key,
            )
        self._require_ownership(namespace, value)
        document = self.load_document()
        document["namespaces"][namespace][key] = copy.deepcopy(value)
        self._write_atomic(document)
        return copy.deepcopy(value)

    def put_many(self, namespace, mapping):
        """批量写入同一命名空间，仅一次原子替换（压测/回填用）。"""
        namespace = self._require_namespace(namespace)
        if not isinstance(mapping, dict) or not mapping:
            raise MemoryError(
                REASON_STORE_ERROR, "批量写入映射必须为非空对象", namespace=namespace
            )
        for key, value in mapping.items():
            self._require_key(key)
            if not isinstance(value, dict):
                raise MemoryError(
                    REASON_STORE_ERROR, "批量写入记录必须为对象", namespace=namespace, key=key
                )
            self._require_ownership(namespace, value)
        document = self.load_document()
        for key, value in mapping.items():
            document["namespaces"][namespace][key] = copy.deepcopy(value)
        self._write_atomic(document)

    def get(self, namespace, key):
        namespace = self._require_namespace(namespace)
        key = self._require_key(key)
        document = self.load_document()
        value = document["namespaces"][namespace].get(key)
        return None if value is None else copy.deepcopy(value)

    def list_keys(self, namespace):
        namespace = self._require_namespace(namespace)
        return sorted(self.load_document()["namespaces"][namespace])

    def list_values(self, namespace):
        namespace = self._require_namespace(namespace)
        bucket = self.load_document()["namespaces"][namespace]
        return [copy.deepcopy(bucket[key]) for key in sorted(bucket)]

    def snapshot(self, namespaces=None):
        """一次性读出指定命名空间（默认全部五层），供召回构建内存索引。"""
        document = self.load_document()
        names = list(namespaces or MEMORY_NAMESPACES)
        result = {}
        for name in names:
            if name not in MEMORY_NAMESPACES:
                raise MemoryError(
                    REASON_INVALID_NAMESPACE, "未知记忆命名空间：%r" % (name,), namespace=name
                )
            bucket = document["namespaces"][name]
            result[name] = [copy.deepcopy(bucket[key]) for key in sorted(bucket)]
        return result

    def count(self, namespace=None):
        if namespace is None:
            return sum(len(values) for values in self.snapshot().values())
        return len(self.list_keys(namespace))