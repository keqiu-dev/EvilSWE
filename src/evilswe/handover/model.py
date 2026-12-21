"""交接包与交接单模型：结构校验、版本绑定与 checksum 防半写。

字段清单与段落必需性来自 `config/handover-model.json`（NFR-004 扩展点）；
绑定字段（`git_sha` + `doc_version`）复用持久化构件的 NFR-006 校验，避免两处口径
漂移；checksum 覆盖交接包内容与绑定，读取时复核，半写/漂移即拒绝（fail-closed）。
"""

import copy
import datetime
import hashlib
import json
import re
import uuid

from ..persistence.errors import PersistenceError
from ..persistence.model import validate_binding
from .constants import (
    HANDOVER_ID_PATTERN,
    HANDOVER_ID_PREFIX,
    SCHEMA_VERSION,
    SECTION_NAMES,
    STATUS_BOUND,
    STATUS_CONFIRMED,
    STATUS_INCOMPLETE,
    STATUS_PACKED,
    STATUS_TRANSFERRED,
    STATUSES,
)
from .errors import (
    REASON_CHECKSUM_MISMATCH,
    REASON_INVALID_PACKAGE,
    REASON_INVALID_TRIGGER,
    REASON_UNBOUND,
    HandoverError,
)

UTC = datetime.timezone.utc

# 状态 → 必须已落库的证据字段（状态-证据一致性；缺失即视为记录非法）
REQUIRED_EVIDENCE = {
    STATUS_PACKED: ("package",),
    STATUS_INCOMPLETE: ("package",),
    STATUS_BOUND: ("package",),
    STATUS_TRANSFERRED: ("package", "transfer"),
    STATUS_CONFIRMED: ("package", "transfer", "acceptance"),
}


def new_handover_id():
    return HANDOVER_ID_PREFIX + uuid.uuid4().hex


def parse_datetime(value, field="created_at"):
    """解析带时区的 UTC ISO-8601 时间戳为 aware datetime；缺失时区视为非法。"""
    if not isinstance(value, str) or not value.strip():
        raise HandoverError(
            REASON_INVALID_PACKAGE, "时间戳非法：%r" % (value,), field=field
        )
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        raise HandoverError(
            REASON_INVALID_PACKAGE, "时间戳不可解析：%r" % (value,), field=field
        )
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise HandoverError(
            REASON_INVALID_PACKAGE, "时间戳必须带时区：%r" % (value,), field=field
        )
    return parsed.astimezone(UTC)


def parse_timestamp(value, field="created_at"):
    """规范化时间戳为带时区的 UTC ISO-8601 字符串。"""
    return parse_datetime(value, field=field).isoformat()


def validate_binding_fields(binding):
    if not isinstance(binding, dict):
        raise HandoverError(REASON_UNBOUND, "binding 必须是对象", binding=binding)
    try:
        git_sha, doc_version = validate_binding(
            binding.get("git_sha"), binding.get("doc_version")
        )
    except PersistenceError as exc:
        raise HandoverError(
            REASON_UNBOUND,
            "交接包缺少有效版本绑定（NFR-006）：%s" % exc.message,
            git_sha=binding.get("git_sha"),
            doc_version=binding.get("doc_version"),
        )
    return {"git_sha": git_sha, "doc_version": doc_version}


