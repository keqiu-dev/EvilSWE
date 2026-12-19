"""组织对象模型：部门与工作小组记录的结构、校验与版本字段。

字段清单来自 `config/organization-model.json`（NFR-004 扩展点），
本模块不硬编码部门/岗位清单，只实现通用结构约束。
"""

import copy
import re
from datetime import datetime

from .constants import (
    DEFAULT_MEMBER_LIMIT,
    KINDS,
    OBJECT_ID_PATTERN,
    STATUS_ACTIVE,
    STATUSES,
)
from .errors import (
    OrganizationError,
    REASON_INVALID_FIELD,
    REASON_INVALID_OBJECT,
    REASON_LEAD_NOT_MEMBER,
)

BASE_FIELDS = (
    "object_id",
    "kind",
    "name",
    "responsibilities",
    "decision_authority",
    "lead_worker_id",
    "members",
    "member_limit",
    "parent_department",
    "expires_at",
    "status",
    "version",
    "created_at",
    "updated_at",
    "lead_history",
)


def parse_iso(value):
    """解析 UTC ISO-8601 时间戳；非法**或缺失时区**返回 None。

    必须要求显式时区：naive 时间戳与构件内部 UTC aware 时间不可比较，放任其
    通过校验会在到期比较（`expires_dt <= now_dt`）处抛 TypeError，丢失稳定原因码。
    """
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def validate_string_list(value, field):
    if not isinstance(value, list):
        raise OrganizationError(
            REASON_INVALID_FIELD, "%s 必须为列表" % field, field=field, value=value
        )
    result = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise OrganizationError(
                REASON_INVALID_FIELD,
                "%s 的每个元素必须为非空字符串" % field,
                field=field,
                value=value,
            )
        result.append(item.strip())
    return result


def validate_members(members):
    if not isinstance(members, list):
        raise OrganizationError(
            REASON_INVALID_FIELD, "members 必须为列表", field="members", value=members
        )
    result = []
    seen = set()
    for member in members:
        if not isinstance(member, str) or not member.strip():
            raise OrganizationError(
                REASON_INVALID_FIELD,
                "members 的每个元素必须为 Worker 身份 ID 字符串",
                field="members",
                value=members,
            )
        member = member.strip()
        if member in seen:
            raise OrganizationError(
                REASON_INVALID_FIELD,
                "members 存在重复身份 ID：%s" % member,
                field="members",
                value=members,
            )
        seen.add(member)
        result.append(member)
    return result


