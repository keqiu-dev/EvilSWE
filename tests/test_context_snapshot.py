"""上下文快照与跨会话重建测试（Issue #26 / SRS §5.4 ③：长时跨会话续作）。

断言口径：快照随检查点通道写入 context_snapshots 命名空间（同库同原子写纪律）；
跨实例（跨会话）凭快照重建，关键决策与依据完整；缺快照或校验失败回落重新组装。
"""

import unittest

import support
from support import (
    CONTEXT_TASK_ID,
    make_context_manager,
    memory_context,
    seed_context_fixture,
)

from evilswe.context import (
    REASON_CROSS_PROJECT_DENIED,
    ContextSnapshotStore,
)


class ContextSnapshotTest(unittest.TestCase):
    def setUp(self):
        self.base = support.make_temp_dir(self)
        self.manager = make_context_manager(self, base_dir=self.base)
        self.fixture = seed_context_fixture(self.manager)

    def test_snapshot_persisted_and_rebuilt(self):
        real_checkpoint = support.create_context_checkpoint(self.manager)
        checkpoint = self.manager.snapshot(
            CONTEXT_TASK_ID,
            checkpoint_id=real_checkpoint["checkpoint_id"],
            recall_context=memory_context(),
        )
        self.assertTrue(checkpoint["snapshot_id"].startswith("ctxsnap_"))
        self.assertEqual(checkpoint["task_id"], CONTEXT_TASK_ID)
        self.assertEqual(
            checkpoint["checkpoint_id"], real_checkpoint["checkpoint_id"]
        )
        self.assertEqual(len(checkpoint["checksum"]), 64)

        rebuilt = self.manager.rebuild(CONTEXT_TASK_ID)
        self.assertEqual(rebuilt["source"], "snapshot")
        self.assertEqual(rebuilt["snapshot_id"], checkpoint["snapshot_id"])
        decisions = rebuilt["context"]["blocks"]["decisions"]
        self.assertEqual(len(decisions), 1)
        self.assertTrue(decisions[0]["decision"])
        self.assertTrue(decisions[0]["basis"])
        self.assertTrue(decisions[0]["doc_version"])

    def test_cross_instance_rebuild_after_restart(self):
        """模拟跨会话：新 manager 实例（同一存储目录）凭快照重建。"""
        real_checkpoint = support.create_context_checkpoint(self.manager)
        self.manager.snapshot(
            CONTEXT_TASK_ID,
            checkpoint_id=real_checkpoint["checkpoint_id"],
            recall_context=memory_context(),
        )
        second = make_context_manager(self, base_dir=self.base)
        rebuilt = second.rebuild(CONTEXT_TASK_ID)
        self.assertEqual(rebuilt["source"], "snapshot")
        first = self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        self.assertEqual(
            rebuilt["context"]["blocks"], first["blocks"]
        )
        self.assertEqual(
            rebuilt["context"]["blocks"]["decisions"][0]["basis"],
            first["blocks"]["decisions"][0]["basis"],
        )

    def test_rebuild_falls_back_when_no_snapshot(self):
        rebuilt = self.manager.rebuild(CONTEXT_TASK_ID)
        self.assertEqual(rebuilt["source"], "reassembled")
        self.assertIsNone(rebuilt["snapshot_id"])
        self.assertEqual(len(rebuilt["context"]["blocks"]["decisions"]), 1)

    def test_rebuild_falls_back_when_checksum_broken(self):
        self.manager.snapshot(
            CONTEXT_TASK_ID,
            recall_context=memory_context(),
        )
        snapshot_id = self.manager.store.list_keys()[0]
        record = self.manager.store.get(
            "context_snapshots", snapshot_id
        )
        record["context"]["blocks"]["decisions"][0]["decision"] = "被篡改的结论"
        self.manager.store.put("context_snapshots", record["snapshot_id"], record)
        rebuilt = self.manager.rebuild(CONTEXT_TASK_ID)
        self.assertEqual(rebuilt["source"], "reassembled")
        self.assertEqual(
            rebuilt["context"]["blocks"]["decisions"][0]["decision"],
            "上下文组织采用组装快照（ADR-0005 方案 A 投影）",
        )

    def test_rebuild_rejects_cross_project_snapshot(self):
        self.manager.snapshot(
            CONTEXT_TASK_ID,
            recall_context=memory_context(),
        )
        other = make_context_manager(self, base_dir=self.base, project="proj-2")
        with self.assertRaises(Exception) as caught:
            other.rebuild(CONTEXT_TASK_ID)
        self.assertEqual(caught.exception.reason, REASON_CROSS_PROJECT_DENIED)

    def test_unbound_project_manager_rejects_rebuild(self):
        self.manager.snapshot(
            CONTEXT_TASK_ID,
            recall_context=memory_context(),
        )
        unbound = make_context_manager(self, base_dir=self.base, project=None)
        with self.assertRaises(Exception) as caught:
            unbound.rebuild(CONTEXT_TASK_ID)
        self.assertEqual(caught.exception.reason, REASON_CROSS_PROJECT_DENIED)

    def test_snapshot_rejects_unknown_checkpoint_link(self):
        with self.assertRaises(Exception) as caught:
            self.manager.snapshot(
                CONTEXT_TASK_ID,
                checkpoint_id="cp_000000000001",
                recall_context=memory_context(),
            )
        self.assertEqual(caught.exception.reason, "context_invalid_context")
        self.assertEqual(self.manager.store.list_keys(), [])

    def test_snapshot_rejects_checkpoint_of_other_task(self):
        other_task = "tsk_" + "e" * 32
        self.manager.task_registry.create(
            title="另一任务",
            project=support.CONTEXT_PROJECT,
            initiator="pm-1",
            task_id=other_task,
        )
        other_checkpoint = support.create_context_checkpoint(
            self.manager, task_id=other_task
        )
        with self.assertRaises(Exception) as caught:
            self.manager.snapshot(
                CONTEXT_TASK_ID,
                checkpoint_id=other_checkpoint["checkpoint_id"],
                recall_context=memory_context(),
            )
        self.assertEqual(caught.exception.reason, "context_invalid_context")
        self.assertEqual(self.manager.store.list_keys(), [])

    def test_snapshot_store_isolated_namespace(self):
        self.manager.snapshot(
            CONTEXT_TASK_ID,
            recall_context=memory_context(),
        )
        from evilswe.persistence import JsonPersistenceStore

        document = JsonPersistenceStore(self.base).load_document()
        self.assertIn("context_snapshots", document["namespaces"])
        self.assertEqual(len(document["namespaces"]["context_snapshots"]), 1)
        # 既有命名空间语义不被 context 侵入：tasks 仅含 fixture 任务，
        # work_records/checkpoints 仍为空，产物命名空间仍是 fixture 的 3 条
        self.assertEqual(list(document["namespaces"]["tasks"]), [CONTEXT_TASK_ID])
        for name in ("work_records", "checkpoints"):
            self.assertEqual(document["namespaces"][name], {})
        self.assertEqual(len(document["namespaces"]["artifacts"]), 3)

    def test_snapshot_seq_increases(self):
        first = self.manager.snapshot(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        second = self.manager.snapshot(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        self.assertEqual(first["seq"] + 1, second["seq"])

    def test_store_rejects_unknown_namespace(self):
        store = ContextSnapshotStore(support.make_temp_dir(self))
        with self.assertRaises(Exception):
            store.put("checkpoints", "cp_000000000001", {})


if __name__ == "__main__":
    unittest.main()
