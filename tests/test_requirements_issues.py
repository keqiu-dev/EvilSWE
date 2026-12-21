"""歧义/冲突/遗漏识别与业务场景澄清对话测试（Issue #34 / 任务 13 / RE-004、RE-005）。

断言口径：模糊表述、正反模态互斥、缺失的需求维度都要被识别为澄清项并附判定依据；
澄清提问经黑板用户对话通道发布（含阻塞原因/等待对象/已尝试路径三要素），用户
答复后条目转 `clarified`；无答复保持 `pending`，不静默放行也不阻塞文档产出。
"""

import unittest

from support import make_requirements_env

from evilswe.requirements import (
    ISSUE_AMBIGUITY,
    ISSUE_CLARIFIED,
    ISSUE_CONFLICT,
    ISSUE_GAP,
    ISSUE_PENDING,
    RequirementsError,
    REASON_DIALOGUE_UNAVAILABLE,
    REASON_EMPTY_ANSWER,
    REASON_UNKNOWN_ISSUE,
)

AMBIGUOUS_STATEMENT = "登录响应要尽快，界面要友好。"
CONFLICT_STATEMENT = "系统必须支持自动同步。系统禁止自动同步。"
PLAIN_STATEMENT = "系统需要支持用户注册。"


def _issues(document, kind=None):
    items = document["issues"]
    return [item for item in items if kind is None or item["kind"] == kind]


class IssueDetectionTest(unittest.TestCase):
    def setUp(self):
        self.env = make_requirements_env(self)
        self.manager = self.env["manager"]

    def test_ambiguous_wording_is_flagged(self):
        document = self.manager.analyze(AMBIGUOUS_STATEMENT)
        ambiguities = _issues(document, ISSUE_AMBIGUITY)
        self.assertTrue(ambiguities)
        joined = " ".join(item["basis"] for item in ambiguities)
        self.assertTrue("尽快" in joined or "友好" in joined)

    def test_conflicting_modals_are_flagged(self):
        document = self.manager.analyze(CONFLICT_STATEMENT)
        conflicts = _issues(document, ISSUE_CONFLICT)
        self.assertEqual(len(conflicts), 1)
        conflict = conflicts[0]
        self.assertEqual(conflict["subject"], "同步")
        self.assertEqual(len(conflict["clauses"]), 2)
        self.assertIn("必须", conflict["clauses"][0])
        self.assertIn("禁止", conflict["clauses"][1])

    def test_missing_dimensions_are_flagged_as_gaps(self):
        document = self.manager.analyze(PLAIN_STATEMENT)
        gaps = _issues(document, ISSUE_GAP)
        codes = {item["aspect_code"] for item in gaps}
        self.assertIn("error_path", codes)
        self.assertIn("boundary", codes)

    def test_every_issue_has_basis_and_question(self):
        document = self.manager.analyze(AMBIGUOUS_STATEMENT)
        for issue in document["issues"]:
            self.assertTrue(issue["basis"].strip())
            self.assertTrue(issue["question"].strip())
            self.assertRegex(issue["trace_id"], r"^QST-\d{3}$")
            self.assertEqual(issue["status"], ISSUE_PENDING)

    def test_issue_ids_are_sequential(self):
        document = self.manager.analyze(PLAIN_STATEMENT)
        ids = [item["trace_id"] for item in document["issues"]]
        self.assertEqual(ids, ["QST-%03d" % (i + 1) for i in range(len(ids))])

    def test_each_ambiguity_clause_is_reported_once(self):
        document = self.manager.analyze("登录响应要尽快。")
        ambiguities = [
            issue
            for issue in document["issues"]
            if issue["kind"] == ISSUE_AMBIGUITY
        ]
        clauses = [clause for issue in ambiguities for clause in issue["clauses"]]
        self.assertEqual(clauses, ["登录响应要尽快"])

    def test_unclassified_clause_is_recorded_not_silently_dropped(self):
        document = self.manager.analyze("系统需要支持用户注册。页面颜色用蓝色。")
        unclassified = [
            issue for issue in document["issues"] if issue["subject"] == "未归类子句"
        ]
        self.assertEqual(len(unclassified), 1)
        issue = unclassified[0]
        self.assertEqual(issue["kind"], ISSUE_AMBIGUITY)
        self.assertEqual(issue["clauses"], ["页面颜色用蓝色"])
        self.assertIn("页面颜色用蓝色", issue["basis"])
        self.assertTrue(issue["question"].strip())
        self.assertEqual(issue["requirement_ref"], "document")
        self.assertTrue(issue["status"] == ISSUE_PENDING)


