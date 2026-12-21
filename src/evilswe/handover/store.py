"""交接包存储：自持目录 + tmp/fsync/os.replace 原子写（NFR-006 半写防护）。

交接构件不复用持久化构件的命名空间（延展 `NAMESPACES` 等于改核，NFR-004），
改用组织构件同款的自持目录 + 原子写纪律：写前深拷贝、同目录临时文件 fsync 后
`os.replace`，失败时旧文件不被覆盖；交接包读取路径复核 checksum（见 model）。
"""

import copy
import json
import os

from .constants import SCHEMA_VERSION
from .errors import (
    REASON_STORE_ERROR,
    HandoverError,
    HandoverStoreError,
)
from .model import validate_record

STATE_FILE_NAME = "handover-state.json"


def _empty_document():
    return {
        "schema_version": SCHEMA_VERSION,
        "handovers": {},
    }


class HandoverStore:
    """交接单集合的单文件 JSON 存储（一个实例等价于一份独立交接空间）。"""

    def __init__(self, base_dir, catalog=None):
        self.base_dir = os.path.abspath(base_dir)
        os.makedirs(self.base_dir, exist_ok=True)
        self.state_path = os.path.join(self.base_dir, STATE_FILE_NAME)
        self.catalog = catalog

    # ---- 文档读写 ----

    def load_document(self):
        if not os.path.isfile(self.state_path):
            return _empty_document()
        try:
            with open(self.state_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise HandoverStoreError(
                REASON_STORE_ERROR,
                "交接库不可读：%s" % exc,
                path=self.state_path,
            )
        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
            raise HandoverStoreError(
                REASON_STORE_ERROR, "交接库结构非法（schema_version 不符或非对象）"
            )
        if not isinstance(data.get("handovers"), dict):
            raise HandoverStoreError(
                REASON_STORE_ERROR, "交接库缺少 handovers 对象"
            )
        return copy.deepcopy(data)

    def _write_atomic(self, document):
        tmp = "%s.tmp" % self.state_path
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
            raise HandoverStoreError(
                REASON_STORE_ERROR, "交接库写盘失败：%s" % exc, path=self.state_path
            )
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    # ---- 记录 CRUD ----

    @staticmethod
    def _require_handover_id(handover_id):
        if not isinstance(handover_id, str) or not handover_id.strip():
            raise HandoverError(
                REASON_STORE_ERROR,
                "交接单 ID 必须为非空字符串：%r" % (handover_id,),
                handover_id=handover_id,
            )
        return handover_id.strip()

    def exists(self, handover_id):
        return self._require_handover_id(handover_id) in self.load_document()["handovers"]

    def save(self, record):
        if not isinstance(record, dict):
            raise HandoverStoreError(
                REASON_STORE_ERROR, "交接单记录必须是对象"
            )
        handover_id = self._require_handover_id(record.get("handover_id"))
        stored = copy.deepcopy(dict(record, handover_id=handover_id))
        document = self.load_document()
        document["handovers"][handover_id] = stored
        self._write_atomic(document)
        return copy.deepcopy(stored)

    def load(self, handover_id):
        handover_id = self._require_handover_id(handover_id)
        record = self.load_document()["handovers"].get(handover_id)
        if record is None:
            return None
        if self.catalog is not None:
            return validate_record(record, self.catalog)
        return copy.deepcopy(record)

    def list_ids(self):
        return sorted(self.load_document()["handovers"])

    def list_values(self):
        document = self.load_document()
        records = []
        for handover_id in sorted(document["handovers"]):
            record = document["handovers"][handover_id]
            if self.catalog is not None:
                record = validate_record(record, self.catalog)
            records.append(copy.deepcopy(record))
        return records

    def count(self):
        return len(self.load_document()["handovers"])


__all__ = ["HandoverStore", "STATE_FILE_NAME"]