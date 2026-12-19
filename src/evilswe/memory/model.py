"""记忆条目模型：结构校验、归属映射与去重键。

字段清单来自 `config/memory-model.json`（NFR-004 扩展点）；绑定字段
（`git_sha` + `doc_version`）复用持久化构件的 NFR-006 校验，避免两处口径漂移。
归属校验（层级 ↔ 命名空间 ↔ 适用范围）在建模期即拒绝不匹配的组合，ACL 由存储层
强制执行而非查询层过滤（ADR-0004 §9）。
"""

import copy
import datetime
import re
import uuid
from typing import NoReturn

from ..persistence.errors import PersistenceError
from ..persistence.model import validate_binding
from .constants import ENTRY_ID_PATTERN, ENTRY_ID_PREFIX, SCHEMA_VERSION
from .errors import (
    REASON_INVALID_ENTRY,
    REASON_INVALID_SOURCE,
    REASON_INVALID_STATUS,
    REASON_UNBOUND_ENTRY,
    REASON_UNKNOWN_LAYER,
    MemoryError,
)

_SCOPE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
UTC = datetime.timezone.utc


def new_entry_id():
    return ENTRY_ID_PREFIX + uuid.uuid4().hex


def _fail(reason, message, **details) -> NoReturn:
    raise MemoryError(reason, message, **details)


def parse_timestamp(value, field="created_at"):
    """解析带时区的 UTC ISO-8601 时间戳；缺失时区视为非法（不可与内部 UTC 比较）。"""
    if not isinstance(value, str) or not value.strip():
        _fail(REASON_INVALID_ENTRY, "时间戳非法：%r" % (value,), field=field)
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        _fail(REASON_INVALID_ENTRY, "时间戳不可解析：%r" % (value,), field=field)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        _fail(REASON_INVALID_ENTRY, "时间戳必须带时区：%r" % (value,), field=field)
    return parsed.astimezone(UTC).isoformat()


def validate_source(source, catalog):
    if not isinstance(source, dict):
        _fail(REASON_INVALID_SOURCE, "source 必须是对象", source=source)
    kind = source.get("kind")
    if kind not in catalog.source_kinds:
        _fail(
            REASON_INVALID_SOURCE,
            "来源类型未在配置声明：%r" % (kind,),
            kind=kind,
        )
    ref = source.get("ref")
    if not isinstance(ref, str) or not ref.strip():
        _fail(REASON_INVALID_SOURCE, "来源必须带非空 ref（可追溯）", kind=kind, ref=ref)
    normalized = copy.deepcopy(source)
    normalized["kind"] = kind
    normalized["ref"] = ref.strip()
    for key, value in normalized.items():
        if key in ("kind", "ref"):
            continue
        if value is not None and not isinstance(value, (str, int, float, bool, list, dict)):
            _fail(REASON_INVALID_SOURCE, "来源附加字段类型不支持：%s" % key, field=key)
    return normalized


def validate_scope(scope, layer, catalog):
    if not isinstance(scope, dict):
        _fail(REASON_INVALID_ENTRY, "scope 必须是对象", scope=scope)
    expected = catalog.scope_kind_for(layer)
    kind = scope.get("kind")
    if kind != expected:
        _fail(
            REASON_INVALID_ENTRY,
            "层 %s 的适用范围类型必须是 %s：%r" % (layer, expected, kind),
            layer=layer,
            expected=expected,
            kind=kind,
        )
    scope_id = scope.get("id")
    if not isinstance(scope_id, str) or not _SCOPE_ID_PATTERN.match(scope_id.strip()):
        _fail(
            REASON_INVALID_ENTRY,
            "适用范围必须带合法 id：%r" % (scope_id,),
            layer=layer,
            scope_id=scope_id,
        )
    return {"kind": kind, "id": scope_id.strip()}


def validate_topics(topics):
    if topics is None:
        return []
    if not isinstance(topics, list):
        _fail(REASON_INVALID_ENTRY, "topics 必须是列表", topics=topics)
    normalized = []
    for topic in topics:
        if not isinstance(topic, str) or not topic.strip():
            _fail(REASON_INVALID_ENTRY, "topics 元素必须为非空字符串", topics=topics)
        normalized.append(topic.strip())
    return normalized


