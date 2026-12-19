"""关键决策硬保留测试（Issue #26 / SRS §5.4 ②：保留关键决策及其判断依据）。

断言口径：决策条目（结论 + 判断依据 + 版本绑定）在裁剪中最高优先级；
预算压力下先裁其他区块，决策条目丢失 0（验收判据）。
"""

import unittest

import support
from support import (
    CONTEXT_DOC_VERSION,
    CONTEXT_GIT_SHA,
    CONTEXT_TASK_ID,
    make_context_manager,
    memory_context,
    seed_context_fixture,
)

from evilswe.context import BLOCK_DECISIONS, BLOCK_DOCUMENTS, BLOCK_MEMORIES, BLOCK_TASK_EVENTS


def _pressured_config():
    """预算 = 决策数 + 0 的极端压力配置（任何其他区块都必须被裁光）。"""
    import json
    import os
    import tempfile

    path = os.path.join(tempfile.mkdtemp(prefix="evilswe-context-test-"), "context-model.json")
    with open(
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "config", "context-model.json"),
        encoding="utf-8",
    ) as fh:
        data = json.load(fh)
    data["budget"]["total_entries"] = 1
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    return path


class ContextDecisionsTest(unittest.TestCase):
    def setUp(self):
        self.path = _pressured_config()
        self.manager = make_context_manager(self, config_path=self.path)
        self.fixture = seed_context_fixture(self.manager)

    def test_decisions_hard_kept_under_budget_pressure(self):
        for index in range(8):
            self.manager.memory.add_entry(
                support.sample_memory_entry(
                    layer="department",
                    content="压力样本 %02d：用于挤压其他区块" % index,
                    topics=["压力"],
                    created_at="2026-12-19T11:30:00+00:00",
                )
            )
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        blocks = context["blocks"]
        self.assertEqual(len(blocks[BLOCK_DECISIONS]), 1)
        self.assertEqual(blocks[BLOCK_MEMORIES], [])
        self.assertEqual(blocks[BLOCK_TASK_EVENTS], [])
        self.assertEqual(blocks[BLOCK_DOCUMENTS], [])
        self.assertEqual(context["stats"]["budget"], 1)

    def test_decision_loss_is_zero_even_with_many_decisions(self):
        for index in range(5):
            self.manager.blackboard.publish(
                self.fixture["space_id"],
                "decision_record",
                actor=support.DEFAULT_SCOPE_IDS["personal"],
                payload={"decision": "压力决策 %d：硬保留口径验证" % index},
                refs={
                    "doc_version": CONTEXT_DOC_VERSION,
                    "git_sha": CONTEXT_GIT_SHA,
                    "at": support.CONTEXT_CLOCK,
                    "task_id": CONTEXT_TASK_ID,
                },
            )
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        decisions = context["blocks"][BLOCK_DECISIONS]
        self.assertEqual(len(decisions), 6)
        for entry in decisions:
            self.assertTrue(entry["decision"])
            self.assertEqual(entry["doc_version"], CONTEXT_DOC_VERSION)
            self.assertEqual(entry["git_sha"], CONTEXT_GIT_SHA)

    def test_pruning_order_respected_from_lowest_block(self):
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        self.assertIn(BLOCK_MEMORIES, context["stats"]["pruned"])
        self.assertGreater(context["stats"]["pruned"][BLOCK_MEMORIES], 0)
        self.assertNotIn(BLOCK_DECISIONS, context["stats"]["pruned"])

    def test_decision_basis_from_event_stream(self):
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        entry = context["blocks"][BLOCK_DECISIONS][0]
        self.assertIn("按任务切片重放组装", entry["basis"])

    def test_decisions_only_task_related(self):
        other_task = "tsk_" + "d" * 32
        self.manager.blackboard.publish(
            self.fixture["space_id"],
            "decision_record",
            actor=support.DEFAULT_SCOPE_IDS["personal"],
            payload={"decision": "他任务的决策不应进入本上下文"},
            refs={
                "doc_version": CONTEXT_DOC_VERSION,
                "git_sha": CONTEXT_GIT_SHA,
                "at": support.CONTEXT_CLOCK,
                "task_id": other_task,
            },
        )
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        self.assertEqual(len(context["blocks"][BLOCK_DECISIONS]), 1)

    def test_formal_record_decision_with_task_id_enters_context(self):
        stored = self.manager.blackboard.record_decision(
            self.fixture["space_id"],
            support.DEFAULT_SCOPE_IDS["personal"],
            "正式 API 记录的任务决策：带 task_id 进入决策区",
            CONTEXT_DOC_VERSION,
            CONTEXT_GIT_SHA,
            task_id=CONTEXT_TASK_ID,
        )
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        matches = [
            entry
            for entry in context["blocks"][BLOCK_DECISIONS]
            if entry["message_id"] == stored["message_id"]
        ]
        self.assertEqual(len(matches), 1)
        entry = matches[0]
        self.assertEqual(
            entry["decision"], "正式 API 记录的任务决策：带 task_id 进入决策区"
        )
        self.assertEqual(entry["task_id"], CONTEXT_TASK_ID)
        self.assertEqual(entry["doc_version"], CONTEXT_DOC_VERSION)
        self.assertEqual(entry["git_sha"], CONTEXT_GIT_SHA)
        self.assertTrue(entry["basis"])

    def test_context_record_decision_entry_is_task_bound(self):
        stored = self.manager.record_decision(
            CONTEXT_TASK_ID,
            self.fixture["space_id"],
            support.DEFAULT_SCOPE_IDS["personal"],
            "上下文层封装入口记录的决策",
            doc_version=CONTEXT_DOC_VERSION,
            git_sha=CONTEXT_GIT_SHA,
        )
        self.assertEqual(stored["refs"].get("task_id"), CONTEXT_TASK_ID)
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        matches = [
            entry
            for entry in context["blocks"][BLOCK_DECISIONS]
            if entry["message_id"] == stored["message_id"]
        ]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["task_id"], CONTEXT_TASK_ID)
        self.assertTrue(matches[0]["basis"])
        self.assertEqual(matches[0]["doc_version"], CONTEXT_DOC_VERSION)
        self.assertEqual(matches[0]["git_sha"], CONTEXT_GIT_SHA)

    def test_all_decisions_in_context_are_bound(self):
        """NFR-006 游离决策 0：黑板已保证决策必带绑定，上下文侧再核一遍。"""
        self.manager.blackboard.publish(
            self.fixture["space_id"],
            "decision_record",
            actor=support.DEFAULT_SCOPE_IDS["personal"],
            payload={"decision": "补发决策：游离决策为零的口径验证"},
            refs={
                "doc_version": CONTEXT_DOC_VERSION,
                "git_sha": CONTEXT_GIT_SHA,
                "at": support.CONTEXT_CLOCK,
                "task_id": CONTEXT_TASK_ID,
            },
        )
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        for entry in context["blocks"][BLOCK_DECISIONS]:
            self.assertTrue(entry["git_sha"])
            self.assertTrue(entry["doc_version"])


if __name__ == "__main__":
    unittest.main()
