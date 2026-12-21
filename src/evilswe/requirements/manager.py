"""需求分析编排：一句话输入 → 结构化需求文档（NFR-002 追溯 / NFR-006 版本化）。

职责边界：识别在 `analyzer`、验收在 `acceptance`、提问在 `dialogue`、结构校验与摘要
在 `model`、落库在 `store`；本模块只做组装、追溯索引、Markdown 渲染与修订输入。
版本管理与变更影响分析归任务 14，本模块只登记版本号/版本历史并产出修订输入。
"""

import datetime

from . import analyzer, acceptance, dialogue as dialogue_module
from .catalog import RequirementsCatalog
from .constants import (
    DEFAULT_VERSION,
    DIALOGUE_ID_PREFIX,
    DOCUMENT_ID_PREFIX,
    ISSUE_CLARIFIED,
    ISSUE_SCOPE_DOCUMENT,
    NAMESPACE_REQUIREMENTS_DIALOGUE,
    NAMESPACE_REQUIREMENTS_DOCUMENTS,
    NAMESPACE_REQUIREMENTS_REVISIONS,
    NFR_POLICY_TARGET_PROJECT,
    REVISION_ID_PREFIX,
    REVISION_STATUS_PENDING_VERSIONING,
    REVISION_TARGET,
    SCHEMA_VERSION,
)
from .errors import REASON_INVALID_RECORD, REASON_NOT_FOUND, REASON_UNKNOWN_ISSUE, RequirementsError
from .model import (
    new_record_id,
    seal_record,
    validate_document,
)


def _utcnow_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def _bigrams(text, ignore):
    """2 字滑动窗口（中文无分词）：剔除规则目录线索词与「系统」等停用二元组。"""
    cleaned = text
    for word in ignore:
        cleaned = cleaned.replace(word, " ")
    cleaned = "".join(cleaned.split())
    return {cleaned[index : index + 2] for index in range(len(cleaned) - 1)}


