"""需求识别与分类（RE-002 明确需求 / RE-003 推测假设 / RE-004 歧义·冲突·遗漏 / RE-006 分类）。

识别全部由规则目录驱动（确定性、不消耗模型配额）：子句切分 → 明确需求抽取 → 潜在需求
推测（必附依据与待验证项）→ 歧义/正反模态冲突/缺失维度判定 → 功能与非功能分类。
非功能项的量化阈值只能取自用户原文；原文没给阈值时 `quantified=None` 并由遗漏/歧义
项补齐，**绝不预置 EvilSWE 自身 NFR 基线数值**。
"""

import re

from .constants import (
    ASSUMPTION_TRACE_PREFIX,
    CATEGORY_FUNCTIONAL,
    CATEGORY_NON_FUNCTIONAL,
    ISSUE_AMBIGUITY,
    ISSUE_CONFLICT,
    ISSUE_GAP,
    ISSUE_PENDING,
    ISSUE_SCOPE_DOCUMENT,
    ISSUE_TRACE_PREFIX,
    QUANTIFIED_FROM_USER_INPUT,
    REQUIREMENT_TRACE_PREFIX,
    STATUS_CONFIRMED,
    STATUS_HYPOTHESIS,
)
from .errors import REASON_EMPTY_INPUT, REASON_NO_EXPLICIT_ITEM, RequirementsError
from .model import (
    format_trace,
    validate_assumption,
    validate_issue,
    validate_requirement,
)

def _separator_regex(catalog):
    separators = sorted(catalog.clause_separators, key=len, reverse=True)
    return re.compile("|".join(re.escape(item) for item in separators))


def split_clauses(statement, catalog):
    """把一句话需求切成非空子句（空输入 / 纯分隔符 → `requirements_empty_input`）。"""
    if not isinstance(statement, str) or not statement.strip():
        raise RequirementsError(
            REASON_EMPTY_INPUT, "需求输入不能为空", statement=statement if statement else ""
        )
    parts = _separator_regex(catalog).split(statement)
    clauses = [part.strip() for part in parts if part and part.strip()]
    if not clauses:
        raise RequirementsError(
            REASON_EMPTY_INPUT, "需求输入不含任何有效子句", statement=statement
        )
    return clauses


def _build_item(clause, index, catalog):
    nfr_rule = catalog.match_nfr(clause)
    if nfr_rule is not None:
        quantified = catalog.quantifier_in(clause)
        return {
            "trace_id": format_trace(REQUIREMENT_TRACE_PREFIX, index),
            "category": CATEGORY_NON_FUNCTIONAL,
            "status": STATUS_CONFIRMED,
            "text": clause,
            "source_clause": clause,
            "nfr_code": nfr_rule["code"],
            "nfr_name": nfr_rule["name"],
            "quantified": quantified,
            "quantified_from": QUANTIFIED_FROM_USER_INPUT if quantified else None,
        }
    cue = catalog.match_explicit_cue(clause)
    if cue is None:
        return None
    return {
        "trace_id": format_trace(REQUIREMENT_TRACE_PREFIX, index),
        "category": CATEGORY_FUNCTIONAL,
        "status": STATUS_CONFIRMED,
        "text": clause,
        "source_clause": clause,
        "cue": cue,
        "nfr_code": None,
        "nfr_name": None,
        "quantified": None,
        "quantified_from": None,
    }


def extract_items(clauses, catalog):
    """抽取明确需求（RE-002）并按类目分类（RE-006）；同子句幂等去重。"""
    items = []
    seen = set()
    for clause in clauses:
        if clause in seen:
            continue
        seen.add(clause)
        item = _build_item(clause, len(items) + 1, catalog)
        if item is None:
            continue
        validate_requirement(item)
        items.append(item)
    if not items:
        raise RequirementsError(
            REASON_NO_EXPLICIT_ITEM,
            "未识别出任何明确需求（子句既无非功能线索也非需求表述）",
            clauses=len(clauses),
        )
    return items


def infer_latent(statement, catalog):
    """推测潜在需求（RE-003）：每条命中规则登记一条待验证假设，附依据与待验证项。"""
    assumptions = []
    for rule in catalog.latent_rules:
        hits = [trigger for trigger in rule["triggers"] if trigger in statement]
        if not hits:
            continue
        record = {
            "trace_id": format_trace(ASSUMPTION_TRACE_PREFIX, len(assumptions) + 1),
            "rule_code": rule["code"],
            "name": rule["name"],
            "requirement": rule["requirement"],
            "basis": "%s（命中线索：%s）" % (rule["basis"], " / ".join(hits)),
            "verify_by": rule["verify_by"],
            "question": rule["question"],
            "triggers": list(hits),
            "status": STATUS_HYPOTHESIS,
            "assumption": True,
        }
        validate_assumption(record)
        assumptions.append(record)
    return assumptions


def _issue(kind, subject, basis, question, requirement_ref, trace_index, **extra):
    record = {
        "trace_id": format_trace(ISSUE_TRACE_PREFIX, trace_index),
        "kind": kind,
        "subject": subject,
        "basis": basis,
        "question": question,
        "requirement_ref": requirement_ref,
        "status": ISSUE_PENDING,
    }
    record.update(extra)
    validate_issue(record)
    return record


def _clause_owner(clauses_items, clause):
    for item in clauses_items:
        if item["source_clause"] == clause:
            return item["trace_id"]
    return ISSUE_SCOPE_DOCUMENT


