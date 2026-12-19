"""消息信封与空间记录的结构化校验（十类消息载荷由目录声明驱动）。

校验只做结构与闭集判定：类型是否声明、必填载荷是否齐备、版本绑定与用户决策
三要素是否到位；业务授权（成员、归档）由 manager 负责，投影由 projection 负责。
"""

import datetime
import re
import uuid

from .constants import (
    DECISION_REF_AT,
    KIND_DECISION_RECORD,
    KIND_PROGRESS_REPORT,
    KIND_REVIEW_FEEDBACK,
    KIND_USER_PARTICIPATION,
    MESSAGE_ID_PATTERN,
    OBJECT_ID_PATTERN,
    PROGRESS_MAX,
    PROGRESS_MIN,
    REVIEW_VERDICTS,
    ROLE_DECISION_REQUEST,
    SPACE_ID_PATTERN,
    STATUSES,
    USER_ACTOR_PREFIX,
)
from .errors import (
    BlackboardError,
    REASON_INVALID_ACTOR,
    REASON_INVALID_MESSAGE,
    REASON_INVALID_PAYLOAD,
    REASON_INVALID_SPACE,
    REASON_UNKNOWN_KIND,
)

UTC = datetime.timezone.utc


def new_message_id():
    """生成路径安全的消息 ID（去重键）。"""
    return "msg_%s" % uuid.uuid4().hex


def new_event_id():
    """生成任务事件去重键。"""
    return "event_%s" % uuid.uuid4().hex


def parse_timestamp(value, field="at"):
    """解析 ISO-8601 时间戳；无偏移按 UTC 解释，`Z` 等价 `+00:00`。"""
    if not isinstance(value, str) or not value.strip():
        raise BlackboardError(
            REASON_INVALID_MESSAGE, "时间戳非法：%r" % (value,), field=field
        )
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        raise BlackboardError(
            REASON_INVALID_MESSAGE, "时间戳不可解析：%r" % (value,), field=field
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def normalize_timestamp(value, field="at"):
    """规范化成 UTC ISO-8601（`+00:00` 口径）。"""
    return parse_timestamp(value, field=field).isoformat()


def utc_now_iso(now=None):
    """把注入时钟值规范化为 UTC ISO-8601 字符串。"""
    if now is None:
        return datetime.datetime.now(UTC).isoformat()
    if isinstance(now, datetime.datetime):
        return normalize_timestamp(now.isoformat())
    return normalize_timestamp(now)


def message_latency_ms(message, now=None):
    """消息写入到当前读出之间的毫秒数（呈现延迟口径，nfr-baseline §4）。"""
    written = parse_timestamp(message.get("at"))
    current = parse_timestamp(utc_now_iso(now))
    return max(0.0, (current - written).total_seconds() * 1000.0)


def actor_key(actor):
    """署名主体的比较口径：`user:owner` 与 `owner` 视为同一主体。"""
    if isinstance(actor, str) and actor.startswith(USER_ACTOR_PREFIX):
        return actor[len(USER_ACTOR_PREFIX) :]
    return actor


def _payload_value_ok(value):
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, list):
        return bool(value) and all(_payload_value_ok(item) for item in value)
    if isinstance(value, dict):
        return bool(value)
    return False


def _require_space_id(space_id):
    if not isinstance(space_id, str) or not re.match(SPACE_ID_PATTERN, space_id):
        raise BlackboardError(
            REASON_INVALID_SPACE, "非法空间 ID：%r" % (space_id,), space_id=space_id
        )
    return space_id


def space_id_for_object(object_id):
    """部门/小组组织对象 ID → 黑板空间 ID（`space_<org_id>`）。"""
    if not isinstance(object_id, str) or not re.match(OBJECT_ID_PATTERN, object_id):
        raise BlackboardError(
            REASON_INVALID_SPACE, "非法组织对象 ID：%r" % (object_id,), object_id=object_id
        )
    return "space_%s" % object_id


