"""黑板模型目录：十类消息、空间类型与性能目标声明（NFR-004 扩展点）。

十类消息的必填载荷、空间类型前缀与性能目标全部由 `config/blackboard-model.json`
声明；新增消息类型或调整必填字段只改配置，不改本构件代码。
"""

import copy
import json

from .constants import (
    DECISION_REF_FIELDS,
    DECISION_REQUEST_FIELDS,
    DEFAULT_CONFIG_PATH,
    DEFAULT_LATENCY_SAMPLE_WINDOW,
    DEFAULT_PRESENTATION_LATENCY_P95_MS,
    DEFAULT_THROUGHPUT_TARGET,
    MESSAGE_KINDS,
    SPACE_KINDS,
    USER_PARTICIPATION_ROLES,
)
from .errors import BlackboardConfigError


class MessageKindSpec:
    """单条消息类型声明。"""

    __slots__ = ("kind", "required_fields", "chat_visible", "description")

    def __init__(self, kind, required_fields, chat_visible, description):
        self.kind = kind
        self.required_fields = tuple(required_fields)
        self.chat_visible = bool(chat_visible)
        self.description = description

    def as_dict(self):
        return {
            "kind": self.kind,
            "required_fields": list(self.required_fields),
            "chat_visible": self.chat_visible,
            "description": self.description,
        }

    def __repr__(self):
        return "MessageKindSpec(%r)" % (self.kind,)


class SpaceKindSpec:
    """一种空间类型（department / group / cross_department）。"""

    __slots__ = ("kind", "id_prefix", "auto_from_organization", "description")

    def __init__(self, kind, id_prefix, auto_from_organization, description):
        self.kind = kind
        self.id_prefix = id_prefix
        self.auto_from_organization = bool(auto_from_organization)
        self.description = description

    def as_dict(self):
        return {
            "kind": self.kind,
            "id_prefix": self.id_prefix,
            "auto_from_organization": self.auto_from_organization,
            "description": self.description,
        }

    def __repr__(self):
        return "SpaceKindSpec(%r)" % (self.kind,)


