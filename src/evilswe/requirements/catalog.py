"""规则目录加载与结构校验（`config/requirements-analysis.json`，单一真值，失败关闭）。

规则目录承载需求分析的**全部可调策略**：显式需求线索词、潜在需求推测规则、歧义标记、
冲突模态对与主题、缺失维度、非功能类目、量化阈值模式、验收条件与示例模板。任何必需段
缺失、类型不符、规则为空或模板不可格式化，一律 `requirements_config_error` 拒绝加载
——不在代码里留第二份默认规则（NFR-004 扩展点），也不允许把 NFR 阈值写进配置。
"""

import json
import re

from .constants import DEFAULT_CONFIG_PATH
from .errors import REASON_CONFIG_ERROR, RequirementsConfigError

ACCEPTANCE_SECTIONS = (
    "functional",
    "non_functional_quantified",
    "non_functional_unquantified",
)
ACCEPTANCE_FIELDS = ("given", "when", "then")
EXAMPLE_FIELDS = ("kind", "input", "expected_output")
TEMPLATE_PROBE = {
    "summary": "探针需求",
    "clause": "探针原文",
    "quantified": "1 秒",
    "name": "探针类目",
}


def _fail(message, **details):
    return RequirementsConfigError(REASON_CONFIG_ERROR, message, **details)


def _require_mapping(data, field):
    value = data.get(field)
    if not isinstance(value, dict):
        raise _fail("配置段 %r 缺失或不是对象" % field, field=field)
    return value


def _require_str_list(data, field, allow_whitespace=False):
    """校验字符串列表：默认要求非空白；`allow_whitespace=True` 允许纯空白字符
    （如换行分隔符），但空字符串一律拒绝——空串作为分隔符会变成空正则分支。
    """
    value = data.get(field)
    if not isinstance(value, list) or not value:
        raise _fail(
            "配置段 %r 缺失、非列表或为空" % field,
            field=field,
            actual=type(value).__name__,
        )
    for index, entry in enumerate(value):
        if not isinstance(entry, str) or entry == "":
            raise _fail(
                "配置段 %r 第 %d 项不是非空字符串" % (field, index),
                field=field,
                index=index,
            )
        if not entry.strip() and not allow_whitespace:
            raise _fail(
                "配置段 %r 第 %d 项不是非空白字符串" % (field, index),
                field=field,
                index=index,
            )
    return tuple(value)


def _require_rule_list(data, field, required_fields):
    value = data.get(field)
    if not isinstance(value, list) or not value:
        raise _fail("配置段 %r 缺失、非列表或为空" % field, field=field)
    rules = []
    for index, rule in enumerate(value):
        if not isinstance(rule, dict):
            raise _fail(
                "配置段 %r 第 %d 项不是对象" % (field, index), field=field, index=index
            )
        for name in required_fields:
            if name not in rule:
                raise _fail(
                    "配置段 %r 第 %d 项缺字段 %r" % (field, index, name),
                    field=field,
                    index=index,
                    missing=name,
                )
        for name in required_fields:
            value_at = rule[name]
            if name == "cues" or name == "triggers":
                if (
                    not isinstance(value_at, list)
                    or not value_at
                    or not all(isinstance(item, str) and item.strip() for item in value_at)
                ):
                    raise _fail(
                        "配置段 %r 第 %d 项字段 %r 必须为非空字符串列表"
                        % (field, index, name),
                        field=field,
                        index=index,
                        missing=name,
                    )
            elif not isinstance(value_at, str) or not value_at.strip():
                raise _fail(
                    "配置段 %r 第 %d 项字段 %r 必须为非空字符串"
                    % (field, index, name),
                    field=field,
                    index=index,
                    missing=name,
                )
        rules.append(rule)
    return tuple(rules)


