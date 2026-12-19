"""记忆模型目录：层级/命名空间/来源/状态与召回口径的加载与校验（NFR-004 扩展点）。

单一真值：层集合、层↔命名空间映射、召回权重、黑板消息沉淀映射、top-20 与
P95 预算一律来自 `config/memory-model.json`；本模块只校验结构完整性与闭集一致性，
不在代码内硬编码第二份清单。
"""

import json
from typing import NoReturn

from .constants import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_LAYER_WEIGHTS,
    DEFAULT_RECALL_P95_MS,
    DEFAULT_TOP_K,
    LAYERS,
    MEMORY_NAMESPACES,
    NAMESPACE_PREFIX,
    SCOPE_KINDS,
    SOURCE_KINDS,
    STATUSES,
)
from .errors import MemoryConfigError, REASON_CONFIG_ERROR


def _fail(message, **details) -> NoReturn:
    raise MemoryConfigError(REASON_CONFIG_ERROR, message, **details)


class LayerSpec:
    """单层记忆的声明：命名空间、召回权重、适用范围类型。"""

    __slots__ = ("layer", "namespace", "weight", "scope_kind", "description")

    def __init__(self, layer, namespace, weight, scope_kind, description):
        self.layer = layer
        self.namespace = namespace
        self.weight = weight
        self.scope_kind = scope_kind
        self.description = description

    def as_dict(self):
        return {
            "layer": self.layer,
            "namespace": self.namespace,
            "weight": self.weight,
            "scope_kind": self.scope_kind,
            "description": self.description,
        }

    def __repr__(self):
        return "LayerSpec(%r)" % (self.layer,)


