"""需求条目模型与记录校验（NFR-002 追溯 ID、NFR-003 假设附依据、NFR-006 防半写）。

本模块只做**结构校验与摘要**，不做识别与生成（识别在 `analyzer`，验收在
`acceptance`，组装在 `manager`）。校验一律失败关闭并附稳定原因码：缺追溯 ID、
类别非法、假设缺依据/待验证项、澄清项缺判定依据、验收条件与示例不成对、
文档游离条目 > 0 都在此拦截。
"""

import copy
import hashlib
import json
import re
import uuid

from .constants import (
    ASSUMPTION_TRACE_PREFIX,
    CATEGORIES,
    CATEGORY_NON_FUNCTIONAL,
    CRITERION_TRACE_PREFIX,
    DOCUMENT_ID_PATTERN,
    DOCUMENT_VERSION_PATTERN,
    EXAMPLE_KIND_PENDING_THRESHOLD,
    EXAMPLE_KINDS,
    EXAMPLE_TRACE_PREFIX,
    ISSUE_KINDS,
    ISSUE_SCOPE_DOCUMENT,
    ISSUE_STATUSES,
    ISSUE_TRACE_PREFIX,
    ITEM_STATUSES,
    NFR_POLICY_TARGET_PROJECT,
    QUANTIFIED_FROM_USER_INPUT,
    REQUIREMENT_TRACE_PREFIX,
    SCHEMA_VERSION,
    STATUS_HYPOTHESIS,
)
from .errors import (
    REASON_INVALID_RECORD,
    REASON_MISSING_BASIS,
    RequirementsError,
)

DOCUMENT_ID_PATTERN_RE = re.compile(DOCUMENT_ID_PATTERN)
VERSION_PATTERN_RE = re.compile(DOCUMENT_VERSION_PATTERN)
REQUIREMENT_ID_RE = re.compile(r"^REQ-\d{3}$")
ASSUMPTION_ID_RE = re.compile(r"^ASM-\d{3}$")
ISSUE_ID_RE = re.compile(r"^QST-\d{3}$")
CRITERION_ID_RE = re.compile(r"^AC-\d{3}$")
EXAMPLE_ID_RE = re.compile(r"^EX-\d{3}$")


def _invalid(message, **details):
    return RequirementsError(REASON_INVALID_RECORD, message, **details)


def new_record_id(prefix):
    """生成 `<前缀><32 位十六进制>` 形态的记录标识。"""
    return prefix + uuid.uuid4().hex


def format_trace(prefix, index):
    """按序号生成追溯 ID（`REQ-001` / `ASM-001` / `QST-001` / `AC-001` / `EX-001`）。"""
    return "%s%03d" % (prefix, index)


