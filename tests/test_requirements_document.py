"""结构化需求文档测试（Issue #34 / 任务 13 / NFR-002、NFR-006、RE-007 输入侧）。

断言口径：条目一律携带追溯 ID 且游离条目 0；文档登记版本号与版本历史（版本管理与
变更影响分析归任务 14）；Markdown 渲染覆盖需求/假设/澄清/验收四段；用户反馈只产出
修订输入（`target=task-14`、`pending_versioning`），不改动已登记文档版本。
"""

import unittest

from support import make_requirements_env

from evilswe.requirements import (
    DEFAULT_VERSION,
    REASON_NOT_FOUND,
    REVISION_STATUS_PENDING_VERSIONING,
    REVISION_TARGET,
    RequirementsError,
)

STATEMENT = "系统需要支持用户注册。系统需要提供报表导出。登录响应要尽快。"


class DocumentTraceabilityTest(unittest.TestCase):
    def setUp(self):
        self.env = make_requirements_env(self)
        self.manager = self.env["manager"]
        self.document = self.manager.analyze(STATEMENT)

    def test_no_orphan_entries(self):
        result = self.manager.verify_traceability(self.document["document_id"])
        self.assertEqual(result["orphan_count"], 0)
        self.assertEqual(result["orphans"], [])

    def test_every_entry_carries_a_trace_id(self):
        groups = (
            self.document["items"],
            self.document["assumptions"],
            self.document["issues"],
            self.document["acceptance"]["criteria"],
            self.document["acceptance"]["examples"],
        )
        for group in groups:
            self.assertTrue(group)
            for entry in group:
                self.assertTrue(entry["trace_id"].strip())

    def test_trace_index_covers_every_requirement(self):
        trace = self.document["trace"]
        for item in self.document["items"]:
            self.assertIn(item["trace_id"], trace)
            linked = trace[item["trace_id"]]
            self.assertEqual(linked["category"], item["category"])
            self.assertEqual(
                sorted(linked["acceptance"]),
                sorted(
                    row["trace_id"]
                    for row in self.document["acceptance"]["criteria"]
                    if row["requirement_ref"] == item["trace_id"]
                ),
            )

    def test_every_acceptance_criterion_is_linked_to_a_requirement(self):
        item_ids = {item["trace_id"] for item in self.document["items"]}
        for criterion in self.document["acceptance"]["criteria"]:
            self.assertIn(criterion["requirement_ref"], item_ids)

    def test_tampered_document_reports_orphans(self):
        broken = dict(self.document)
        broken["acceptance"] = dict(self.document["acceptance"])
        broken["acceptance"]["examples"] = [
            dict(row, criterion_id="AC-999") for row in self.document["acceptance"]["examples"]
        ]
        result = self.manager.verify_traceability(broken)
        self.assertGreater(result["orphan_count"], 0)

    def test_unknown_document_traceability_rejected(self):
        with self.assertRaises(RequirementsError) as ctx:
            self.manager.verify_traceability("reqdoc_" + "0" * 32)
        self.assertEqual(ctx.exception.reason, REASON_NOT_FOUND)


class DocumentVersionTest(unittest.TestCase):
    def setUp(self):
        self.env = make_requirements_env(self)
        self.manager = self.env["manager"]
        self.document = self.manager.analyze(STATEMENT)

    def test_document_registers_version_and_history(self):
        self.assertEqual(self.document["version"], DEFAULT_VERSION)
        history = self.document["version_history"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["version"], DEFAULT_VERSION)
        self.assertEqual(history[0]["reason"], "initial_analysis")

    def test_markdown_render_contains_all_sections(self):
        markdown = self.manager.render_markdown(self.document["document_id"])
        for heading in ("需求条目", "待验证假设", "歧义·冲突·遗漏", "验收条件与验收示例", "需求文档版本"):
            self.assertIn(heading, markdown)
        self.assertIn(DEFAULT_VERSION, markdown)
        self.assertIn("目标项目量化口径", markdown)

    def test_markdown_render_marks_hypotheses_as_pending_verification(self):
        markdown = self.manager.render_markdown(self.document["document_id"])
        self.assertIn("待验证", markdown)

    def test_checksum_is_stable_across_readback(self):
        reloaded = self.manager.get_document(self.document["document_id"])
        self.assertEqual(reloaded["checksum"], self.document["checksum"])


class RevisionInputTest(unittest.TestCase):
    def setUp(self):
        self.env = make_requirements_env(self)
        self.manager = self.env["manager"]
        self.document = self.manager.analyze(
            "系统需要支持用户注册。系统需要提供报表导出。"
        )

    def test_revision_input_targets_version_management_task(self):
        record = self.manager.build_revision_input(
            self.document["document_id"], "注册流程希望支持短信验证码"
        )
        self.assertTrue(record["revision_id"].startswith("revreq_"))
        self.assertEqual(record["base_version"], DEFAULT_VERSION)
        self.assertEqual(record["target"], REVISION_TARGET)
        self.assertEqual(record["status"], REVISION_STATUS_PENDING_VERSIONING)

    def test_revision_input_collects_affected_requirements(self):
        record = self.manager.build_revision_input(
            self.document["document_id"], "注册流程希望支持短信验证码"
        )
        registration = [
            item["trace_id"]
            for item in self.document["items"]
            if "注册" in item["source_clause"]
        ][0]
        self.assertIn(registration, record["affected_requirement_ids"])
        report = [
            item["trace_id"]
            for item in self.document["items"]
            if "报表导出" in item["source_clause"]
        ][0]
        self.assertNotIn(report, record["affected_requirement_ids"])

    def test_revision_input_does_not_change_document_version(self):
        self.manager.build_revision_input(self.document["document_id"], "增加短信验证码")
        reloaded = self.manager.get_document(self.document["document_id"])
        self.assertEqual(reloaded["version"], DEFAULT_VERSION)
        self.assertEqual(len(reloaded["version_history"]), 1)

    def test_revision_input_is_persisted(self):
        record = self.manager.build_revision_input(
            self.document["document_id"], "注册流程希望支持短信验证码"
        )
        stored = self.env["store"].get("requirements_revisions", record["revision_id"])
        self.assertEqual(stored["document_id"], self.document["document_id"])

    def test_revision_input_for_unknown_document_rejected(self):
        with self.assertRaises(RequirementsError) as ctx:
            self.manager.build_revision_input("reqdoc_" + "0" * 32, "变更")
        self.assertEqual(ctx.exception.reason, REASON_NOT_FOUND)


class DialogueOnDocumentTest(unittest.TestCase):
    def setUp(self):
        self.env = make_requirements_env(self)
        self.manager = self.env["manager"]

    def test_document_records_dialogue_summary(self):
        document = self.manager.analyze("登录响应要尽快。")
        dialogue = self.manager.open_dialogue(document["document_id"])
        reloaded = self.manager.get_document(document["document_id"])
        self.assertEqual(reloaded["dialogue"]["asked"], dialogue["summary"]["asked"])
        self.assertEqual(
            reloaded["dialogue"]["pending"], dialogue["summary"]["pending"]
        )


if __name__ == "__main__":
    unittest.main()