class MemoryCatalog:
    """已校验的记忆模型配置。"""

    def __init__(
        self,
        layers,
        statuses,
        source_kinds,
        required_fields,
        blackboard_message_layers,
        space_kind_layer,
        top_k=DEFAULT_TOP_K,
        p95_budget_ms: float = DEFAULT_RECALL_P95_MS,
        dedupe="content",
        include_organization_unverified=False,
        conflict_primary_fields=("doc_version", "git_sha"),
        conflict_topic_field="topics",
        source="",
        description="",
        schema_version=1,
    ):
        self.layers = dict(layers)
        self.statuses = tuple(statuses)
        self.source_kinds = tuple(source_kinds)
        self.required_fields = tuple(required_fields)
        self.blackboard_message_layers = {
            kind: tuple(names) for kind, names in blackboard_message_layers.items()
        }
        self.space_kind_layer = dict(space_kind_layer)
        self.top_k = top_k
        self.p95_budget_ms = p95_budget_ms
        self.dedupe = dedupe
        self.include_organization_unverified = include_organization_unverified
        self.conflict_primary_fields = tuple(conflict_primary_fields)
        self.conflict_topic_field = conflict_topic_field
        self.source = source
        self.description = description
        self.schema_version = schema_version

    # ---- 查询 ----

    def layer(self, name):
        return self.layers.get(name)

    def namespace_for(self, layer):
        spec = self.layers.get(layer)
        return spec.namespace if spec else None

    def layer_for_namespace(self, namespace):
        for spec in self.layers.values():
            if spec.namespace == namespace:
                return spec.layer
        return None

    def weight_for(self, layer):
        spec = self.layers.get(layer)
        return spec.weight if spec else 0

    def scope_kind_for(self, layer):
        spec = self.layers.get(layer)
        return spec.scope_kind if spec else None

    def as_dict(self):
        return {
            "schema_version": self.schema_version,
            "source": self.source,
            "layers": {name: spec.as_dict() for name, spec in self.layers.items()},
            "statuses": list(self.statuses),
            "source_kinds": list(self.source_kinds),
            "required_fields": list(self.required_fields),
            "blackboard_message_layers": {
                kind: list(names) for kind, names in self.blackboard_message_layers.items()
            },
            "space_kind_layer": dict(self.space_kind_layer),
            "recall": {
                "top_k": self.top_k,
                "p95_budget_ms": self.p95_budget_ms,
                "dedupe": self.dedupe,
                "include_organization_unverified": self.include_organization_unverified,
            },
            "conflict": {
                "primary_fields": list(self.conflict_primary_fields),
                "topic_field": self.conflict_topic_field,
            },
        }

    # ---- 加载 ----

    @classmethod
    def load(cls, path=None):
        path = path or DEFAULT_CONFIG_PATH
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise MemoryConfigError(
                REASON_CONFIG_ERROR,
                "记忆模型配置不可读：%s" % exc,
                path=path,
            )
        catalog = cls.from_dict(data)
        catalog.source = path
        return catalog

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            _fail("记忆模型配置必须是对象")

        schema_version = data.get("schema_version", 1)
        if schema_version != 1:
            _fail("不支持的配置 schema_version：%r" % (schema_version,))

        raw_layers = data.get("layers")
        if not isinstance(raw_layers, dict):
            _fail("配置缺少 layers 对象")
        if set(raw_layers) != set(LAYERS):
            _fail(
                "五层记忆声明必须恰为 %s" % "/".join(LAYERS),
                layers=sorted(raw_layers),
            )

        layers = {}
        namespaces = set()
        for name in LAYERS:
            spec = raw_layers[name]
            if not isinstance(spec, dict):
                _fail("层 %s 的声明必须是对象" % name)
            namespace = spec.get("namespace")
            if not isinstance(namespace, str) or not namespace.startswith(NAMESPACE_PREFIX):
                _fail(
                    "层 %s 的命名空间必须以 %s 开头：%r" % (name, NAMESPACE_PREFIX, namespace),
                    layer=name,
                )
            if namespace not in MEMORY_NAMESPACES:
                _fail("层 %s 的命名空间未在闭集中声明：%r" % (name, namespace), layer=name)
            if namespace in namespaces:
                _fail("命名空间重复声明：%s" % namespace, namespace=namespace)
            namespaces.add(namespace)

            weight = spec.get("weight", DEFAULT_LAYER_WEIGHTS.get(name, 1))
            if isinstance(weight, bool) or not isinstance(weight, int) or weight <= 0:
                _fail("层 %s 的召回权重必须是正整数：%r" % (name, weight), layer=name)

            scope_kind = spec.get("scope_kind")
            if scope_kind not in SCOPE_KINDS:
                _fail(
                    "层 %s 的适用范围类型未在闭集中声明：%r" % (name, scope_kind),
                    layer=name,
                )

            description = spec.get("description", "")
            if not isinstance(description, str):
                _fail("层 %s 的 description 必须是字符串" % name, layer=name)

            layers[name] = LayerSpec(name, namespace, weight, scope_kind, description)

        if namespaces != set(MEMORY_NAMESPACES):
            _fail(
                "五层命名空间必须与闭集一一对应：缺 %s"
                % sorted(set(MEMORY_NAMESPACES) - namespaces)
            )

        statuses = data.get("statuses")
        if not isinstance(statuses, list) or set(statuses) != set(STATUSES):
            _fail(
                "有效状态必须恰为 %s" % "/".join(STATUSES),
                statuses=statuses,
            )

        source_kinds = data.get("source_kinds")
        if not isinstance(source_kinds, list) or set(source_kinds) != set(SOURCE_KINDS):
            _fail(
                "来源类型必须恰为 %s" % "/".join(SOURCE_KINDS),
                source_kinds=source_kinds,
            )

        required_fields = data.get("required_fields")
        if not isinstance(required_fields, list) or not required_fields:
            _fail("配置必须声明 required_fields 列表")
        for field in ("entry_id", "layer", "content", "source", "scope", "status", "binding"):
            if field not in required_fields:
                _fail("required_fields 必须包含 %s" % field, field=field)

        raw_map = data.get("blackboard_message_layers")
        if not isinstance(raw_map, dict) or not raw_map:
            _fail("配置必须声明 blackboard_message_layers（黑板消息沉淀映射）")
        blackboard_message_layers = {}
        for kind, targets in raw_map.items():
            if not isinstance(kind, str) or not kind.strip():
                _fail("黑板消息类型必须为非空字符串：%r" % (kind,))
            if not isinstance(targets, list) or not targets:
                _fail("黑板消息 %s 的目标层必须为非空列表" % kind, kind=kind)
            for target in targets:
                if target not in layers:
                    _fail(
                        "黑板消息 %s 映射到未声明的层：%r" % (kind, target), kind=kind
                    )
            blackboard_message_layers[kind] = [str(item) for item in targets]

        space_kind_layer = data.get("space_kind_layer")
        if not isinstance(space_kind_layer, dict) or not space_kind_layer:
            _fail("配置必须声明 space_kind_layer（空间类型→挂接层）")
        for space_kind, layer in space_kind_layer.items():
            if layer not in layers:
                _fail(
                    "空间类型 %s 映射到未声明的层：%r" % (space_kind, layer),
                    space_kind=space_kind,
                )

        recall = data.get("recall", {})
        if not isinstance(recall, dict):
            _fail("recall 必须是对象")
        top_k = recall.get("top_k", DEFAULT_TOP_K)
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k <= 0:
            _fail("recall.top_k 必须是正整数：%r" % (top_k,))
        p95_budget_ms = recall.get("p95_budget_ms", DEFAULT_RECALL_P95_MS)
        if (
            isinstance(p95_budget_ms, bool)
            or not isinstance(p95_budget_ms, (int, float))
            or p95_budget_ms <= 0
        ):
            _fail("recall.p95_budget_ms 必须是正数：%r" % (p95_budget_ms,))
        dedupe = recall.get("dedupe", "content")
        if dedupe not in ("content", "content_and_layer"):
            _fail("recall.dedupe 必须是 content / content_and_layer：%r" % (dedupe,))

        conflict = data.get("conflict", {})
        if not isinstance(conflict, dict):
            _fail("conflict 必须是对象")
        primary_fields = conflict.get("primary_fields", ["doc_version", "git_sha"])
        if not isinstance(primary_fields, list) or not primary_fields:
            _fail("conflict.primary_fields 必须是非空列表")
        for field in primary_fields:
            if field not in ("doc_version", "git_sha"):
                _fail("conflict.primary_fields 含不支持的绑定字段：%r" % (field,))
        topic_field = conflict.get("topic_field", "topics")
        if not isinstance(topic_field, str) or not topic_field.strip():
            _fail("conflict.topic_field 必须为非空字符串")

        return cls(
            layers=layers,
            statuses=statuses,
            source_kinds=source_kinds,
            required_fields=required_fields,
            blackboard_message_layers=blackboard_message_layers,
            space_kind_layer=space_kind_layer,
            top_k=top_k,
            p95_budget_ms=p95_budget_ms,
            dedupe=dedupe,
            include_organization_unverified=bool(
                recall.get("include_organization_unverified", False)
            ),
            conflict_primary_fields=primary_fields,
            conflict_topic_field=topic_field,
            description=data.get("description", ""),
            schema_version=schema_version,
        )

__all__ = ["LayerSpec", "MemoryCatalog"]