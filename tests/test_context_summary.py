"""新成员摘要测试（Issue #26 / SRS §5.4 ⑤：支持新成员快速了解已有工作）。

断言口径：摘要由确定性模板生成（无模型参与、可复算）；五段固定结构
（目标/进展/关键决策/待办/未决问题）；同输入同输出；内容可读非空。
"""

import unittest

import support
from support import (
    CONTEXT_TASK_ID,
    make_context_manager,
    memory_context,
    seed_context_fixture,
)

SUMMARY_SECTIONS = ("目标", "进展", "关键决策", "待办", "未决问题")


class ContextSummaryTest(unittest.TestCase):
    def setUp(self):
        self.manager = make_context_manager(self)
        self.fixture = seed_context_fixture(self.manager)
        self.context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )

    def test_summary_has_five_sections(self):
        summary = self.manager.summarize(self.context)
        for section in SUMMARY_SECTIONS:
            self.assertIn(section, summary["sections"])
        for section in SUMMARY_SECTIONS:
            self.assertIn("## %s" % section, summary["text"])

    def test_summary_deterministic(self):
        first = self.manager.summarize(self.context)
        second = self.manager.summarize(self.context)
        self.assertEqual(first["text"], second["text"])

    def test_summary_contains_goal_progress_decision(self):
        summary = self.manager.summarize(self.context)
        self.assertIn("上下文管理构件演示任务", summary["sections"]["目标"])
        self.assertIn("60", summary["sections"]["进展"])
        decision = self.context["blocks"]["decisions"][0]
        self.assertIn(decision["decision"], summary["sections"]["关键决策"])
        self.assertIn(decision["doc_version"], summary["sections"]["关键决策"])
        self.assertIn(decision["basis"], summary["sections"]["关键决策"])

    def test_summary_pending_issues_from_decision_request(self):
        summary = self.manager.summarize(self.context)
        pending = summary["sections"]["未决问题"]
        self.assertIn("配比未确认", pending)
        self.assertIn("架构组", pending)

    def test_summary_todo_reflects_no_result_yet(self):
        summary = self.manager.summarize(self.context)
        self.assertIn("未发布", summary["sections"]["待办"])

    def test_summary_todo_reflects_published_result(self):
        worker = support.DEFAULT_SCOPE_IDS["personal"]
        self.manager.blackboard.publish_result(
            self.fixture["space_id"], worker, CONTEXT_TASK_ID, ["art_" + "e" * 32]
        )
        self.manager.blackboard.submit_review(
            self.fixture["space_id"], worker, CONTEXT_TASK_ID, "pass",
            comment="四区块组装达标",
        )
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        summary = self.manager.summarize(context)
        self.assertIn("已发布", summary["sections"]["待办"])
        self.assertIn("pass", summary["sections"]["待办"])

    def test_summarize_by_task_id_assembles_on_demand(self):
        summary = self.manager.summarize(task_id=CONTEXT_TASK_ID,
                                         recall_context=memory_context())
        self.assertIn("上下文管理构件演示任务", summary["sections"]["目标"])

    def test_summary_text_is_readable_multiline(self):
        summary = self.manager.summarize(self.context)
        self.assertTrue(summary["text"].strip())
        self.assertGreaterEqual(summary["text"].count("\n"), 5)


if __name__ == "__main__":
    unittest.main()
