"""项目边界测试（Issue #26 / NFR-008：跨项目知识默认拒绝）。

断言口径：上下文组装按 project 隔离；跨项目请求 100% 拒绝
（抛 ContextError 且不产生部分上下文、不写快照）；拒绝留痕可观测。
"""

import unittest

import support
from support import (
    CONTEXT_TASK_ID,
    make_context_manager,
    memory_context,
    seed_context_fixture,
)

from evilswe.context import REASON_CROSS_PROJECT_DENIED


class ContextBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.base = support.make_temp_dir(self)
        self.manager = make_context_manager(self, base_dir=self.base)
        self.fixture = seed_context_fixture(self.manager)

    def test_cross_project_request_denied(self):
        with self.assertRaises(Exception) as caught:
            self.manager.assemble(
                CONTEXT_TASK_ID,
                recall_context=memory_context(project="proj-2"),
            )
        self.assertEqual(caught.exception.reason, REASON_CROSS_PROJECT_DENIED)
        self.assertEqual(caught.exception.details.get("project"), "proj-2")

    def test_denied_request_leaves_no_partial_context(self):
        with self.assertRaises(Exception):
            self.manager.assemble(
                CONTEXT_TASK_ID,
                recall_context=memory_context(project="proj-9"),
            )
        self.assertEqual(self.manager.store.list_keys(), [])

    def test_all_cross_project_variants_denied(self):
        for project in ("proj-2", "proj-3", "proj-x", "other"):
            with self.assertRaises(Exception) as caught:
                self.manager.assemble(
                    CONTEXT_TASK_ID,
                    recall_context=memory_context(project=project),
                )
            self.assertEqual(caught.exception.reason, REASON_CROSS_PROJECT_DENIED)

    def test_same_project_assemble_still_works(self):
        context = self.manager.assemble(
            CONTEXT_TASK_ID,
            recall_context=memory_context(project="proj-1"),
        )
        self.assertEqual(context["project"], "proj-1")
        self.assertEqual(len(context["blocks"]["decisions"]), 1)

    def test_project_memory_of_other_project_not_recalled(self):
        other_project_entry = self.manager.memory.add_entry(
            support.sample_memory_entry(
                layer="project",
                content="proj-2 的项目记忆",
                scope={"kind": "project", "id": "proj-2"},
            )
        )
        context = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        ids = [entry["entry_id"] for entry in context["blocks"]["memories"]]
        self.assertNotIn(other_project_entry["entry_id"], ids)

    def test_unbound_project_manager_rejects_assemble(self):
        manager = make_context_manager(self, project=None)
        with self.assertRaises(Exception) as caught:
            manager.assemble(CONTEXT_TASK_ID, recall_context=memory_context())
        self.assertIn(caught.exception.reason, (
            "context_invalid_context", "context_cross_project_denied",
        ))

    def test_bound_project_matching_recall_cannot_read_other_project_task(self):
        intruder = make_context_manager(
            self, base_dir=self.base, project="proj-2"
        )
        with self.assertRaises(Exception) as caught:
            intruder.assemble(
                CONTEXT_TASK_ID,
                recall_context=memory_context(project="proj-2"),
            )
        self.assertEqual(caught.exception.reason, REASON_CROSS_PROJECT_DENIED)
        self.assertEqual(
            caught.exception.details.get("task_id"), CONTEXT_TASK_ID
        )
        self.assertEqual(intruder.store.list_keys(), [])

    def test_recall_context_none_still_checks_task_ownership(self):
        intruder = make_context_manager(
            self, base_dir=self.base, project="proj-2"
        )
        with self.assertRaises(Exception) as caught:
            intruder.assemble(CONTEXT_TASK_ID, recall_context=None)
        self.assertEqual(caught.exception.reason, REASON_CROSS_PROJECT_DENIED)

    def test_same_project_other_project_task_denied(self):
        other_task = "tsk_" + "f" * 32
        self.manager.task_registry.create(
            title="他项目任务",
            project="proj-2",
            initiator="pm-1",
            task_id=other_task,
        )
        with self.assertRaises(Exception) as caught:
            self.manager.assemble(
                other_task,
                recall_context=memory_context(project="proj-1"),
            )
        self.assertEqual(caught.exception.reason, REASON_CROSS_PROJECT_DENIED)
        self.assertEqual(caught.exception.details.get("task_id"), other_task)

    def test_unknown_task_denied_before_data_access(self):
        unknown_task = "tsk_" + "9" * 32
        with self.assertRaises(Exception) as caught:
            self.manager.assemble(unknown_task, recall_context=None)
        self.assertEqual(caught.exception.reason, REASON_CROSS_PROJECT_DENIED)

    def test_cross_project_task_snapshot_denied_without_write(self):
        intruder = make_context_manager(
            self, base_dir=self.base, project="proj-2"
        )
        with self.assertRaises(Exception) as caught:
            intruder.snapshot(
                CONTEXT_TASK_ID,
                recall_context=memory_context(project="proj-2"),
            )
        self.assertEqual(caught.exception.reason, REASON_CROSS_PROJECT_DENIED)
        self.assertEqual(intruder.store.list_keys(), [])


if __name__ == "__main__":
    unittest.main()