def _require_templates(data, field, fields):
    section = _require_mapping(data, field)
    for name in ACCEPTANCE_SECTIONS:
        template = section.get(name)
        if not isinstance(template, dict):
            raise _fail(
                "配置段 %r.%r 缺失或不是对象" % (field, name), field=field, section=name
            )
        for key in fields:
            value = template.get(key)
            if not isinstance(value, str) or not value.strip():
                raise _fail(
                    "配置段 %r.%r 缺字段 %r" % (field, name, key),
                    field=field,
                    section=name,
                    missing=key,
                )
        try:
            for key in fields:
                template[key].format(**TEMPLATE_PROBE)
        except (KeyError, IndexError, ValueError) as exc:
            raise _fail(
                "配置段 %r.%r 模板不可格式化：%s" % (field, name, exc),
                field=field,
                section=name,
            )
    return section


class RequirementsCatalog:
    """需求分析规则目录：加载即校验，失败关闭（无部分加载）。"""

    def __init__(self, data, source="<inline>"):
        if not isinstance(data, dict):
            raise _fail("规则目录根必须为对象", source=source)
        self.source = source
        self.schema_version = data.get("schema_version")
        if self.schema_version != 1:
            raise _fail(
                "schema_version 必须为 1（实际 %r）" % (self.schema_version,),
                source=source,
            )
        self.explicit_cues = _require_str_list(data, "explicit_cues")
        self.clause_separators = _require_str_list(
            data, "clause_separators", allow_whitespace=True
        )
        self.latent_rules = _require_rule_list(
            data,
            "latent_rules",
            ("code", "name", "triggers", "requirement", "basis", "verify_by", "question"),
        )
        self.ambiguity_markers = _require_str_list(data, "ambiguity_markers")
        modals = _require_mapping(data, "conflict_modals")
        self.conflict_modals = {
            "positive": _require_str_list(modals, "positive"),
            "negative": _require_str_list(modals, "negative"),
        }
        self.conflict_topics = _require_str_list(data, "conflict_topics")
        self.expected_aspects = _require_rule_list(
            data, "expected_aspects", ("code", "name", "cues", "question")
        )
        self.nfr_rules = _require_rule_list(data, "nfr_rules", ("code", "name", "cues"))
        pattern = data.get("quantifier_pattern")
        if not isinstance(pattern, str) or not pattern.strip():
            raise _fail("配置段 'quantifier_pattern' 缺失或非字符串", source=source)
        try:
            self.quantifier_pattern = re.compile(pattern)
        except re.error as exc:
            raise _fail(
                "quantifier_pattern 不可编译：%s" % exc, source=source, pattern=pattern
            )
        self.acceptance_templates = _require_templates(
            data, "acceptance_templates", ACCEPTANCE_FIELDS
        )
        self.example_templates = _require_templates(data, "example_templates", EXAMPLE_FIELDS)

    @classmethod
    def load(cls, path=None):
        path = path or DEFAULT_CONFIG_PATH
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except OSError as exc:
            raise _fail("规则目录不可读：%s" % exc, path=path)
        except ValueError as exc:
            raise _fail("规则目录不是合法 JSON：%s" % exc, path=path)
        return cls(data, source=path)

    # ---- 便捷查询 ----

    def latent_rule(self, code):
        for rule in self.latent_rules:
            if rule["code"] == code:
                return rule
        return None

    def aspect(self, code):
        for rule in self.expected_aspects:
            if rule["code"] == code:
                return rule
        return None

    def nfr_rule(self, code):
        for rule in self.nfr_rules:
            if rule["code"] == code:
                return rule
        return None

    def match_nfr(self, clause):
        """返回首个命中的非功能类目规则（None = 不是非功能子句）。"""
        for rule in self.nfr_rules:
            if any(cue in clause for cue in rule["cues"]):
                return rule
        return None

    def match_explicit_cue(self, clause):
        for cue in self.explicit_cues:
            if cue in clause:
                return cue
        return None

    def ambiguity_markers_in(self, clause):
        return [marker for marker in self.ambiguity_markers if marker in clause]

    def quantifier_in(self, clause):
        match = self.quantifier_pattern.search(clause)
        return match.group(1).strip() if match else None