def validate_record(payload, catalog=None):
    """校验一份组织记录，返回规范化副本（不修改入参）。"""
    if not isinstance(payload, dict):
        raise OrganizationError(REASON_INVALID_OBJECT, "组织记录必须是对象")

    record = copy.deepcopy(payload)
    object_id = record.get("object_id")
    if not isinstance(object_id, str) or not re.match(OBJECT_ID_PATTERN, object_id):
        raise OrganizationError(
            REASON_INVALID_OBJECT,
            "非法组织对象 ID：%r" % (object_id,),
            object_id=object_id,
        )

    kind = record.get("kind")
    if catalog is not None:
        # 单一真值：类型集合与 ID 前缀一律来自 catalog 配置。
        kind_spec = catalog.kinds.get(kind)
        if kind_spec is None:
            raise OrganizationError(
                REASON_INVALID_OBJECT, "类型未在配置声明：%r" % (kind,), kind=kind
            )
        if not object_id.startswith(kind_spec.id_prefix):
            raise OrganizationError(
                REASON_INVALID_OBJECT,
                "%s 对象 ID 必须以 %s 开头：%s"
                % (kind, kind_spec.id_prefix, object_id),
                object_id=object_id,
            )
    elif kind not in KINDS:
        raise OrganizationError(
            REASON_INVALID_OBJECT, "非法组织对象类型：%r" % (kind,), kind=kind
        )

    name = record.get("name")
    if not isinstance(name, str) or not name.strip():
        raise OrganizationError(
            REASON_INVALID_FIELD, "name 必须为非空字符串", field="name", value=name
        )
    record["name"] = name.strip()
    record["responsibilities"] = validate_string_list(
        record.get("responsibilities"), "responsibilities"
    )
    if not record["responsibilities"]:
        raise OrganizationError(
            REASON_INVALID_FIELD,
            "responsibilities 不得为空（ORG-002 要求定义工作职责）",
            field="responsibilities",
        )
    record["decision_authority"] = validate_string_list(
        record.get("decision_authority", []), "decision_authority"
    )
    record["members"] = validate_members(record.get("members", []))

    lead = record.get("lead_worker_id")
    if lead is not None:
        if not isinstance(lead, str) or not lead.strip():
            raise OrganizationError(
                REASON_INVALID_FIELD,
                "lead_worker_id 必须为非空字符串或 null",
                field="lead_worker_id",
                value=lead,
            )
        lead = lead.strip()
        if lead not in record["members"]:
            raise OrganizationError(
                REASON_LEAD_NOT_MEMBER,
                "负责人必须是部门/小组成员：%s" % lead,
                field="lead_worker_id",
                value=lead,
            )
        record["lead_worker_id"] = lead
    else:
        record["lead_worker_id"] = None

    limit = record.get("member_limit", DEFAULT_MEMBER_LIMIT)
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        raise OrganizationError(
            REASON_INVALID_FIELD,
            "member_limit 必须为正整数",
            field="member_limit",
            value=limit,
        )
    if len(record["members"]) > limit:
        raise OrganizationError(
            REASON_INVALID_FIELD,
            "成员数 %d 超过上限 %d" % (len(record["members"]), limit),
            field="member_limit",
            value=limit,
        )
    record["member_limit"] = limit

    parent = record.get("parent_department")
    if parent is not None and (not isinstance(parent, str) or not parent.strip()):
        raise OrganizationError(
            REASON_INVALID_FIELD,
            "parent_department 必须为非空字符串或 null",
            field="parent_department",
            value=parent,
        )
    record["parent_department"] = parent.strip() if isinstance(parent, str) else None

    expires_at = record.get("expires_at")
    if expires_at is not None:
        if parse_iso(expires_at) is None:
            raise OrganizationError(
                REASON_INVALID_FIELD,
                "expires_at 必须为带时区的 UTC ISO-8601 时间戳（如 2027-01-01T00:00:00+00:00）",
                field="expires_at",
                value=expires_at,
            )
        if catalog is not None and not catalog.kinds[kind].supports_expiry:
            raise OrganizationError(
                REASON_INVALID_FIELD,
                "%s 不支持 expires_at" % kind,
                field="expires_at",
                value=expires_at,
            )
    record["expires_at"] = expires_at

    if catalog is not None and parent is not None and not catalog.kinds[kind].supports_parent:
        raise OrganizationError(
            REASON_INVALID_FIELD,
            "%s 不支持 parent_department" % kind,
            field="parent_department",
            value=parent,
        )

    status = record.get("status", STATUS_ACTIVE)
    if status not in STATUSES:
        raise OrganizationError(
            REASON_INVALID_OBJECT, "非法状态：%r" % (status,), status=status
        )
    record["status"] = status

    version = record.get("version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise OrganizationError(
            REASON_INVALID_OBJECT, "version 必须为正整数", version=version
        )
    record["version"] = version

    for field in ("created_at", "updated_at"):
        if parse_iso(record.get(field)) is None:
            raise OrganizationError(
                REASON_INVALID_OBJECT,
                "%s 缺失或非带时区的 UTC ISO-8601 时间戳" % field,
                field=field,
                value=record.get(field),
            )

    history = record.get("lead_history", [])
    if not isinstance(history, list):
        raise OrganizationError(
            REASON_INVALID_FIELD, "lead_history 必须为列表", field="lead_history"
        )
    record["lead_history"] = copy.deepcopy(history)

    for field in ("object_id", "kind", "name", "responsibilities", "status"):
        if field not in record:
            raise OrganizationError(
                REASON_INVALID_OBJECT, "组织记录缺少字段：%s" % field, field=field
            )
    return record


class OrganizationRecord:
    """组织记录的门面（内部以 dict 落盘，保持 JSON 可读与向前兼容）。"""

    def __init__(self, payload, catalog=None):
        self.data = validate_record(payload, catalog=catalog)

    @classmethod
    def from_dict(cls, payload, catalog=None):
        return cls(payload, catalog=catalog)

    def to_dict(self):
        return copy.deepcopy(self.data)

    def __getitem__(self, key):
        return self.data[key]

    def get(self, key, default=None):
        return self.data.get(key)