class RequirementsManager:
    """需求分析构件编排入口。"""

    def __init__(self, store, catalog=None, blackboard=None, space_id=None, user=None, clock=None):
        self.store = store
        self.catalog = catalog or RequirementsCatalog.load()
        self._blackboard = blackboard
        self._space_id = space_id
        self._user = user
        self._clock = clock

    # ---- 基础 ----

    def _now(self):
        return self._clock() if self._clock is not None else _utcnow_iso()

    def _dialogue_channel(self):
        return dialogue_module.RequirementsDialogue(
            self._blackboard, self._space_id, self._user, clock=self._clock
        )

    # ---- 组装 ----

    def _trace_index(self, document):
        trace = {}
        for item in document["items"]:
            linked_assumptions = [
                assumption["trace_id"]
                for assumption in document["assumptions"]
                if assumption.get("requirement_ref") == item["trace_id"]
            ]
            linked_issues = [
                issue["trace_id"]
                for issue in document["issues"]
                if issue.get("requirement_ref") == item["trace_id"]
            ]
            linked_acceptance = [
                criterion["trace_id"]
                for criterion in document["acceptance"]["criteria"]
                if criterion["requirement_ref"] == item["trace_id"]
            ]
            trace[item["trace_id"]] = {
                "category": item["category"],
                "assumptions": linked_assumptions,
                "issues": linked_issues,
                "acceptance": linked_acceptance,
            }
        return trace

    def _link_assumptions(self, assumptions, items):
        for assumption in assumptions:
            triggers = assumption.get("triggers") or []
            owner = ISSUE_SCOPE_DOCUMENT
            for item in items:
                if any(trigger in item["source_clause"] for trigger in triggers):
                    owner = item["trace_id"]
                    break
            assumption["requirement_ref"] = owner
        return assumptions

    def analyze(self, statement):
        """一句话自然语言需求 → 结构化需求文档（含验收条件与验收示例）。"""
        result = analyzer.analyze(statement, self.catalog)
        items = result["items"]
        assumptions = self._link_assumptions(result["assumptions"], items)
        acceptance_block = acceptance.build_acceptance(items, self.catalog)
        document = {
            "schema_version": SCHEMA_VERSION,
            "document_id": new_record_id(DOCUMENT_ID_PREFIX),
            "version": DEFAULT_VERSION,
            "version_history": [
                {
                    "version": DEFAULT_VERSION,
                    "at": self._now(),
                    "reason": "initial_analysis",
                }
            ],
            "source": statement.strip(),
            "generated_at": self._now(),
            "nfr_policy": NFR_POLICY_TARGET_PROJECT,
            "items": items,
            "assumptions": assumptions,
            "issues": result["issues"],
            "acceptance": acceptance_block,
            "classification": result["classification"],
            "dialogue": None,
        }
        document["trace"] = self._trace_index(document)
        return self._persist(document)

    def _persist(self, document):
        sealed = seal_record(document)
        validate_document(sealed)
        self.store.put(NAMESPACE_REQUIREMENTS_DOCUMENTS, sealed["document_id"], sealed)
        return sealed

    # ---- 读取 ----

    def get_document(self, document_id):
        document = self.store.get(NAMESPACE_REQUIREMENTS_DOCUMENTS, document_id)
        if document is None:
            raise RequirementsError(
                REASON_NOT_FOUND, "需求文档不存在：%r" % (document_id,), document_id=document_id
            )
        return document

    def list_documents(self):
        return self.store.list_keys(NAMESPACE_REQUIREMENTS_DOCUMENTS)

    def _resolve(self, document):
        if isinstance(document, dict):
            return document
        return self.get_document(document)

    # ---- 追溯完整性（NFR-002 / NFR-006）----

    def verify_traceability(self, document):
        """统计游离条目：任何条目缺追溯 ID 或挂靠到不存在的条目即计入。"""
        document = self._resolve(document)
        orphans = []
        item_ids = set()
        for item in document.get("items") or []:
            trace_id = item.get("trace_id")
            if not trace_id:
                orphans.append({"entry": "requirement", "reason": "missing_trace_id"})
                continue
            item_ids.add(trace_id)

        def check_ref(entry, field, allowed):
            ref = entry.get(field)
            if ref != ISSUE_SCOPE_DOCUMENT and ref not in allowed:
                orphans.append(
                    {
                        "entry": entry.get("trace_id") or entry.get("document_id"),
                        "field": field,
                        "ref": ref,
                        "reason": "unresolved_reference",
                    }
                )

        for assumption in document.get("assumptions") or []:
            if not assumption.get("trace_id"):
                orphans.append({"entry": "assumption", "reason": "missing_trace_id"})
                continue
            check_ref(assumption, "requirement_ref", item_ids)
        for issue in document.get("issues") or []:
            if not issue.get("trace_id"):
                orphans.append({"entry": "issue", "reason": "missing_trace_id"})
                continue
            check_ref(issue, "requirement_ref", item_ids)
        criteria = (document.get("acceptance") or {}).get("criteria") or []
        examples = (document.get("acceptance") or {}).get("examples") or []
        criterion_ids = set()
        for criterion in criteria:
            if not criterion.get("trace_id"):
                orphans.append({"entry": "criterion", "reason": "missing_trace_id"})
                continue
            criterion_ids.add(criterion["trace_id"])
            check_ref(criterion, "requirement_ref", item_ids)
        for example in examples:
            if not example.get("trace_id"):
                orphans.append({"entry": "example", "reason": "missing_trace_id"})
                continue
            check_ref(example, "criterion_id", criterion_ids)
        return {
            "document_id": document.get("document_id"),
            "orphans": orphans,
            "orphan_count": len(orphans),
            "checked_at": self._now(),
        }

    # ---- 澄清对话（RE-005）----

    def open_dialogue(self, document_id):
        """把文档中的澄清项经黑板用户对话通道逐条提问，落库对话记录。

        幂等：同一文档已有对话记录时复用既有记录（不重复发问、不堆积 reqdlg_ 记录）。
        """
        channel = self._dialogue_channel()
        document = self.get_document(document_id)
        existing_id = (document.get("dialogue") or {}).get("dialogue_id")
        if existing_id:
            existing = self.store.get(NAMESPACE_REQUIREMENTS_DIALOGUE, existing_id)
            if existing is not None:
                return existing
        questions = channel.ask_many(document["issues"])
        record = {
            "dialogue_id": new_record_id(DIALOGUE_ID_PREFIX),
            "document_id": document_id,
            "space_id": channel.space_id,
            "user": channel.user,
            "questions": questions,
            "answers": [],
            "summary": {
                "asked": len(questions),
                "answered": 0,
                "pending": len(questions),
            },
            "generated_at": self._now(),
        }
        sealed = seal_record(record)
        self.store.put(NAMESPACE_REQUIREMENTS_DIALOGUE, sealed["dialogue_id"], sealed)
        document["dialogue"] = {
            "dialogue_id": sealed["dialogue_id"],
            "space_id": sealed["space_id"],
            "asked": sealed["summary"]["asked"],
            "answered": sealed["summary"]["answered"],
            "pending": sealed["summary"]["pending"],
        }
        self._persist(document)
        return sealed

    def answer(self, document_id, issue_id, answer):
        """记录用户澄清答复：条目转 `clarified`，对话记录追加答复留痕。"""
        channel = self._dialogue_channel()
        document = self.get_document(document_id)
        dialogue_ref = document.get("dialogue") or {}
        dialogue_id = dialogue_ref.get("dialogue_id")
        record = (
            self.store.get(NAMESPACE_REQUIREMENTS_DIALOGUE, dialogue_id)
            if dialogue_id
            else None
        )
        if record is None:
            raise RequirementsError(
                REASON_NOT_FOUND,
                "需求文档尚未开启澄清对话：%r" % (document_id,),
                document_id=document_id,
            )
        known = {question["issue_id"] for question in record["questions"]}
        if issue_id not in known:
            raise RequirementsError(
                REASON_UNKNOWN_ISSUE,
                "澄清项不在本次对话提问列表中：%r" % (issue_id,),
                document_id=document_id,
                issue_id=issue_id,
            )
        entry = channel.answer(issue_id, answer)
        for issue in document["issues"]:
            if issue["trace_id"] == issue_id:
                issue["status"] = ISSUE_CLARIFIED
                issue["answer"] = entry["answer"]
                issue["answered_at"] = entry["at"]
        record["answers"].append(entry)
        record["summary"]["answered"] = len(record["answers"])
        record["summary"]["pending"] = max(
            0, record["summary"]["asked"] - record["summary"]["answered"]
        )
        sealed_record = seal_record(record)
        self.store.put(
            NAMESPACE_REQUIREMENTS_DIALOGUE, sealed_record["dialogue_id"], sealed_record
        )
        document["dialogue"] = {
            "dialogue_id": sealed_record["dialogue_id"],
            "space_id": sealed_record["space_id"],
            "asked": sealed_record["summary"]["asked"],
            "answered": sealed_record["summary"]["answered"],
            "pending": sealed_record["summary"]["pending"],
        }
        sealed_document = self._persist(document)
        clarified = [
            issue for issue in sealed_document["issues"] if issue["trace_id"] == issue_id
        ]
        return {
            "issue": clarified[0],
            "dialogue": sealed_record,
            "document_id": document_id,
        }

    # ---- 修订输入（RE-007 输入侧；执行归任务 14）----

    def build_revision_input(self, document_id, feedback):
        """产出用户反馈修订输入，交由任务 14 的版本管理执行。"""
        if not isinstance(feedback, str) or not feedback.strip():
            raise RequirementsError(
                REASON_INVALID_RECORD, "修订输入必须包含用户反馈内容", document_id=document_id
            )
        document = self.get_document(document_id)
        ignore = tuple(self.catalog.explicit_cues) + ("系统",)
        feedback_tokens = _bigrams(feedback, ignore)
        affected = []
        for item in document["items"]:
            item_tokens = _bigrams(item["source_clause"], ignore)
            if feedback_tokens & item_tokens:
                affected.append(item["trace_id"])
        record = {
            "revision_id": new_record_id(REVISION_ID_PREFIX),
            "document_id": document_id,
            "base_version": document["version"],
            "feedback": feedback.strip(),
            "affected_requirement_ids": affected,
            "target": REVISION_TARGET,
            "status": REVISION_STATUS_PENDING_VERSIONING,
            "generated_at": self._now(),
        }
        sealed = seal_record(record)
        self.store.put(NAMESPACE_REQUIREMENTS_REVISIONS, sealed["revision_id"], sealed)
        return sealed

    # ---- 渲染 ----

    def render_markdown(self, document):
        """把结构化需求文档渲染为 Markdown（供演示与任务 14 读取）。"""
        document = self._resolve(document)
        lines = [
            "# 需求文档 %s" % document["document_id"],
            "",
            "- 版本：%s" % document["version"],
            "- 生成时间：%s" % document["generated_at"],
            "- 来源：%s" % document["source"],
            "- 非功能需求口径：目标项目量化口径（不预置 EvilSWE 基线数值）",
            "- 分类：功能 %d 条 / 非功能 %d 条"
            % (
                document["classification"]["functional"],
                document["classification"]["non_functional"],
            ),
            "",
            "## 1. 需求条目",
            "",
            "| 追溯 ID | 类别 | 需求描述 | 来源子句 | 状态 |",
            "|---|---|---|---|---|",
        ]
        for item in document["items"]:
            lines.append(
                "| %s | %s | %s | %s | %s |"
                % (
                    item["trace_id"],
                    item["nfr_name"] or "功能",
                    item["text"],
                    item["source_clause"],
                    item["status"],
                )
            )
        lines.extend(["", "## 2. 待验证假设（待验证，附推测依据）", ""])
        if document["assumptions"]:
            lines.extend(
                [
                    "| 追溯 ID | 推测的需求 | 推测依据 | 待验证项 |",
                    "|---|---|---|---|",
                ]
            )
            for assumption in document["assumptions"]:
                lines.append(
                    "| %s | %s | %s | %s |"
                    % (
                        assumption["trace_id"],
                        assumption["requirement"],
                        assumption["basis"],
                        assumption["verify_by"],
                    )
                )
        else:
            lines.append("本次输入未触发潜在需求推测。")
        lines.extend(["", "## 3. 歧义·冲突·遗漏（澄清项，经业务场景提问）", ""])
        if document["issues"]:
            lines.extend(
                [
                    "| 追溯 ID | 类别 | 主题 | 判定依据 | 澄清状态 |",
                    "|---|---|---|---|---|",
                ]
            )
            for issue in document["issues"]:
                lines.append(
                    "| %s | %s | %s | %s | %s |"
                    % (
                        issue["trace_id"],
                        issue["kind"],
                        issue["subject"],
                        issue["basis"],
                        issue["status"],
                    )
                )
        else:
            lines.append("本次输入未识别到歧义/冲突/遗漏。")
        dialogue = document.get("dialogue")
        if dialogue:
            lines.append(
                "澄清对话：已提问 %d 条，已答复 %d 条，待答复 %d 条。"
                % (dialogue["asked"], dialogue["answered"], dialogue["pending"])
            )
        lines.extend(["", "## 4. 验收条件与验收示例", ""])
        examples = {
            row["criterion_id"]: row for row in document["acceptance"]["examples"]
        }
        for criterion in document["acceptance"]["criteria"]:
            example = examples[criterion["trace_id"]]
            lines.extend(
                [
                    "### %s（需求 %s）" % (criterion["trace_id"], criterion["requirement_ref"]),
                    "",
                    "- 验收条件：Given %s，When %s，Then %s。"
                    % (criterion["given"], criterion["when"], criterion["then"]),
                    "- 可测：%s" % ("是" if criterion["measurable"] else "否（阈值待澄清）"),
                    "- 验收示例（%s）：输入 %s；期望 %s"
                    % (example["kind"], example["input"], example["expected_output"]),
                    "",
                ]
            )
        lines.extend(["## 5. 需求文档版本", ""])
        for entry in document["version_history"]:
            lines.append("- %s（%s，%s）" % (entry["version"], entry["reason"], entry["at"]))
        lines.extend(
            [
                "",
                "> 版本管理与变更影响分析归任务 14；本构件只登记版本号/版本历史并产出修订输入。",
                "",
            ]
        )
        return "\n".join(lines)