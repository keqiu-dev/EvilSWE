"""交接模型目录：触发类型/包段落/流程状态/时限口径的加载与校验（NFR-004 扩展点）。

单一真值：交接包七类内容项及其必需性、离岗触发类型、流程状态机迁移、进行中
任务状态口径、接口契约产物类型与 NFR-010 接手时限一律来自
`config/handover-model.json`；本模块只校验结构完整性与闭集一致性，不在代码内
硬编码第二份清单。配置非法即 fail-closed，绝不回落到「缺省全通过」。
"""

import json
from typing import NoReturn

from ..task.constants import STATUSES as TASK_STATUSES
from .constants import (
    DEFAULT_ACCEPT_LIMIT_MINUTES,
    DEFAULT_CONFIG_PATH,
    FLOW_TRANSITIONS,
    INTERFACE_CONTRACT_KINDS,
    SECTION_NAMES,
    STATUSES,
    TRIGGER_TYPES,
)
from .errors import HandoverConfigError, REASON_CONFIG_ERROR


def _fail(message, **details) -> NoReturn:
    raise HandoverConfigError(REASON_CONFIG_ERROR, message, **details)


class SectionSpec:
    """单个交接包内容项的声明：名称、必需性、采集来源与说明。"""

    __slots__ = ("name", "required", "source", "description")

    def __init__(self, name, required, source, description):
        self.name = name
        self.required = required
        self.source = source
        self.description = description

    def as_dict(self):
        return {
            "name": self.name,
            "required": self.required,
            "source": self.source,
            "description": self.description,
        }

    def __repr__(self):
        return "SectionSpec(%r)" % (self.name,)


