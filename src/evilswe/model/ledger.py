"""调用记账（NFR-007）与拒绝留证（NFR-003）的进程内 ledger seam。

`CallLedger` / `DenialLedger` 接口与 identity/task store 同风格：
追加、查询、`export()` 快照与 `from_export()` 往返校验；后续 M5 成本台账
可直接消费 `export()` 数据或替换存储实现。
"""

import copy
import re

from .constants import (
    CALL_ID_PATTERN,
    CALL_RECORD_FIELDS,
    CALL_STATUSES,
    DENIAL_ID_PATTERN,
    DENIAL_RECORD_FIELDS,
    EVIDENCE_ID_PATTERN,
    NFR_007_FIELDS,
    NULLABLE_CALL_FIELDS,
    SCHEMA_VERSION,
)
from .errors import ModelLedgerError


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _require_fields(record, fields, kind):
    if not isinstance(record, dict):
        raise ModelLedgerError("%s记录必须为对象" % kind)
    missing = [field for field in fields if field not in record]
    if missing:
        raise ModelLedgerError(
            "%s记录缺少字段：%s" % (kind, ",".join(missing)), missing=missing
        )


def _validate_call_record(record):
    _require_fields(record, CALL_RECORD_FIELDS, "调用记账")
    for field in NFR_007_FIELDS:
        if field not in record:
            raise ModelLedgerError(
                "调用记账 NFR-007 字段不得缺失：%s" % field, field=field
            )
        if field in NULLABLE_CALL_FIELDS:
            continue  # 归属字段恒存在，请求缺省范围时值为 None（FR-3.3 / FR-5.5）
        if record[field] is None:
            raise ModelLedgerError(
                "调用记账 NFR-007 字段不得缺失：%s" % field, field=field
            )
    call_id = record.get("call_id")
    if not isinstance(call_id, str) or not re.match(CALL_ID_PATTERN, call_id):
        raise ModelLedgerError("调用记账 call_id 非法：%r" % (call_id,))
    if not isinstance(record.get("at"), str) or not record["at"].strip():
        raise ModelLedgerError("调用记账缺少 at 时间戳")
    if record.get("status") not in CALL_STATUSES:
        raise ModelLedgerError("调用记账 status 非法：%r" % (record.get("status"),))
    if not isinstance(record.get("model"), str) or not record["model"].strip():
        raise ModelLedgerError("调用记账 model 非法")
    if not isinstance(record.get("provider"), str) or not record["provider"].strip():
        raise ModelLedgerError("调用记账 provider 非法")
    for field in ("input_tokens", "output_tokens"):
        value = record.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ModelLedgerError("调用记账 %s 必须为非负整数：%r" % (field, value))
    for field in ("input_price", "output_price", "cost", "duration_ms"):
        value = record.get(field)
        if not _is_number(value) or value < 0:
            raise ModelLedgerError("%s 必须为非负数值：%r" % (field, value))
    for field in ("worker_id",):
        if not isinstance(record.get(field), str) or not record[field].strip():
            raise ModelLedgerError("调用记账 %s 非法" % field)
    for field in ("task_id", "project"):
        if record.get(field) is not None and (
            not isinstance(record[field], str) or not record[field].strip()
        ):
            raise ModelLedgerError("调用记账 %s 必须为非空字符串或 None" % field)
    evidence_ref = record.get("evidence_ref")
    if not isinstance(evidence_ref, str) or not re.match(
        EVIDENCE_ID_PATTERN, evidence_ref
    ):
        raise ModelLedgerError("调用记账 evidence_ref 非法：%r" % (evidence_ref,))
    if not isinstance(record.get("unit"), str) or not record["unit"].strip():
        raise ModelLedgerError("调用记账 unit 非法")


