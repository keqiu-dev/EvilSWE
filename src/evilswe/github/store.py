"""GitHub 网关存储：凭据/绑定/读取留证三个命名空间 + 原子写。

与持久化构件**共用同一个库文件**（`evilswe-state.json`）：既有四个命名空间与
memory/context 构件的命名空间原样保留，本构件持有 `github_credentials` /
`github_bindings` / `github_read_evidence`。读取经 `JsonPersistenceStore.
load_document()`（沿用其 schema 校验与空文档形态），写入沿用同一原子写纪律
——失败时旧库不被覆盖，也不遗留半写记录（NFR-006）。
"""

import copy
import json
import os

from ..persistence.constants import STATE_FILE_NAME
from ..persistence.store import JsonPersistenceStore
from .constants import GITHUB_NAMESPACES
from .errors import REASON_INVALID_RECORD, REASON_STORE_ERROR, GithubError, GithubStoreError


class GithubStore:
    """GitHub 网关存储（同一库文件，三个自有命名空间）。"""

    def __init__(self, base_dir):
        self.base_dir = os.path.abspath(base_dir)
        os.makedirs(self.base_dir, exist_ok=True)
        self.state_path = os.path.join(self.base_dir, STATE_FILE_NAME)
        self._document_api = JsonPersistenceStore(self.base_dir)

    # ---- 文档读写 ----

    def load_document(self):
        document = self._document_api.load_document()
        namespaces = document["namespaces"]
        for name in GITHUB_NAMESPACES:
            if not isinstance(namespaces.get(name), dict):
                namespaces[name] = {}
        return document

    def _write_atomic(self, document):
        tmp = "%s.github.tmp" % self.state_path
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(document, fh, ensure_ascii=False, indent=2, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.state_path)
        except (OSError, TypeError, ValueError) as exc:
            raise GithubStoreError(
                REASON_STORE_ERROR, "GitHub 网关库写盘失败：%s" % exc, path=self.state_path
            )
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    # ---- 校验 ----

    def _require_namespace(self, namespace):
        if namespace not in GITHUB_NAMESPACES:
            raise GithubError(
                REASON_INVALID_RECORD,
                "未知 GitHub 网关命名空间：%r" % (namespace,),
                namespace=namespace,
            )
        return namespace

    @staticmethod
    def _require_key(key):
        if not isinstance(key, str) or not key.strip():
            raise GithubError(
                REASON_STORE_ERROR, "记录键必须为非空字符串：%r" % (key,), key=key
            )
        return key

    # ---- 命名空间 CRUD ----

    def put(self, namespace, key, value):
        namespace = self._require_namespace(namespace)
        key = self._require_key(key)
        if not isinstance(value, dict):
            raise GithubError(
                REASON_STORE_ERROR,
                "记录必须为对象：%r" % (type(value).__name__,),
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
        value = self.load_document()["namespaces"][namespace].get(key)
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
        return sorted(self.load_document()["namespaces"][namespace])

    def list_values(self, namespace):
        namespace = self._require_namespace(namespace)
        bucket = self.load_document()["namespaces"][namespace]
        return [copy.deepcopy(bucket[key]) for key in sorted(bucket)]


__all__ = ["GithubStore"]