def canonical_json(payload):
    """稳定序列化（校验和口径单一：排序键 + 紧凑分隔符）。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def record_checksum(record):
    """计算记录摘要（排除 `checksum` 字段自身）。"""
    payload = {key: value for key, value in record.items() if key != "checksum"}
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def seal_record(record):
    """返回带 `checksum` 的记录副本（不修改入参）。"""
    if not isinstance(record, dict):
        raise _invalid("记录必须为对象：%r" % (type(record).__name__,))
    sealed = copy.deepcopy(record)
    sealed["checksum"] = record_checksum(sealed)
    return sealed


def verify_checksum(record):
    """校验记录摘要；缺失或不一致抛 `requirements_invalid_record`。"""
    if not isinstance(record, dict) or not record.get("checksum"):
        raise _invalid("记录缺 checksum（可能半写或未固化）", record=type(record).__name__)
    expected = record_checksum(record)
    if record["checksum"] != expected:
        raise _invalid(
            "记录 checksum 不匹配（疑似被篡改或半写）",
            expected=expected,
            actual=record["checksum"],
        )
    return True


def _require_text(record, field, message=None):
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise _invalid(message or "字段 %r 必须为非空字符串" % field, field=field)
    return value.strip()


def validate_requirement(record):
    """校验一条需求条目（RE-002/RE-003/RE-006 口径）。"""
    if not isinstance(record, dict):
        raise _invalid("需求条目必须为对象")
    trace_id = record.get("trace_id")
    if not isinstance(trace_id, str) or not REQUIREMENT_ID_RE.match(trace_id):
        raise _invalid("需求条目缺合法追溯 ID（REQ-###）", trace_id=trace_id)
    category = record.get("category")
    if category not in CATEGORIES:
        raise _invalid("需求类别非法：%r" % (category,), category=category)
    status = record.get("status")
    if status not in ITEM_STATUSES:
        raise _invalid("需求条目状态非法：%r" % (status,), status=status)
    _require_text(record, "text")
    _require_text(record, "source_clause")
    if category == CATEGORY_NON_FUNCTIONAL:
        _require_text(record, "nfr_code", "非功能需求必须带类目码")
        _require_text(record, "nfr_name", "非功能需求必须带类目名称")
        quantified = record.get("quantified")
        if quantified is not None and (
            not isinstance(quantified, str) or not quantified.strip()
        ):
            raise _invalid("量化阈值必须为非空字符串或 None", quantified=quantified)
        source = record.get("quantified_from")
        if source not in (None, QUANTIFIED_FROM_USER_INPUT):
            raise _invalid(
                "量化口径来源只能是用户原文（不预置基线）", quantified_from=source
            )
        if quantified is not None and source != QUANTIFIED_FROM_USER_INPUT:
            raise _invalid(
                "已量化阈值必须标记来源于用户原文", quantified_from=source
            )
    else:
        if record.get("nfr_code") is not None:
            raise _invalid("功能需求不应带非功能类目码", nfr_code=record.get("nfr_code"))
    return record


def validate_assumption(record):
    """校验一条待验证假设（RE-003 / NFR-003：必附依据与待验证项）。"""
    if not isinstance(record, dict):
        raise _invalid("假设条目必须为对象")
    trace_id = record.get("trace_id")
    if not isinstance(trace_id, str) or not ASSUMPTION_ID_RE.match(trace_id):
        raise _invalid("假设条目缺合法追溯 ID（ASM-###）", trace_id=trace_id)
    _require_text(record, "requirement")
    basis = record.get("basis")
    if not isinstance(basis, str) or not basis.strip():
        raise RequirementsError(
            REASON_MISSING_BASIS,
            "推测假设必须附推测依据（NFR-003）",
            trace_id=trace_id,
            field="basis",
        )
    verify_by = record.get("verify_by")
    if not isinstance(verify_by, str) or not verify_by.strip():
        raise RequirementsError(
            REASON_MISSING_BASIS,
            "推测假设必须附待验证项（NFR-003）",
            trace_id=trace_id,
            field="verify_by",
        )
    _require_text(record, "question")
    status = record.get("status", STATUS_HYPOTHESIS)
    if status != STATUS_HYPOTHESIS:
        raise _invalid("假设条目状态必须为 hypothesis", status=status)
    record["status"] = STATUS_HYPOTHESIS
    record.setdefault("assumption", True)
    return record


def validate_issue(record):
    """校验一条澄清项（RE-004 歧义/冲突/遗漏）。"""
    if not isinstance(record, dict):
        raise _invalid("澄清项必须为对象")
    trace_id = record.get("trace_id")
    if not isinstance(trace_id, str) or not ISSUE_ID_RE.match(trace_id):
        raise _invalid("澄清项缺合法追溯 ID（QST-###）", trace_id=trace_id)
    kind = record.get("kind")
    if kind not in ISSUE_KINDS:
        raise _invalid("澄清项类别非法：%r" % (kind,), kind=kind)
    status = record.get("status")
    if status not in ISSUE_STATUSES:
        raise _invalid("澄清项状态非法：%r" % (status,), status=status)
    _require_text(record, "basis")
    _require_text(record, "question")
    ref = record.get("requirement_ref")
    if ref != ISSUE_SCOPE_DOCUMENT and not (
        isinstance(ref, str) and REQUIREMENT_ID_RE.match(ref)
    ):
        raise _invalid(
            "澄清项必须挂靠需求条目或标记为文档作用域", requirement_ref=ref
        )
    return record


def validate_criterion(record):
    """校验一条验收条件（RE-008）。"""
    if not isinstance(record, dict):
        raise _invalid("验收条件必须为对象")
    trace_id = record.get("trace_id")
    if not isinstance(trace_id, str) or not CRITERION_ID_RE.match(trace_id):
        raise _invalid("验收条件缺合法追溯 ID（AC-###）", trace_id=trace_id)
    ref = record.get("requirement_ref")
    if not isinstance(ref, str) or not REQUIREMENT_ID_RE.match(ref):
        raise _invalid("验收条件必须挂靠需求条目", requirement_ref=ref)
    _require_text(record, "given")
    _require_text(record, "when")
    _require_text(record, "then")
    if not isinstance(record.get("measurable"), bool):
        raise _invalid("验收条件必须声明 measurable 布尔值")
    return record


def validate_example(record):
    """校验一条验收示例（RE-008：与验收条件成对）。"""
    if not isinstance(record, dict):
        raise _invalid("验收示例必须为对象")
    trace_id = record.get("trace_id")
    if not isinstance(trace_id, str) or not EXAMPLE_ID_RE.match(trace_id):
        raise _invalid("验收示例缺合法追溯 ID（EX-###）", trace_id=trace_id)
    criterion_id = record.get("criterion_id")
    if not isinstance(criterion_id, str) or not CRITERION_ID_RE.match(criterion_id):
        raise _invalid("验收示例必须挂靠验收条件", criterion_id=criterion_id)
    kind = record.get("kind")
    if kind not in EXAMPLE_KINDS:
        raise _invalid("验收示例形态非法：%r" % (kind,), kind=kind)
    _require_text(record, "input")
    _require_text(record, "expected_output")
    return record


def _require_list(record, field):
    value = record.get(field)
    if not isinstance(value, list):
        raise _invalid("字段 %r 必须为列表" % field, field=field)
    return value


def validate_document(record):
    """校验一份完整需求文档（NFR-002 追溯 / NFR-006 版本化与游离条目 0）。"""
    if not isinstance(record, dict):
        raise _invalid("需求文档必须为对象")
    document_id = record.get("document_id")
    if not isinstance(document_id, str) or not DOCUMENT_ID_PATTERN_RE.match(document_id):
        raise _invalid("需求文档缺合法文档 ID", document_id=document_id)
    if record.get("schema_version") != SCHEMA_VERSION:
        raise _invalid(
            "需求文档 schema_version 非法", schema_version=record.get("schema_version")
        )
    version = record.get("version")
    if not isinstance(version, str) or not VERSION_PATTERN_RE.match(version):
        raise _invalid("需求文档版本号非法（应为 vX.Y）", version=version)
    history = _require_list(record, "version_history")
    if not history:
        raise _invalid("需求文档必须登记版本历史")
    if record.get("nfr_policy") != NFR_POLICY_TARGET_PROJECT:
        raise _invalid("非功能需求口径必须为 target_project_only", nfr_policy=record.get("nfr_policy"))
    _require_text(record, "source")
    items = _require_list(record, "items")
    if not items:
        raise _invalid("需求文档必须至少含一条需求条目")
    for item in items:
        validate_requirement(item)
    item_ids = {item["trace_id"] for item in items}
    for assumption in _require_list(record, "assumptions"):
        validate_assumption(assumption)
        ref = assumption.get("requirement_ref")
        if ref != ISSUE_SCOPE_DOCUMENT and ref not in item_ids:
            raise _invalid(
                "假设条目挂靠的需求条目不存在（游离条目）",
                trace_id=assumption.get("trace_id"),
                requirement_ref=ref,
            )
    for issue in _require_list(record, "issues"):
        validate_issue(issue)
        ref = issue.get("requirement_ref")
        if ref != ISSUE_SCOPE_DOCUMENT and ref not in item_ids:
            raise _invalid(
                "澄清项挂靠的需求条目不存在（游离条目）",
                trace_id=issue.get("trace_id"),
                requirement_ref=ref,
            )
    acceptance = record.get("acceptance")
    if not isinstance(acceptance, dict):
        raise _invalid("需求文档缺验收段")
    criteria = acceptance.get("criteria")
    examples = acceptance.get("examples")
    if not isinstance(criteria, list) or not isinstance(examples, list):
        raise _invalid("验收段 criteria/examples 必须为列表")
    for criterion in criteria:
        validate_criterion(criterion)
        if criterion["requirement_ref"] not in item_ids:
            raise _invalid(
                "验收条件挂靠的需求条目不存在（游离条目）",
                trace_id=criterion.get("trace_id"),
            )
    criterion_ids = {row["trace_id"] for row in criteria}
    for example in examples:
        validate_example(example)
        if example["criterion_id"] not in criterion_ids:
            raise _invalid(
                "验收示例挂靠的验收条件不存在（游离条目）",
                trace_id=example.get("trace_id"),
            )
    if len(criteria) != len(examples):
        raise _invalid(
            "验收条件与验收示例必须成对出现",
            criteria=len(criteria),
            examples=len(examples),
        )
    if acceptance.get("pair_count") != len(criteria):
        raise _invalid(
            "验收段 pair_count 与实际条数不一致",
            pair_count=acceptance.get("pair_count"),
            criteria=len(criteria),
        )
    verify_checksum(record)
    return record


def unfinished_threshold_kind():
    """未量化非功能项使用的示例形态（供 acceptance 与校验共用，避免口径分叉）。"""
    return EXAMPLE_KIND_PENDING_THRESHOLD


TRACE_PREFIXES = (
    REQUIREMENT_TRACE_PREFIX,
    ASSUMPTION_TRACE_PREFIX,
    ISSUE_TRACE_PREFIX,
    CRITERION_TRACE_PREFIX,
    EXAMPLE_TRACE_PREFIX,
)