def validate_message(envelope, catalog):
    """校验并规范化一条消息信封；返回可直接落盘的字典。"""
    if not isinstance(envelope, dict):
        raise BlackboardError(
            REASON_INVALID_MESSAGE,
            "消息信封必须是对象",
            got=type(envelope).__name__,
        )

    space_id = _require_space_id(envelope.get("space_id"))

    kind = envelope.get("kind")
    spec = catalog.get_message_kind(kind)
    if spec is None:
        raise BlackboardError(
            REASON_UNKNOWN_KIND, "未声明的消息类型：%r" % (kind,), kind=kind
        )

    actor = envelope.get("actor")
    if not isinstance(actor, str) or not actor.strip():
        raise BlackboardError(REASON_INVALID_ACTOR, "消息必须署名（actor 非空）", actor=actor)

    at = normalize_timestamp(envelope.get("at"))

    message_id = envelope.get("message_id")
    if message_id is None:
        message_id = new_message_id()
    elif not isinstance(message_id, str) or not re.match(MESSAGE_ID_PATTERN, message_id):
        raise BlackboardError(
            REASON_INVALID_MESSAGE, "非法消息 ID：%r" % (message_id,), message_id=message_id
        )

    seq = envelope.get("seq")
    if seq is not None and (
        not isinstance(seq, int) or isinstance(seq, bool) or seq < 1
    ):
        raise BlackboardError(REASON_INVALID_MESSAGE, "seq 必须为 ≥1 的整数", seq=seq)

    payload = envelope.get("payload")
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise BlackboardError(
            REASON_INVALID_PAYLOAD,
            "载荷必须是对象",
            got=type(payload).__name__,
        )
    payload = dict(payload)
    for field in spec.required_fields:
        if field not in payload or not _payload_value_ok(payload[field]):
            raise BlackboardError(
                REASON_INVALID_PAYLOAD,
                "消息类型 %s 缺少有效载荷字段 %s" % (kind, field),
                kind=kind,
                field=field,
            )

    refs = envelope.get("refs")
    if refs is None:
        refs = {}
    if not isinstance(refs, dict):
        raise BlackboardError(REASON_INVALID_PAYLOAD, "refs 必须是对象", kind=kind)
    refs = dict(refs)

    if kind == KIND_PROGRESS_REPORT:
        progress = payload.get("progress")
        if (
            not isinstance(progress, int)
            or isinstance(progress, bool)
            or not PROGRESS_MIN <= progress <= PROGRESS_MAX
        ):
            raise BlackboardError(
                REASON_INVALID_PAYLOAD,
                "progress 必须是 %d~%d 的整数" % (PROGRESS_MIN, PROGRESS_MAX),
                kind=kind,
                field="progress",
            )
    elif kind == KIND_REVIEW_FEEDBACK:
        verdict = payload.get("verdict")
        if verdict not in REVIEW_VERDICTS:
            raise BlackboardError(
                REASON_INVALID_PAYLOAD,
                "verdict 必须是 %s 之一" % "/".join(REVIEW_VERDICTS),
                kind=kind,
                field="verdict",
            )
    elif kind == KIND_DECISION_RECORD:
        for field in catalog.decision_required_refs:
            if field == DECISION_REF_AT:
                continue  # 信封 at 即 UTC 时间戳，天然齐备
            value = refs.get(field)
            if not isinstance(value, str) or not value.strip():
                raise BlackboardError(
                    REASON_INVALID_PAYLOAD,
                    "正式决策缺少版本绑定 %s（NFR-006）" % field,
                    kind=kind,
                    field=field,
                )
    elif kind == KIND_USER_PARTICIPATION:
        role = payload.get("role")
        if role not in catalog.user_participation_roles:
            raise BlackboardError(
                REASON_INVALID_PAYLOAD,
                "用户角色必须是 %s 之一" % "/".join(catalog.user_participation_roles),
                kind=kind,
                field="role",
            )
        if role == ROLE_DECISION_REQUEST:
            for field in catalog.decision_request_fields:
                if field not in payload or not _payload_value_ok(payload[field]):
                    raise BlackboardError(
                        REASON_INVALID_PAYLOAD,
                        "用户决策请求缺少 %s（NFR-009）" % field,
                        kind=kind,
                        field=field,
                    )

    message = {
        "message_id": message_id,
        "space_id": space_id,
        "kind": kind,
        "actor": actor.strip(),
        "at": at,
        "payload": payload,
        "refs": refs,
    }
    if seq is not None:
        message["seq"] = seq
    return message