def detect_issues(clauses, items, catalog):
    """识别歧义 / 冲突 / 遗漏 / 未归类子句（RE-004），每项生成业务场景澄清问题与判定依据。

    非功能需求缺量化阈值（已量化项不涉及）与模糊表述同时命中同一子句时只登记一条
    歧义项（量化口径问题更具体，避免同一子句重复提问）；既未命中非功能类目线索也
    未命中明确需求线索词的子句不静默丢弃，登记为歧义项留痕待业务确认。
    """
    issues = []

    def add(*args, **kwargs):
        record = _issue(*args, trace_index=len(issues) + 1, **kwargs)
        issues.append(record)
        return record

    unquantified_clauses = {
        item["source_clause"]
        for item in items
        if item["category"] == CATEGORY_NON_FUNCTIONAL and item["quantified"] is None
    }

    # ① 歧义：模糊表述（无限定口径）；已由非功能量化口径歧义覆盖的子句不重复登记
    for clause in clauses:
        if clause in unquantified_clauses:
            continue
        markers = catalog.ambiguity_markers_in(clause)
        if not markers:
            continue
        add(
            ISSUE_AMBIGUITY,
            "、".join(markers),
            "子句含模糊表述「%s」且未给出可验收口径：%s" % ("、".join(markers), clause),
            "「%s」的可验收口径是什么（数值、边界或判定条件）？" % clause,
            _clause_owner(items, clause),
            clauses=[clause],
            markers=list(markers),
        )

    # ② 歧义：非功能需求缺目标项目量化口径（不预置基线）
    for item in items:
        if item["category"] != CATEGORY_NON_FUNCTIONAL or item["quantified"] is not None:
            continue
        add(
            ISSUE_AMBIGUITY,
            item["nfr_name"],
            "非功能需求（类目 %s）未给出目标项目的量化阈值：%s"
            % (item["nfr_name"], item["source_clause"]),
            "%s 的量化阈值是多少（由目标项目给定，不使用任何预设基线）？" % item["nfr_name"],
            item["trace_id"],
            clauses=[item["source_clause"]],
        )

    # ③ 冲突：同一主题的正反模态互斥
    positive = catalog.conflict_modals["positive"]
    negative = catalog.conflict_modals["negative"]
    for topic in catalog.conflict_topics:
        positive_clauses = []
        negative_clauses = []
        for index, clause in enumerate(clauses):
            if topic not in clause:
                continue
            if any(modal in clause for modal in negative):
                negative_clauses.append((index, clause))
            elif any(modal in clause for modal in positive):
                positive_clauses.append((index, clause))
        if not positive_clauses or not negative_clauses:
            continue
        first = min(positive_clauses[0], negative_clauses[0], key=lambda row: row[0])
        second = max(positive_clauses[0], negative_clauses[0], key=lambda row: row[0])
        add(
            ISSUE_CONFLICT,
            topic,
            "主题「%s」出现正反互斥表述：%s ↔ %s" % (topic, first[1], second[1]),
            "「%s」到底要求支持还是禁止？请确认后收敛为单向表述。" % topic,
            _clause_owner(items, first[1]),
            clauses=[first[1], second[1]],
        )

    # ④ 遗漏：需求维度全篇未涉及
    for aspect in catalog.expected_aspects:
        if any(cue in clause for clause in clauses for cue in aspect["cues"]):
            continue
        add(
            ISSUE_GAP,
            aspect["name"],
            "全文未涉及需求维度「%s」：%s" % (aspect["name"], aspect["question"]),
            aspect["question"],
            ISSUE_SCOPE_DOCUMENT,
            aspect_code=aspect["code"],
            clauses=[],
        )

    # ⑤ 未归类子句：既未命中非功能类目线索也未命中明确需求线索词 → 留痕待业务确认
    classified_clauses = {item["source_clause"] for item in items}
    covered_clauses = {
        clause for issue in issues for clause in (issue.get("clauses") or [])
    }
    for clause in clauses:
        if clause in classified_clauses or clause in covered_clauses:
            continue
        add(
            ISSUE_AMBIGUITY,
            "未归类子句",
            "子句未命中非功能类目线索也未命中明确需求线索词，暂未归类：%s" % clause,
            "子句「%s」是否属于功能需求？若是，请改写为带需求线索的明确表述。" % clause,
            ISSUE_SCOPE_DOCUMENT,
            clauses=[clause],
        )

    return issues


def classify(items):
    """分类计数（RE-006）：功能 / 非功能条数与涉及的非功能类目。"""
    functional = [item for item in items if item["category"] == CATEGORY_FUNCTIONAL]
    non_functional = [item for item in items if item["category"] == CATEGORY_NON_FUNCTIONAL]
    codes = []
    for item in non_functional:
        if item["nfr_code"] not in codes:
            codes.append(item["nfr_code"])
    return {
        "functional": len(functional),
        "non_functional": len(non_functional),
        "nfr_codes": codes,
    }


def analyze(statement, catalog):
    """完整识别流程（不含验收与落库，组装见 `manager`）。"""
    clauses = split_clauses(statement, catalog)
    items = extract_items(clauses, catalog)
    return {
        "clauses": clauses,
        "items": items,
        "assumptions": infer_latent(statement, catalog),
        "issues": detect_issues(clauses, items, catalog),
        "classification": classify(items),
    }