class HandoverCatalog:
    """已校验的交接模型配置。"""

    def __init__(
        self,
        sections,
        trigger_types,
        transitions,
        accept_limit_minutes=DEFAULT_ACCEPT_LIMIT_MINUTES,
        in_progress_statuses=None,
        interface_contract_kinds=None,
        description="",
        schema_version=1,
    ):
        self.sections = dict(sections)
        self.trigger_types = tuple(trigger_types)
        self.transitions = {name: tuple(targets) for name, targets in transitions.items()}
        self.accept_limit_minutes = accept_limit_minutes
        self.in_progress_statuses = tuple(in_progress_statuses or ())
        self.interface_contract_kinds = tuple(interface_contract_kinds or ())
        self.description = description
        self.schema_version = schema_version

    # ---- 查询 ----

    def section(self, name):
        return self.sections.get(name)

    def required_sections(self):
        return tuple(
            name for name, spec in self.sections.items() if spec.required
        )

    def is_required(self, name):
        spec = self.sections.get(name)
        return bool(spec and spec.required)

    def can_transition(self, source, target):
        return target in self.transitions.get(source, ())

    def accept_limit_seconds(self):
        return self.accept_limit_minutes * 60

    def as_dict(self):
        return {
            "schema_version": self.schema_version,
            "sections": {
                name: spec.as_dict() for name, spec in self.sections.items()
            },
            "trigger_types": list(self.trigger_types),
            "flow": {
                "statuses": list(STATUSES),
                "transitions": {
                    name: list(targets) for name, targets in self.transitions.items()
                },
            },
            "in_progress_statuses": list(self.in_progress_statuses),
            "interface_contract_kinds": list(self.interface_contract_kinds),
            "accept_limit_minutes": self.accept_limit_minutes,
        }

    # ---- 加载 ----

    @classmethod
    def load(cls, path=None):
        path = path or DEFAULT_CONFIG_PATH
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise HandoverConfigError(
                REASON_CONFIG_ERROR,
                "交接模型配置不可读：%s" % exc,
                path=path,
            )
        catalog = cls.from_dict(data)
        catalog.source = path
        return catalog

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            _fail("交接模型配置必须是对象")

        schema_version = data.get("schema_version", 1)
        if schema_version != 1:
            _fail("不支持的配置 schema_version：%r" % (schema_version,))

        raw_sections = data.get("sections")
        if not isinstance(raw_sections, list) or not raw_sections:
            _fail("配置必须声明非空 sections 列表")
        sections = {}
        for item in raw_sections:
            if not isinstance(item, dict):
                _fail("sections 的每个元素必须是对象")
            name = item.get("name")
            if name not in SECTION_NAMES:
                _fail("未声明的交接包段落：%r" % (name,), name=name)
            if name in sections:
                _fail("交接包段落重复声明：%s" % name, name=name)
            required = item.get("required", True)
            if not isinstance(required, bool):
                _fail("段落 %s 的 required 必须是布尔值" % name, name=name)
            source = item.get("source", "")
            if not isinstance(source, str) or not source.strip():
                _fail("段落 %s 必须声明采集来源 source" % name, name=name)
            description = item.get("description", "")
            if not isinstance(description, str):
                _fail("段落 %s 的 description 必须是字符串" % name, name=name)
            sections[name] = SectionSpec(name, required, source.strip(), description)
        missing = sorted(set(SECTION_NAMES) - set(sections))
        if missing:
            _fail("交接包七类内容项必须全部声明，缺：%s" % "/".join(missing))

        trigger_types = data.get("trigger_types")
        if not isinstance(trigger_types, list) or set(trigger_types) != set(TRIGGER_TYPES):
            _fail(
                "离岗触发类型必须恰为 %s" % "/".join(TRIGGER_TYPES),
                trigger_types=trigger_types,
            )

        flow = data.get("flow")
        if not isinstance(flow, dict):
            _fail("配置必须声明 flow 对象")
        statuses = flow.get("statuses")
        if not isinstance(statuses, list) or set(statuses) != set(STATUSES):
            _fail(
                "流程状态必须恰为 %s" % "/".join(STATUSES),
                statuses=statuses,
            )
        raw_transitions = flow.get("transitions")
        if not isinstance(raw_transitions, dict):
            _fail("flow.transitions 必须是对象")
        transitions = {}
        for name in STATUSES:
            targets = raw_transitions.get(name)
            if not isinstance(targets, list):
                _fail("状态 %s 必须声明迁移目标列表（终态用空列表）" % name, state=name)
            for target in targets:
                if target not in STATUSES:
                    _fail(
                        "状态 %s 的迁移目标未声明：%r" % (name, target),
                        state=name,
                        target=target,
                    )
            if tuple(targets) != FLOW_TRANSITIONS.get(name):
                _fail(
                    "状态 %s 的迁移目标与闭集不一致：%r" % (name, targets),
                    state=name,
                    expected=list(FLOW_TRANSITIONS[name]),
                )
            transitions[name] = [str(item) for item in targets]
        extra = sorted(set(raw_transitions) - set(STATUSES))
        if extra:
            _fail("flow.transitions 含未声明状态：%s" % "/".join(extra))

        in_progress = data.get("in_progress_statuses")
        if not isinstance(in_progress, list) or not in_progress:
            _fail("配置必须声明 in_progress_statuses 列表")
        for status in in_progress:
            if status not in TASK_STATUSES:
                _fail(
                    "进行中任务状态未在任务构件声明：%r" % (status,),
                    status=status,
                )

        contract_kinds = data.get("interface_contract_kinds", list(INTERFACE_CONTRACT_KINDS))
        if not isinstance(contract_kinds, list) or not contract_kinds:
            _fail("interface_contract_kinds 必须是非空列表")
        for kind in contract_kinds:
            if not isinstance(kind, str) or not kind.strip():
                _fail("interface_contract_kinds 的元素必须为非空字符串")

        accept_limit = data.get("accept_limit_minutes", DEFAULT_ACCEPT_LIMIT_MINUTES)
        if (
            isinstance(accept_limit, bool)
            or not isinstance(accept_limit, int)
            or accept_limit <= 0
        ):
            _fail("accept_limit_minutes 必须是正整数：%r" % (accept_limit,))

        return cls(
            sections=sections,
            trigger_types=[str(item) for item in trigger_types],
            transitions=transitions,
            accept_limit_minutes=accept_limit,
            in_progress_statuses=[str(item) for item in in_progress],
            interface_contract_kinds=[str(item).strip() for item in contract_kinds],
            description=data.get("description", ""),
            schema_version=schema_version,
        )


__all__ = ["HandoverCatalog", "SectionSpec"]