def _space_timestamp(value, field):
    try:
        return normalize_timestamp(value, field=field)
    except BlackboardError:
        raise BlackboardError(
            REASON_INVALID_SPACE, "空间时间戳非法：%r" % (value,), field=field
        )


def validate_space(record, catalog):
    """校验并规范化空间元数据；返回可直接落盘的字典。"""
    if not isinstance(record, dict):
        raise BlackboardError(
            REASON_INVALID_SPACE, "空间记录必须是对象", got=type(record).__name__
        )

    space_id = _require_space_id(record.get("space_id"))
    space_kind = record.get("space_kind")
    if catalog.get_space_kind(space_kind) is None:
        raise BlackboardError(
            REASON_INVALID_SPACE, "未声明的空间类型：%r" % (space_kind,), space_kind=space_kind
        )

    name = record.get("name")
    if not isinstance(name, str) or not name.strip():
        raise BlackboardError(REASON_INVALID_SPACE, "空间名称不能为空", space_id=space_id)

    source_object_id = record.get("source_object_id")
    if source_object_id is not None and (
        not isinstance(source_object_id, str)
        or not re.match(OBJECT_ID_PATTERN, source_object_id)
    ):
        raise BlackboardError(
            REASON_INVALID_SPACE,
            "非法来源组织对象 ID：%r" % (source_object_id,),
            space_id=space_id,
        )

    members = record.get("members", [])
    if not isinstance(members, list):
        raise BlackboardError(REASON_INVALID_SPACE, "members 必须是列表", space_id=space_id)
    normalized_members = []
    for member in members:
        if not isinstance(member, str) or not member.strip():
            raise BlackboardError(
                REASON_INVALID_SPACE, "成员 ID 必须是非空字符串", space_id=space_id
            )
        if member.strip() in normalized_members:
            raise BlackboardError(
                REASON_INVALID_SPACE, "成员 ID 重复：%s" % member.strip(), space_id=space_id
            )
        normalized_members.append(member.strip())

    decision_authority = record.get("decision_authority", [])
    if not isinstance(decision_authority, list) or any(
        not isinstance(item, str) or not item.strip() for item in decision_authority
    ):
        raise BlackboardError(
            REASON_INVALID_SPACE, "decision_authority 必须是非空字符串列表", space_id=space_id
        )

    departments = record.get("departments", [])
    if not isinstance(departments, list):
        raise BlackboardError(REASON_INVALID_SPACE, "departments 必须是列表", space_id=space_id)
    normalized_departments = []
    for department in departments:
        if not isinstance(department, str) or not department.strip():
            raise BlackboardError(
                REASON_INVALID_SPACE, "协作部门 ID 必须是非空字符串", space_id=space_id
            )
        if department.strip() in normalized_departments:
            raise BlackboardError(
                REASON_INVALID_SPACE,
                "协作部门 ID 重复：%s" % department.strip(),
                space_id=space_id,
            )
        normalized_departments.append(department.strip())

    status = record.get("status", "active")
    if status not in STATUSES:
        raise BlackboardError(
            REASON_INVALID_SPACE, "非法的空间状态：%r" % (status,), space_id=space_id
        )

    version = record.get("version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise BlackboardError(
            REASON_INVALID_SPACE, "version 必须是 ≥1 的整数", space_id=space_id
        )

    created_at = _space_timestamp(record.get("created_at"), "created_at")
    updated_at = _space_timestamp(record.get("updated_at", created_at), "updated_at")

    return {
        "space_id": space_id,
        "space_kind": space_kind,
        "source_object_id": source_object_id,
        "name": name.strip(),
        "members": normalized_members,
        "decision_authority": [item.strip() for item in decision_authority],
        "departments": normalized_departments,
        "status": status,
        "version": version,
        "created_at": created_at,
        "updated_at": updated_at,
    }