"""单库多命名空间持久化存储：tmp + fsync + os.replace 原子写。

ADR-0004 决策为「单库多命名空间」：一个 JSON 库文件承载
`tasks / artifacts / work_records / checkpoints` 四个命名空间，任何写入
先在对象内深拷贝后修改，再经同目录临时文件原子替换落盘，失败时旧库不被
覆盖且不遗留临时文件（NFR-006：不产生游离/半写记录）。
"""

import copy
import json
import os

from .constants import NAMESPACES, SCHEMA_VERSION, STATE_FILE_NAME
from .errors import (
    REASON_INVALID_PERSISTENCE_RECORD,
    REASON_STORE_ERROR,
    PersistenceError,
)


def _empty_document():
    return {
        "schema_version": SCHEMA_VERSION,
        "namespaces": {name: {} for name in NAMESPACES},
    }


class JsonPersistenceStore:
    """以 `base_dir` 为根的单文件 JSON 持久化库。"""

    def __init__(self, base_dir):
        self.base_dir = os.path.abspath(base_dir)
        os.makedirs(self.base_dir, exist_ok=True)
        self.state_path = os.path.join(self.base_dir, STATE_FILE_NAME)

    # ---- 文档读写 ----

    def load_document(self):
        if not os.path.isfile(self.state_path):
            return _empty_document()
        try:
            with open(self.state_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise PersistenceError(
                REASON_STORE_ERROR,
                "持久化库不可读：%s" % exc,
                path=self.state_path,
            )
        self._validate_document(data)
        return copy.deepcopy(data)

    @staticmethod
    def _validate_document(data):
        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
            raise PersistenceError(
                REASON_STORE_ERROR,
                "持久化库结构非法（schema_version 不符或非对象）",
            )
        namespaces = data.get("namespaces")
        if not isinstance(namespaces, dict):
            raise PersistenceError(
                REASON_STORE_ERROR, "持久化库缺少 namespaces 对象"
            )
        for name in NAMESPACES:
            if not isinstance(namespaces.get(name), dict):
                raise PersistenceError(
                    REASON_STORE_ERROR,
                    "持久化库命名空间缺失或非法：%s" % name,
                    namespace=name,
                )

    def _write_atomic(self, document):
        tmp = "%s.tmp" % self.state_path
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(
                    document,
                    fh,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.state_path)
        except (OSError, TypeError, ValueError) as exc:
            raise PersistenceError(
                REASON_STORE_ERROR,
                "持久化库写盘失败：%s" % exc,
                path=self.state_path,
            )
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    # ---- 校验工具 ----

    @staticmethod
    def _require_namespace(namespace):
        if namespace not in NAMESPACES:
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD,
                "未知命名空间：%r" % (namespace,),
                namespace=namespace,
            )
        return namespace

    @staticmethod
    def _require_key(key):
        if not isinstance(key, str) or not key.strip():
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD,
                "记录键必须为非空字符串：%r" % (key,),
                key=key,
            )
        return key

    # ---- 命名空间 CRUD ----

    def put(self, namespace, key, value):
        namespace = self._require_namespace(namespace)
        key = self._require_key(key)
        if not isinstance(value, dict):
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD,
                "记录必须为对象：%r" % (type(value).__name__,),
                namespace=namespace,
                key=key,
            )
        document = self.load_document()
        document["namespaces"][namespace][key] = copy.deepcopy(value)
        self._write_atomic(document)
        return copy.deepcopy(value)

    def put_many(self, namespace, mapping):
        """批量写入同一命名空间，仅一次原子替换（检查点/任务批量迁移用）。"""
        namespace = self._require_namespace(namespace)
        if not isinstance(mapping, dict) or not all(
            isinstance(key, str) and key.strip() for key in mapping
        ):
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD,
                "批量写入映射非法",
                namespace=namespace,
            )
        if not all(isinstance(value, dict) for value in mapping.values()):
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD,
                "批量写入记录必须为对象",
                namespace=namespace,
            )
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

    def delete(self, namespace, key):
        namespace = self._require_namespace(namespace)
        key = self._require_key(key)
        document = self.load_document()
        existed = document["namespaces"][namespace].pop(key, None) is not None
        if existed:
            self._write_atomic(document)
        return existed

    def list_keys(self, namespace):
        namespace = self._require_namespace(namespace)
        document = self.load_document()
        return sorted(document["namespaces"][namespace])

    def list_values(self, namespace):
        namespace = self._require_namespace(namespace)
        document = self.load_document()
        bucket = document["namespaces"][namespace]
        return [copy.deepcopy(bucket[key]) for key in sorted(bucket)]