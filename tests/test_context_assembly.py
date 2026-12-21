"""上下文组装与配置校验测试（Issue #26 / SRS §5.4 ①④⑦）。

断言口径：配置是区块/预算/裁剪/边界的单一真值（NFR-004）；组装按任务聚合
记忆召回 top-20 + 黑板事件流 + 任务文档 + 关键决策四区块（含结论/判断依据/
版本绑定）；跨项目请求拒绝先于取数，不产生部分上下文（NFR-008）。
"""

import unittest

import support  # noqa: F401  确保 tests 目录可导入
from support import (
    CONTEXT_CONFIG_PATH,
    CONTEXT_DOC_VERSION,
    CONTEXT_GIT_SHA,
    CONTEXT_PROJECT,
    CONTEXT_TASK_ID,
    make_context_manager,
    memory_context,
    seed_context_fixture,
)

from evilswe.context import (
    BLOCKS,
    BLOCK_DECISIONS,
    BLOCK_DOCUMENTS,
    BLOCK_MEMORIES,
    BLOCK_TASK_EVENTS,
    REASON_CROSS_PROJECT_DENIED,
    REASON_INVALID_TASK,
    ContextCatalog,
    ContextConfigError,
    ContextError,
    validate_task_context,
)


def _base_config():
    import json

    with open(CONTEXT_CONFIG_PATH, encoding="utf-8") as fh:
        return json.load(fh)


class ContextCatalogTest(unittest.TestCase):
    def test_load_default_config(self):
        catalog = ContextCatalog.load(CONTEXT_CONFIG_PATH)
        self.assertEqual(catalog.top_k, 20)
        self.assertTrue(catalog.keep_decisions)
        self.assertEqual(
            catalog.pruning_order,
            (BLOCK_MEMORIES, BLOCK_TASK_EVENTS, BLOCK_DOCUMENTS),
        )
        self.assertTrue(catalog.project_isolation)
        self.assertGreater(catalog.budget_total_entries, 0)

    def test_keep_decisions_disabled_is_rejected(self):
        data = _base_config()
        data["pruning"]["keep_decisions"] = False
        with self.assertRaises(Exception):
            ContextCatalog.from_dict(data)

    def test_pruning_order_must_not_contain_decisions(self):
        data = _base_config()
        data["pruning"]["order"] = [BLOCK_MEMORIES, BLOCK_DECISIONS, BLOCK_DOCUMENTS]
        with self.assertRaises(Exception):
            ContextCatalog.from_dict(data)

    def test_pruning_order_must_be_full_permutation(self):
        data = _base_config()
        data["pruning"]["order"] = [BLOCK_MEMORIES, BLOCK_TASK_EVENTS]
        with self.assertRaises(Exception):
            ContextCatalog.from_dict(data)

    def test_summary_sections_must_cover_five_parts(self):
        data = _base_config()
        data["summary"]["sections"] = ["目标", "进展", "关键决策"]
        with self.assertRaises(Exception):
            ContextCatalog.from_dict(data)

    def test_blocks_must_declare_four_blocks(self):
        data = _base_config()
        del data["blocks"][BLOCK_MEMORIES]
        with self.assertRaises(Exception):
            ContextCatalog.from_dict(data)

    def test_decisions_priority_must_be_highest(self):
        data = _base_config()
        data["blocks"][BLOCK_TASK_EVENTS]["priority"] = 1
        with self.assertRaises(Exception):
            ContextCatalog.from_dict(data)

    def test_load_without_path_uses_default_config(self):
        catalog = ContextCatalog.load()
        self.assertEqual(catalog.top_k, 20)
        self.assertTrue(catalog.project_isolation)
        self.assertTrue(catalog.source.endswith("config/context-model.json"))

    def test_project_isolation_disabled_is_rejected(self):
        data = _base_config()
        data["boundary"]["project_isolation"] = False
        with self.assertRaises(ContextConfigError) as caught:
            ContextCatalog.from_dict(data)
        self.assertEqual(caught.exception.reason, "context_config_error")

    def test_missing_task_id_reports_invalid_task_reason(self):
        context = {
            "task_id": "",
            "project": CONTEXT_PROJECT,
            "blocks": {name: [] for name in BLOCKS},
            "binding": {
                "git_sha": CONTEXT_GIT_SHA,
                "doc_version": CONTEXT_DOC_VERSION,
            },
            "obsolete": {},
            "stats": {},
        }
        with self.assertRaises(ContextError) as caught:
            validate_task_context(context)
        self.assertEqual(caught.exception.reason, REASON_INVALID_TASK)