def validate_binding_fields(binding):
    if not isinstance(binding, dict):
        _fail(REASON_UNBOUND_ENTRY, "binding 必须是对象", binding=binding)
    try:
        git_sha, doc_version = validate_binding(
            binding.get("git_sha"), binding.get("doc_version")
        )
    except PersistenceError as exc:
        _fail(
            REASON_UNBOUND_ENTRY,
            "记忆条目缺少有效绑定（NFR-006）：%s" % exc.message,
            git_sha=binding.get("git_sha"),
            doc_version=binding.get("doc_version"),
        )
    return {"git_sha": git_sha, "doc_version": doc_version}


def validate_entry(payload, catalog):
    """校验并规范化一条记忆条目；返回可直接落盘的字典（不修改入参）。"""
    if not isinstance(payload, dict):
        _fail(REASON_INVALID_ENTRY, "记忆条目必须是对象")

    layer = payload.get("layer")
    if layer not in catalog.layers:
        _fail(REASON_UNKNOWN_LAYER, "未声明的记忆层级：%r" % (layer,), layer=layer)

    content = payload.get("content")
    if not isinstance(content, str) or not content.strip():
        _fail(REASON_INVALID_ENTRY, "记忆内容必须为非空字符串", layer=layer)

    status = payload.get("status", "valid")
    if status not in catalog.statuses:
        _fail(REASON_INVALID_STATUS, "非法的记忆状态：%r" % (status,), status=status)

    entry_id = payload.get("entry_id")
    if entry_id is None:
        entry_id = new_entry_id()
    elif not isinstance(entry_id, str) or not re.match(ENTRY_ID_PATTERN, entry_id):
        _fail(REASON_INVALID_ENTRY, "非法记忆条目 ID：%r" % (entry_id,), entry_id=entry_id)

    created_at = parse_timestamp(payload.get("created_at"), field="created_at")
    updated_at = parse_timestamp(
        payload.get("updated_at") or created_at, field="updated_at"
    )

    verified = payload.get("verified", False)
    if not isinstance(verified, bool):
        _fail(REASON_INVALID_ENTRY, "verified 必须是布尔值", verified=verified)
    shareable = payload.get("shareable", False)
    if not isinstance(shareable, bool):
        _fail(REASON_INVALID_ENTRY, "shareable 必须是布尔值", shareable=shareable)

    superseded_by = payload.get("superseded_by")
    if superseded_by is not None and (
        not isinstance(superseded_by, str) or not superseded_by.strip()
    ):
        _fail(
            REASON_INVALID_ENTRY,
            "superseded_by 必须为非空字符串或省略",
            superseded_by=superseded_by,
        )

    conflict = payload.get("conflict")
    if conflict is not None and not isinstance(conflict, dict):
        _fail(REASON_INVALID_ENTRY, "conflict 标记必须是对象", layer=layer)

    history = payload.get("history", [])
    if not isinstance(history, list) or any(not isinstance(item, dict) for item in history):
        _fail(REASON_INVALID_ENTRY, "history 必须是对象列表", layer=layer)

    entry = {
        "schema_version": SCHEMA_VERSION,
        "entry_id": entry_id,
        "layer": layer,
        "content": content.strip(),
        "topics": validate_topics(payload.get("topics")),
        "source": validate_source(payload.get("source"), catalog),
        "scope": validate_scope(payload.get("scope"), layer, catalog),
        "status": status,
        "binding": validate_binding_fields(payload.get("binding")),
        "verified": verified,
        "shareable": shareable,
        "superseded_by": superseded_by.strip() if superseded_by else None,
        "conflict": copy.deepcopy(conflict) if conflict else None,
        "created_at": created_at,
        "updated_at": updated_at,
        "history": copy.deepcopy(history),
    }
    return entry


def entry_namespace(entry, catalog):
    """条目归属命名空间（层↔命名空间唯一映射）。"""
    namespace = catalog.namespace_for(entry.get("layer"))
    if not namespace:
        _fail(
            REASON_UNKNOWN_LAYER,
            "条目层级没有命名空间映射：%r" % (entry.get("layer"),),
            layer=entry.get("layer"),
        )
    return namespace


def content_key(entry):
    """去重键：内容规范化（去首尾空白、折叠内部空白）。"""
    return re.sub(r"\s+", " ", str(entry.get("content", "")).strip())


def dedupe_key(entry, catalog):
    if getattr(catalog, "dedupe", "content") == "content_and_layer":
        return (entry.get("layer"), content_key(entry))
    return content_key(entry)


__all__ = [
    "content_key",
    "dedupe_key",
    "entry_namespace",
    "new_entry_id",
    "parse_timestamp",
    "validate_binding_fields",
    "validate_entry",
    "validate_scope",
    "validate_source",
    "validate_topics",
]