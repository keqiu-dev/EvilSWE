"""验收条件与验收示例生成（RE-008）。

每条需求恰好生成一条验收条件与一条验收示例（一对一，语义与 `validate_document`
的成对校验一致）：功能需求用可观测结果的 Given/When/Then + 样例输入输出；非功能需求
已量化时以用户给出的阈值作为判据，未量化时明确标注「阈值待澄清」并 `measurable=False`
——不填入任何预设基线数值。
"""

from .constants import (
    CATEGORY_NON_FUNCTIONAL,
    CRITERION_TRACE_PREFIX,
    EXAMPLE_TRACE_PREFIX,
)
from .model import (
    format_trace,
    validate_criterion,
    validate_example,
)

SECTION_FUNCTIONAL = "functional"
SECTION_QUANTIFIED = "non_functional_quantified"
SECTION_UNQUANTIFIED = "non_functional_unquantified"


def section_for(item):
    """选择模板段：功能 / 非功能已量化 / 非功能未量化。"""
    if item["category"] != CATEGORY_NON_FUNCTIONAL:
        return SECTION_FUNCTIONAL
    if item.get("quantified"):
        return SECTION_QUANTIFIED
    return SECTION_UNQUANTIFIED


def _format(template, item):
    mapping = {
        "summary": item["text"],
        "clause": item["source_clause"],
        "quantified": item.get("quantified") or "",
        "name": item.get("nfr_name") or "",
    }
    return {key: template[key].format(**mapping) for key in template}


def build_acceptance(items, catalog):
    """为每条需求生成成对的验收条件与验收示例（RE-008）。"""
    criteria = []
    examples = []
    for item in items:
        section = section_for(item)
        criterion_template = catalog.acceptance_templates[section]
        example_template = catalog.example_templates[section]
        criterion_fields = _format(criterion_template, item)
        example_fields = _format(example_template, item)
        criterion = {
            "trace_id": format_trace(CRITERION_TRACE_PREFIX, len(criteria) + 1),
            "requirement_ref": item["trace_id"],
            "given": criterion_fields["given"],
            "when": criterion_fields["when"],
            "then": criterion_fields["then"],
            "measurable": section != SECTION_UNQUANTIFIED,
        }
        validate_criterion(criterion)
        example = {
            "trace_id": format_trace(EXAMPLE_TRACE_PREFIX, len(examples) + 1),
            "criterion_id": criterion["trace_id"],
            "requirement_ref": item["trace_id"],
            "kind": example_fields["kind"],
            "input": example_fields["input"],
            "expected_output": example_fields["expected_output"],
        }
        validate_example(example)
        criteria.append(criterion)
        examples.append(example)
    return {
        "criteria": criteria,
        "examples": examples,
        "pair_count": len(criteria),
    }