def package_checksum(sections, binding, missing_sections, packed_at):
    """交接包 checksum：打包时间 + 内容 + 绑定 + 缺失清单的确定性摘要。

    `packed_at` 必须纳入：打包时间属交接包自身字段，不覆盖时改写它不会触发任何
    校验（半写/漂移漏检）。
    """
    payload = {
        "packed_at": packed_at,
        "sections": sections,
        "binding": binding,
        "missing_sections": list(missing_sections),
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_package(package):
    """校验交接包结构并复核 checksum；返回深拷贝。"""
    if not isinstance(package, dict):
        raise HandoverError(REASON_INVALID_PACKAGE, "交接包必须是对象")
    sections = package.get("sections")
    if not isinstance(sections, dict):
        raise HandoverError(REASON_INVALID_PACKAGE, "交接包缺少 sections 对象")
    if set(sections) != set(SECTION_NAMES):
        raise HandoverError(
            REASON_INVALID_PACKAGE,
            "交接包段落必须恰为七类内容项：缺 %s"
            % sorted(set(SECTION_NAMES) - set(sections)),
            sections=sorted(sections),
        )
    for name in SECTION_NAMES:
        entries = sections[name]
        if not isinstance(entries, list):
            raise HandoverError(
                REASON_INVALID_PACKAGE,
                "交接包段落 %s 必须是列表" % name,
                section=name,
            )
        if any(not isinstance(item, dict) for item in entries):
            raise HandoverError(
                REASON_INVALID_PACKAGE,
                "交接包段落 %s 的元素必须是对象" % name,
                section=name,
            )
    binding = validate_binding_fields(package.get("binding"))
    packed_at = package.get("packed_at")
    if not isinstance(packed_at, str) or not packed_at.strip():
        raise HandoverError(
            REASON_INVALID_PACKAGE,
            "交接包缺少打包时间 packed_at：%r" % (packed_at,),
            field="packed_at",
        )
    # 只校验格式与时区，不重排取值：checksum 已按原值计算，规范化会让
    # 同一份记录在写入与回读时算出不同摘要。
    parse_timestamp(packed_at, field="packed_at")
    missing = package.get("missing_sections", [])
    if not isinstance(missing, list):
        raise HandoverError(
            REASON_INVALID_PACKAGE, "missing_sections 必须是列表"
        )
    for name in missing:
        if name not in SECTION_NAMES:
            raise HandoverError(
                REASON_INVALID_PACKAGE,
                "missing_sections 含未声明段落：%r" % (name,),
            )
    complete = package.get("complete")
    if not isinstance(complete, bool):
        raise HandoverError(
            REASON_INVALID_PACKAGE, "complete 必须是布尔值", complete=complete
        )
    if bool(missing) == bool(complete):
        raise HandoverError(
            REASON_INVALID_PACKAGE,
            "complete 标记与 missing_sections 不一致（缺失即不完整）",
            complete=complete,
            missing_sections=missing,
        )
    expected = package_checksum(sections, binding, missing, packed_at)
    if package.get("checksum") != expected:
        raise HandoverError(
            REASON_CHECKSUM_MISMATCH,
            "交接包 checksum 校验失败（半写或内容漂移）",
            checksum=package.get("checksum"),
            expected=expected,
        )
    normalized = copy.deepcopy(package)
    normalized["binding"] = binding
    return normalized


def validate_trigger(trigger, catalog):
    if not isinstance(trigger, dict):
        raise HandoverError(REASON_INVALID_TRIGGER, "trigger 必须是对象")
    trigger_type = trigger.get("type")
    if trigger_type not in catalog.trigger_types:
        raise HandoverError(
            REASON_INVALID_TRIGGER,
            "离岗触发类型未在配置声明：%r" % (trigger_type,),
            type=trigger_type,
        )
    actor = trigger.get("actor")
    if not isinstance(actor, str) or not actor.strip():
        raise HandoverError(REASON_INVALID_TRIGGER, "trigger.actor 必须非空")
    reason = trigger.get("reason", "")
    if not isinstance(reason, str):
        raise HandoverError(REASON_INVALID_TRIGGER, "trigger.reason 必须是字符串")
    normalized = copy.deepcopy(trigger)
    normalized["type"] = trigger_type
    normalized["actor"] = actor.strip()
    normalized["reason"] = reason
    normalized["at"] = parse_timestamp(trigger.get("at"), field="trigger.at")
    return normalized


def validate_record(record, catalog):
    """校验一条交接单记录（存储读取路径）；返回深拷贝。"""
    if not isinstance(record, dict):
        raise HandoverError(REASON_INVALID_PACKAGE, "交接单记录必须是对象")
    handover_id = record.get("handover_id")
    if not isinstance(handover_id, str) or not re.match(HANDOVER_ID_PATTERN, handover_id):
        raise HandoverError(
            REASON_INVALID_PACKAGE,
            "非法交接单 ID：%r" % (handover_id,),
            handover_id=handover_id,
        )
    if record.get("schema_version") != SCHEMA_VERSION:
        raise HandoverError(
            REASON_INVALID_PACKAGE,
            "交接单 schema_version 不支持：%r" % (record.get("schema_version"),),
        )
    worker_id = record.get("worker_id")
    if not isinstance(worker_id, str) or not worker_id.strip():
        raise HandoverError(REASON_INVALID_PACKAGE, "交接单缺少离岗 Worker 身份")
    status = record.get("status")
    if status not in STATUSES:
        raise HandoverError(
            REASON_INVALID_PACKAGE, "交接单状态非法：%r" % (status,), status=status
        )
    validate_trigger(record.get("trigger"), catalog)
    transitions = record.get("transitions")
    if not isinstance(transitions, list) or any(
        not isinstance(item, dict) for item in transitions
    ):
        raise HandoverError(REASON_INVALID_PACKAGE, "transitions 必须是对象列表")
    package = record.get("package")
    if package is not None:
        package = validate_package(package)
    for field in ("package", "transfer", "acceptance"):
        value = record.get(field)
        if value is not None and (not isinstance(value, dict) or not value):
            raise HandoverError(
                REASON_INVALID_PACKAGE,
                "交接单证据对象为空或类型非法：status=%s field=%s" % (status, field),
                status=status,
                field=field,
            )
    for field in REQUIRED_EVIDENCE.get(status, ()):
        value = record.get(field)
        if not isinstance(value, dict) or not value:
            raise HandoverError(
                REASON_INVALID_PACKAGE,
                "交接单状态与证据不一致：status=%s 缺少 %s" % (status, field),
                status=status,
                field=field,
            )
    return copy.deepcopy(dict(record, package=package))


__all__ = [
    "new_handover_id",
    "package_checksum",
    "parse_datetime",
    "parse_timestamp",
    "validate_binding_fields",
    "validate_package",
    "validate_record",
    "validate_trigger",
]