class BlackboardCatalog:
    """已校验的黑板模型配置。"""

    def __init__(
        self,
        message_kinds,
        space_kinds,
        throughput_target=DEFAULT_THROUGHPUT_TARGET,
        presentation_latency_p95_ms=DEFAULT_PRESENTATION_LATENCY_P95_MS,
        latency_sample_window=DEFAULT_LATENCY_SAMPLE_WINDOW,
        decision_required_refs=DECISION_REF_FIELDS,
        decision_request_fields=DECISION_REQUEST_FIELDS,
        user_participation_roles=USER_PARTICIPATION_ROLES,
        source="",
        description="",
        schema_version=1,
    ):
        self.message_kinds = dict(message_kinds)
        self.space_kinds = dict(space_kinds)
        self.throughput_target = int(throughput_target)
        self.presentation_latency_p95_ms = int(presentation_latency_p95_ms)
        self.latency_sample_window = int(latency_sample_window)
        self.decision_required_refs = tuple(decision_required_refs)
        self.decision_request_fields = tuple(decision_request_fields)
        self.user_participation_roles = tuple(user_participation_roles)
        self.source = source
        self.description = description
        self.schema_version = schema_version

    @classmethod
    def load(cls, path=None):
        path = path or DEFAULT_CONFIG_PATH
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise BlackboardConfigError("黑板模型配置不可读：%s" % exc, source=path)
        return cls.from_dict(data, source=path)

    @classmethod
    def from_dict(cls, data, source=""):
        if not isinstance(data, dict):
            raise BlackboardConfigError("黑板模型配置顶层必须是对象", source=source)

        schema_version = data.get("schema_version")
        if not isinstance(schema_version, int) or isinstance(schema_version, bool):
            raise BlackboardConfigError("schema_version 必须为整数", source=source)

        message_data = data.get("message_kinds")
        if not isinstance(message_data, dict) or not message_data:
            raise BlackboardConfigError("message_kinds 必须为非空对象", source=source)
        message_kinds = {}
        for kind, entry in message_data.items():
            if not isinstance(kind, str) or not kind.strip():
                raise BlackboardConfigError("消息类型名非法：%r" % (kind,), source=source)
            if not isinstance(entry, dict):
                raise BlackboardConfigError(
                    "消息类型 %s 声明不是对象" % kind, source=source
                )
            required = entry.get("required_fields")
            if not isinstance(required, list) or not required:
                raise BlackboardConfigError(
                    "消息类型 %s 缺少 required_fields" % kind, source=source
                )
            for field in required:
                if not isinstance(field, str) or not field.strip():
                    raise BlackboardConfigError(
                        "消息类型 %s 的 required_fields 含非法字段" % kind, source=source
                    )
            chat_visible = entry.get("chat_visible")
            if not isinstance(chat_visible, bool):
                raise BlackboardConfigError(
                    "消息类型 %s 的 chat_visible 必须为布尔值" % kind, source=source
                )
            description = entry.get("description")
            if not isinstance(description, str) or not description.strip():
                raise BlackboardConfigError(
                    "消息类型 %s 缺少 description" % kind, source=source
                )
            message_kinds[kind] = MessageKindSpec(
                kind, required, chat_visible, description
            )

        missing = [kind for kind in MESSAGE_KINDS if kind not in message_kinds]
        if missing:
            raise BlackboardConfigError(
                "十类消息声明缺失：%s" % ", ".join(missing), source=source
            )

        space_data = data.get("space_kinds")
        if not isinstance(space_data, dict) or not space_data:
            raise BlackboardConfigError("space_kinds 必须为非空对象", source=source)
        space_kinds = {}
        for kind, entry in space_data.items():
            if not isinstance(entry, dict):
                raise BlackboardConfigError(
                    "空间类型 %s 声明不是对象" % kind, source=source
                )
            prefix = entry.get("id_prefix")
            if not isinstance(prefix, str) or not prefix.startswith("space_"):
                raise BlackboardConfigError(
                    "空间类型 %s 缺少合法 id_prefix（须以 space_ 开头）" % kind,
                    source=source,
                )
            auto = entry.get("auto_from_organization")
            if not isinstance(auto, bool):
                raise BlackboardConfigError(
                    "空间类型 %s 的 auto_from_organization 必须为布尔值" % kind,
                    source=source,
                )
            space_kinds[kind] = SpaceKindSpec(
                kind, prefix, auto, entry.get("description", "")
            )
        missing_spaces = [kind for kind in SPACE_KINDS if kind not in space_kinds]
        if missing_spaces:
            raise BlackboardConfigError(
                "空间类型声明缺失：%s" % ", ".join(missing_spaces), source=source
            )

        performance = data.get("performance", {})
        if not isinstance(performance, dict):
            raise BlackboardConfigError("performance 必须为对象", source=source)
        numeric = {}
        for key, default in (
            ("throughput_target_msg_per_s", DEFAULT_THROUGHPUT_TARGET),
            ("presentation_latency_p95_ms", DEFAULT_PRESENTATION_LATENCY_P95_MS),
            ("latency_sample_window", DEFAULT_LATENCY_SAMPLE_WINDOW),
        ):
            value = performance.get(key, default)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise BlackboardConfigError(
                    "performance.%s 必须为正整数" % key, source=source
                )
            numeric[key] = value

        decision = data.get("decision", {})
        if not isinstance(decision, dict):
            raise BlackboardConfigError("decision 必须为对象", source=source)
        decision_refs = decision.get("required_refs", DECISION_REF_FIELDS)
        if not isinstance(decision_refs, list) or not decision_refs:
            raise BlackboardConfigError("decision.required_refs 必须为非空列表", source=source)
        unknown_refs = [f for f in decision_refs if f not in DECISION_REF_FIELDS]
        if unknown_refs:
            raise BlackboardConfigError(
                "decision.required_refs 含未支持字段：%s" % ", ".join(unknown_refs),
                source=source,
            )

        user = data.get("user_participation", {})
        if not isinstance(user, dict):
            raise BlackboardConfigError("user_participation 必须为对象", source=source)
        roles = user.get("roles", USER_PARTICIPATION_ROLES)
        if not isinstance(roles, list) or not roles:
            raise BlackboardConfigError("user_participation.roles 必须为非空列表", source=source)
        unknown_roles = [r for r in roles if r not in USER_PARTICIPATION_ROLES]
        if unknown_roles:
            raise BlackboardConfigError(
                "user_participation.roles 含未支持角色：%s" % ", ".join(unknown_roles),
                source=source,
            )
        request_fields = user.get("decision_request_fields", DECISION_REQUEST_FIELDS)
        if not isinstance(request_fields, list) or not request_fields:
            raise BlackboardConfigError(
                "user_participation.decision_request_fields 必须为非空列表",
                source=source,
            )
        unknown_fields = [f for f in request_fields if f not in DECISION_REQUEST_FIELDS]
        if unknown_fields:
            raise BlackboardConfigError(
                "decision_request_fields 含未支持字段：%s" % ", ".join(unknown_fields),
                source=source,
            )

        return cls(
            message_kinds=message_kinds,
            space_kinds=space_kinds,
            throughput_target=numeric["throughput_target_msg_per_s"],
            presentation_latency_p95_ms=numeric["presentation_latency_p95_ms"],
            latency_sample_window=numeric["latency_sample_window"],
            decision_required_refs=decision_refs,
            decision_request_fields=request_fields,
            user_participation_roles=roles,
            source=source,
            description=data.get("description", ""),
            schema_version=schema_version,
        )

    # ---- 查询 ----

    def get_message_kind(self, kind):
        return self.message_kinds.get(kind)

    def get_space_kind(self, kind):
        return self.space_kinds.get(kind)

    def message_kind_names(self):
        return sorted(self.message_kinds)

    def space_kind_names(self):
        return sorted(self.space_kinds)

    def chat_visible_kinds(self):
        return sorted(
            kind for kind, spec in self.message_kinds.items() if spec.chat_visible
        )

    def as_dict(self):
        return {
            "schema_version": self.schema_version,
            "description": self.description,
            "message_kinds": {
                kind: spec.as_dict() for kind, spec in sorted(self.message_kinds.items())
            },
            "space_kinds": {
                kind: spec.as_dict() for kind, spec in sorted(self.space_kinds.items())
            },
            "performance": {
                "throughput_target_msg_per_s": self.throughput_target,
                "presentation_latency_p95_ms": self.presentation_latency_p95_ms,
                "latency_sample_window": self.latency_sample_window,
            },
            "decision": {"required_refs": list(self.decision_required_refs)},
            "user_participation": {
                "roles": list(self.user_participation_roles),
                "decision_request_fields": list(self.decision_request_fields),
            },
        }

    def copy(self):
        return copy.deepcopy(self)