def _validate_denial_record(record):
    _require_fields(record, DENIAL_RECORD_FIELDS, "拒绝")
    denial_id = record.get("denial_id")
    if not isinstance(denial_id, str) or not re.match(DENIAL_ID_PATTERN, denial_id):
        raise ModelLedgerError("拒绝记录 denial_id 非法：%r" % (denial_id,))
    if not isinstance(record.get("at"), str) or not record["at"].strip():
        raise ModelLedgerError("拒绝记录缺少 at 时间戳")
    if not isinstance(record.get("reason"), str) or not record["reason"].strip():
        raise ModelLedgerError("拒绝记录缺少 reason")
    obj = record.get("object")
    if not isinstance(obj, dict):
        raise ModelLedgerError("拒绝记录 object 必须为对象")
    for field in ("type", "id", "version"):
        if field not in obj or obj.get(field) is None:
            raise ModelLedgerError("拒绝记录 object 缺少 %s" % field)
    requested = record.get("requested_scope")
    if not isinstance(requested, dict) or not requested:
        raise ModelLedgerError("拒绝记录 requested_scope 必须为非空对象")
    basis = record.get("basis")
    if not isinstance(basis, dict):
        raise ModelLedgerError("拒绝记录 basis 必须为对象")
    basis_obj = basis.get("object")
    if not isinstance(basis_obj, dict):
        raise ModelLedgerError("拒绝记录 basis.object 必须为对象")
    for field in ("type", "id", "version"):
        if field not in basis_obj or basis_obj.get(field) is None:
            raise ModelLedgerError("拒绝记录 basis.object 缺少 %s" % field)
    if not isinstance(basis.get("attribute"), str) or not basis["attribute"].strip():
        raise ModelLedgerError("拒绝记录 basis.attribute 非法")
    if not isinstance(basis.get("rule"), str) or not basis["rule"].strip():
        raise ModelLedgerError("拒绝记录 basis.rule 非法")
    evidence_ref = record.get("evidence_ref")
    if not isinstance(evidence_ref, str) or not re.match(
        EVIDENCE_ID_PATTERN, evidence_ref
    ):
        raise ModelLedgerError("拒绝记录 evidence_ref 非法：%r" % (evidence_ref,))
    if basis.get("evidence_ref") != evidence_ref:
        raise ModelLedgerError("拒绝记录 basis.evidence_ref 与 evidence_ref 不一致")
    if not isinstance(record.get("worker_id"), str) or not record["worker_id"].strip():
        raise ModelLedgerError("拒绝记录 worker_id 非法")
    for field in ("task_id", "project"):
        if record.get(field) is not None and (
            not isinstance(record[field], str) or not record[field].strip()
        ):
            raise ModelLedgerError("拒绝记录 %s 必须为非空字符串或 None" % field)


def _validate_snapshot(snapshot, kind):
    if not isinstance(snapshot, dict):
        raise ModelLedgerError("%s导出快照必须为对象" % kind)
    if snapshot.get("schema_version") != SCHEMA_VERSION:
        raise ModelLedgerError(
            "%s导出快照 schema_version 必须为 %s" % (kind, SCHEMA_VERSION)
        )
    records = snapshot.get("records")
    if not isinstance(records, list):
        raise ModelLedgerError("%s导出快照缺少 records 列表" % kind)
    if "count" in snapshot and snapshot["count"] != len(records):
        raise ModelLedgerError(
            "%s导出快照 count 与 records 条数不一致" % kind,
            count=snapshot.get("count"),
            actual=len(records),
        )
    return records


class CallLedger:
    """调用记账内存实现（NFR-007 字段集，M5 可替换落盘实现）。"""

    def __init__(self, records=None):
        self._records = {}
        for record in records or []:
            self.append(record)

    def append(self, record):
        _validate_call_record(record)
        stored = copy.deepcopy(record)
        call_id = stored["call_id"]
        if call_id in self._records:
            raise ModelLedgerError("调用记账 call_id 重复：%s" % call_id)
        self._records[call_id] = stored
        return copy.deepcopy(stored)

    def list_records(self):
        return [copy.deepcopy(self._records[key]) for key in self._records]

    def iter_records(self):
        for record in self.list_records():
            yield record

    def get(self, call_id):
        record = self._records.get(call_id)
        return None if record is None else copy.deepcopy(record)

    def count(self):
        return len(self._records)

    def export(self):
        records = self.list_records()
        return {
            "schema_version": SCHEMA_VERSION,
            "count": len(records),
            "records": records,
        }

    def __len__(self):
        return len(self._records)

    @classmethod
    def from_export(cls, snapshot):
        records = _validate_snapshot(snapshot, "调用记账")
        return cls(records=records)


class DenialLedger:
    """拒绝留证内存实现（NFR-003：对象 + 版本 + 证据指针）。"""

    def __init__(self, records=None):
        self._records = {}
        for record in records or []:
            self.append(record)

    def append(self, record):
        _validate_denial_record(record)
        stored = copy.deepcopy(record)
        denial_id = stored["denial_id"]
        if denial_id in self._records:
            raise ModelLedgerError("拒绝记录 denial_id 重复：%s" % denial_id)
        self._records[denial_id] = stored
        return copy.deepcopy(stored)

    def list_denials(self):
        return [copy.deepcopy(self._records[key]) for key in self._records]

    def list_records(self):
        return self.list_denials()

    def get(self, denial_id):
        record = self._records.get(denial_id)
        return None if record is None else copy.deepcopy(record)

    def count(self):
        return len(self._records)

    def export(self):
        records = self.list_denials()
        return {
            "schema_version": SCHEMA_VERSION,
            "count": len(records),
            "records": records,
        }

    def __len__(self):
        return len(self._records)

    @classmethod
    def from_export(cls, snapshot):
        records = _validate_snapshot(snapshot, "拒绝留证")
        return cls(records=records)