"""上下文模型目录：区块来源、预算配比、优先级、裁剪、过期判据与隔离的加载与校验。

单一真值：区块优先级、裁剪顺序、预算、过期与边界开关、摘要段落与文档类闭集
一律来自 `config/context-model.json`（NFR-004 扩展点）；本模块只校验结构完整性
与闭集一致性，不在代码内硬编码第二份清单。决策硬保留是验收要求：配置关闭
`pruning.keep_decisions` 直接判配置错误（fail-closed），不存在「允许丢决策」的合法配置。
"""

import json
from typing import NoReturn

from .constants import (
    BLOCKS,
    BLOCK_DECISIONS,
    DEFAULT_BUDGET_TOTAL_ENTRIES,
    DEFAULT_CONFIG_PATH,
    DEFAULT_DOCUMENT_KINDS,
    DEFAULT_PRUNING_ORDER,
    DEFAULT_TOP_K,
    SUMMARY_SECTIONS,
)
from .errors import ContextConfigError, REASON_CONFIG_ERROR


def _fail(message, **details) -> NoReturn:
    raise ContextConfigError(REASON_CONFIG_ERROR, message, **details)


def _require_bool(value, label):
    if not isinstance(value, bool):
        _fail("%s 必须是布尔值：%r" % (label, value), **{label: value})
    return value