class ClarificationDialogueTest(unittest.TestCase):
    def setUp(self):
        self.env = make_requirements_env(self)
        self.manager = self.env["manager"]
        self.document = self.manager.analyze(AMBIGUOUS_STATEMENT)

    def test_dialogue_publishes_questions_on_blackboard(self):
        dialogue = self.manager.open_dialogue(self.document["document_id"])
        self.assertTrue(dialogue["questions"])
        self.assertEqual(len(dialogue["questions"]), len(self.document["issues"]))
        messages = self.env["blackboard"].messages(self.env["space_id"])
        published = [
            message
            for message in messages
            if (message.get("payload") or {}).get("role") == "decision_request"
        ]
        self.assertEqual(len(published), len(dialogue["questions"]))
        for message in published:
            payload = message["payload"]
            self.assertEqual(payload["blocked_reason"], "requirements_clarification")
            self.assertEqual(payload["waiting_on"], self.env["user"])
            self.assertTrue(payload["attempted_paths"])

    def test_dialogue_records_pending_when_unanswered(self):
        dialogue = self.manager.open_dialogue(self.document["document_id"])
        self.assertEqual(dialogue["summary"]["asked"], len(self.document["issues"]))
        self.assertEqual(dialogue["summary"]["answered"], 0)
        self.assertEqual(
            dialogue["summary"]["pending"], len(self.document["issues"])
        )
        document = self.manager.get_document(self.document["document_id"])
        self.assertEqual(document["dialogue"]["pending"], len(self.document["issues"]))

    def test_answer_clarifies_issue_and_is_recorded(self):
        dialogue = self.manager.open_dialogue(self.document["document_id"])
        issue_id = dialogue["questions"][0]["issue_id"]
        result = self.manager.answer(self.document["document_id"], issue_id, "以 1 秒为上限")
        self.assertEqual(result["issue"]["status"], ISSUE_CLARIFIED)
        self.assertEqual(result["issue"]["answer"], "以 1 秒为上限")
        self.assertEqual(result["dialogue"]["summary"]["answered"], 1)
        document = self.manager.get_document(self.document["document_id"])
        clarified = [item for item in document["issues"] if item["trace_id"] == issue_id]
        self.assertEqual(clarified[0]["status"], ISSUE_CLARIFIED)

    def test_dialogue_transcript_keeps_user_answers(self):
        dialogue = self.manager.open_dialogue(self.document["document_id"])
        issue_id = dialogue["questions"][0]["issue_id"]
        result = self.manager.answer(self.document["document_id"], issue_id, "以 1 秒为上限")
        self.assertTrue(result["dialogue"]["answers"])
        self.assertEqual(result["dialogue"]["answers"][0]["answer"], "以 1 秒为上限")
        chat = self.env["blackboard"].chat_view(self.env["space_id"])
        self.assertTrue(any("以 1 秒为上限" in row["text"] for row in chat))

    def test_unknown_issue_answer_rejected(self):
        self.manager.open_dialogue(self.document["document_id"])
        with self.assertRaises(RequirementsError) as ctx:
            self.manager.answer(self.document["document_id"], "QST-999", "答复")
        self.assertEqual(ctx.exception.reason, REASON_UNKNOWN_ISSUE)

    def test_dialogue_requires_blackboard(self):
        env = make_requirements_env(self, dialogue=False)
        document = env["manager"].analyze(AMBIGUOUS_STATEMENT)
        with self.assertRaises(RequirementsError) as ctx:
            env["manager"].open_dialogue(document["document_id"])
        self.assertEqual(ctx.exception.reason, REASON_DIALOGUE_UNAVAILABLE)

    def test_blank_answer_rejected_with_dedicated_reason_code(self):
        self.manager.open_dialogue(self.document["document_id"])
        issue_id = self.document["issues"][0]["trace_id"]
        for answer in ("", "   "):
            with self.assertRaises(RequirementsError) as ctx:
                self.manager.answer(self.document["document_id"], issue_id, answer)
            self.assertEqual(ctx.exception.reason, REASON_EMPTY_ANSWER)

    def test_reopening_dialogue_reuses_existing_record(self):
        first = self.manager.open_dialogue(self.document["document_id"])
        second = self.manager.open_dialogue(self.document["document_id"])
        self.assertEqual(first["dialogue_id"], second["dialogue_id"])
        self.assertEqual(
            len(self.env["store"].list_keys("requirements_dialogue")), 1
        )
        messages = self.env["blackboard"].messages(self.env["space_id"])
        published = [
            message
            for message in messages
            if (message.get("payload") or {}).get("role") == "decision_request"
        ]
        self.assertEqual(len(published), len(first["questions"]))

    def test_dialogue_is_persisted(self):
        dialogue = self.manager.open_dialogue(self.document["document_id"])
        stored = self.env["store"].get("requirements_dialogue", dialogue["dialogue_id"])
        self.assertEqual(stored["document_id"], self.document["document_id"])
        self.assertEqual(stored["summary"], dialogue["summary"])


if __name__ == "__main__":
    unittest.main()