class ContextAssemblyTest(unittest.TestCase):
    def setUp(self):
        self.manager = make_context_manager(self)
        self.fixture = seed_context_fixture(self.manager)

    def test_assemble_has_four_blocks(self):
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        self.assertEqual(
            set(context["blocks"]),
            {BLOCK_MEMORIES, BLOCK_TASK_EVENTS, BLOCK_DECISIONS, BLOCK_DOCUMENTS},
        )

    def test_assemble_consumes_recall_top20(self):
        for index in range(30):
            self.manager.memory.add_entry(
                support.sample_memory_entry(
                    layer="department",
                    content="召回样本 %02d：上下文取数压测条目" % index,
                    topics=["压测"],
                    created_at="2026-12-19T11:20:00+00:00",
                )
            )
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        self.assertLessEqual(len(context["blocks"][BLOCK_MEMORIES]), 20)
        self.assertEqual(context["stats"]["recall_top_k"], 20)

    def test_task_events_from_blackboard_replay(self):
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        kinds = {entry["kind"] for entry in context["blocks"][BLOCK_TASK_EVENTS]}
        self.assertIn("task_published", kinds)
        self.assertIn("progress_report", kinds)
        self.assertIn("decision_record", kinds)
        self.assertIn("user_participation", kinds)
        for entry in context["blocks"][BLOCK_TASK_EVENTS]:
            self.assertTrue(entry["text"])
            self.assertTrue(entry["seq"] >= 1)

    def test_decision_entries_carry_conclusion_basis_binding(self):
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        decisions = context["blocks"][BLOCK_DECISIONS]
        self.assertEqual(len(decisions), 1)
        entry = decisions[0]
        self.assertEqual(entry["decision"], "上下文组织采用组装快照（ADR-0005 方案 A 投影）")
        self.assertTrue(entry["basis"])
        self.assertEqual(entry["doc_version"], CONTEXT_DOC_VERSION)
        self.assertEqual(entry["git_sha"], CONTEXT_GIT_SHA)
        self.assertEqual(entry["task_id"], CONTEXT_TASK_ID)

    def test_documents_block_only_document_kinds(self):
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        kinds = {entry["kind"] for entry in context["blocks"][BLOCK_DOCUMENTS]}
        self.assertEqual(kinds, {"spec", "plan"})

    def test_assemble_result_has_binding_and_checksum(self):
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        self.assertEqual(context["project"], CONTEXT_PROJECT)
        self.assertEqual(context["task_id"], CONTEXT_TASK_ID)
        self.assertEqual(
            context["binding"],
            {"git_sha": CONTEXT_GIT_SHA, "doc_version": CONTEXT_DOC_VERSION},
        )
        self.assertEqual(len(context["checksum"]), 64)

    def test_assemble_denies_cross_project_context(self):
        with self.assertRaises(Exception) as caught:
            self.manager.assemble(
                CONTEXT_TASK_ID,
                recall_context=memory_context(project="proj-2"),
            )
        self.assertEqual(caught.exception.reason, REASON_CROSS_PROJECT_DENIED)
        self.assertIn("proj-2", str(caught.exception))

    def test_denied_assemble_produces_no_snapshot(self):
        with self.assertRaises(Exception):
            self.manager.assemble(
                CONTEXT_TASK_ID,
                recall_context=memory_context(project="proj-2"),
            )
        self.assertEqual(self.manager.store.list_keys(), [])

    def test_assemble_without_bound_project_is_rejected(self):
        manager = make_context_manager(self, project=None)
        with self.assertRaises(Exception):
            manager.assemble(CONTEXT_TASK_ID, recall_context=memory_context())

    def test_assemble_reads_blackboard_messages_once_per_space(self):
        original = self.manager.blackboard.store.read_messages
        calls = []

        def counting(space_id, *args, **kwargs):
            calls.append(space_id)
            return original(space_id, *args, **kwargs)

        self.manager.blackboard.store.read_messages = counting
        self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        space_ids = [
            space["space_id"] for space in self.manager.blackboard.spaces()
        ]
        self.assertEqual(sorted(calls), sorted(space_ids))

    def test_recall_context_defaults_to_bound_project(self):
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context(project=None)
        )
        self.assertEqual(context["project"], CONTEXT_PROJECT)


if __name__ == "__main__":
    unittest.main()