def _require_positive_int(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        _fail("%s 必须是正整数：%r" % (label, value), **{label: value})
    return value


class ContextCatalog:
    """已校验的上下文模型配置。"""

    def __init__(
        self,
        blocks,
        keep_decisions=True,
        pruning_order=DEFAULT_PRUNING_ORDER,
        budget_total_entries=DEFAULT_BUDGET_TOTAL_ENTRIES,
        exclude_invalid_memory=True,
        exclude_stale_document=True,
        project_isolation=True,
        summary_sections=SUMMARY_SECTIONS,
        document_kinds=DEFAULT_DOCUMENT_KINDS,
        top_k=DEFAULT_TOP_K,
        source="",
        description="",
        schema_version=1,
    ):
        self.blocks = dict(blocks)
        self.keep_decisions = keep_decisions
        self.pruning_order = tuple(pruning_order)
        self.budget_total_entries = budget_total_entries
        self.exclude_invalid_memory = exclude_invalid_memory
        self.exclude_stale_document = exclude_stale_document
        self.project_isolation = project_isolation
        self.summary_sections = tuple(summary_sections)
        self.document_kinds = tuple(document_kinds)
        self.top_k = top_k
        self.source = source
        self.description = description
        self.schema_version = schema_version

    # ---- 查询 ----

    def priority_for(self, block):
        return self.blocks.get(block)

    def as_dict(self):
        return {
            "schema_version": self.schema_version,
            "source": self.source,
            "recall": {"top_k": self.top_k},
            "blocks": {name: dict(spec) for name, spec in self.blocks.items()},
            "pruning": {
                "keep_decisions": self.keep_decisions,
                "order": list(self.pruning_order),
            },
            "budget": {"total_entries": self.budget_total_entries},
            "obsolete": {
                "exclude_invalid_memory": self.exclude_invalid_memory,
                "exclude_stale_document": self.exclude_stale_document,
            },
            "boundary": {"project_isolation": self.project_isolation},
            "summary": {"sections": list(self.summary_sections)},
            "document_block": {"document_kinds": list(self.document_kinds)},
        }

    # ---- 加载 ----

    @classmethod
    def load(cls, path=None):
        path = path or DEFAULT_CONFIG_PATH
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise ContextConfigError(
                REASON_CONFIG_ERROR,
                "上下文模型配置不可读：%s" % exc,
                path=path,
            )
        catalog = cls.from_dict(data)
        catalog.source = path
        return catalog

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            _fail("上下文模型配置必须是对象")

        schema_version = data.get("schema_version", 1)
        if schema_version != 1:
            _fail("不支持的配置 schema_version：%r" % (schema_version,))

        raw_blocks = data.get("blocks")
        if not isinstance(raw_blocks, dict) or set(raw_blocks) != set(BLOCKS):
            _fail(
                "区块声明必须恰为 %s" % "/".join(BLOCKS),
                blocks=sorted(raw_blocks) if isinstance(raw_blocks, dict) else raw_blocks,
            )
        blocks = {}
        for name in BLOCKS:
            spec = raw_blocks[name]
            if not isinstance(spec, dict):
                _fail("区块 %s 的声明必须是对象" % name)
            priority = _require_positive_int(
                spec.get("priority"), "区块 %s 的 priority" % name
            )
            blocks[name] = {
                "priority": priority,
                "description": spec.get("description", ""),
            }
        decision_priority = blocks[BLOCK_DECISIONS]["priority"]
        if any(
            spec["priority"] <= decision_priority for name, spec in blocks.items()
            if name != BLOCK_DECISIONS
        ):
            _fail(
                "decisions 区块必须拥有最高优先级（最小 priority 数值）",
                decisions_priority=decision_priority,
            )

        recall = data.get("recall", {})
        if not isinstance(recall, dict):
            _fail("recall 必须是对象")
        top_k = _require_positive_int(recall.get("top_k", DEFAULT_TOP_K), "recall.top_k")

        pruning = data.get("pruning", {})
        if not isinstance(pruning, dict):
            _fail("pruning 必须是对象")
        keep_decisions = _require_bool(
            pruning.get("keep_decisions", True), "pruning.keep_decisions"
        )
        if not keep_decisions:
            _fail(
                "pruning.keep_decisions 必须为 true：决策硬保留是验收判据"
                "（裁剪压力下决策丢失 0），不存在允许丢决策的合法配置",
            )
        order = pruning.get("order", list(DEFAULT_PRUNING_ORDER))
        expected = tuple(
            name for name in BLOCKS if name != BLOCK_DECISIONS
        )
        if (
            not isinstance(order, list)
            or sorted(order) != sorted(expected)
            or len(set(order)) != len(order)
        ):
            _fail(
                "pruning.order 必须是其余三区块（%s）的无重复排列" % "/".join(expected),
                order=order,
            )

        budget = data.get("budget", {})
        if not isinstance(budget, dict):
            _fail("budget 必须是对象")
        budget_total = _require_positive_int(
            budget.get("total_entries", DEFAULT_BUDGET_TOTAL_ENTRIES),
            "budget.total_entries",
        )

        obsolete = data.get("obsolete", {})
        if not isinstance(obsolete, dict):
            _fail("obsolete 必须是对象")
        exclude_invalid = _require_bool(
            obsolete.get("exclude_invalid_memory", True), "obsolete.exclude_invalid_memory"
        )
        exclude_stale = _require_bool(
            obsolete.get("exclude_stale_document", True), "obsolete.exclude_stale_document"
        )

        boundary = data.get("boundary", {})
        if not isinstance(boundary, dict):
            _fail("boundary 必须是对象")
        project_isolation = _require_bool(
            boundary.get("project_isolation", True), "boundary.project_isolation"
        )
        if not project_isolation:
            _fail(
                "boundary.project_isolation 必须为 true：NFR-008 项目边界恒开"
                "（跨项目知识默认拒绝，越权用例 100% 拒绝），不存在允许关闭的合法配置",
            )

        summary = data.get("summary", {})
        if not isinstance(summary, dict):
            _fail("summary 必须是对象")
        sections = summary.get("sections", list(SUMMARY_SECTIONS))
        if (
            not isinstance(sections, list)
            or sorted(sections) != sorted(SUMMARY_SECTIONS)
        ):
            _fail(
                "summary.sections 必须恰含五段：%s" % "/".join(SUMMARY_SECTIONS),
                sections=sections,
            )

        document_block = data.get("document_block", {})
        if not isinstance(document_block, dict):
            _fail("document_block 必须是对象")
        kinds = document_block.get("document_kinds", list(DEFAULT_DOCUMENT_KINDS))
        if (
            not isinstance(kinds, list)
            or not kinds
            or any(not isinstance(kind, str) or not kind.strip() for kind in kinds)
        ):
            _fail("document_block.document_kinds 必须为非空字符串列表", kinds=kinds)

        return cls(
            blocks=blocks,
            keep_decisions=keep_decisions,
            pruning_order=tuple(order),
            budget_total_entries=budget_total,
            exclude_invalid_memory=exclude_invalid,
            exclude_stale_document=exclude_stale,
            project_isolation=project_isolation,
            summary_sections=tuple(sections),
            document_kinds=tuple(kind.strip() for kind in kinds),
            top_k=top_k,
            description=data.get("description", ""),
            schema_version=schema_version,
        )


__all__ = ["ContextCatalog"]
