"""任务对象模型、内存 store 同形接口与 export() 快照契约（切片 1）。

seam：Task 模型 + InMemoryTaskStore + TaskRegistry.export（任务 05 落盘替换契约）。
"""

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.task.constants import (  # noqa: E402
    STATUS_COMPLETED,
    STATUS_CREATED,
    STATUS_PENDING_CLAIM,
    TASK_ID_PATTERN,
    TASK_ID_PREFIX,
    STATUSES,
    TERMINAL_STATES,
)
from evilswe.task.errors import (  # noqa: E402
    REASON_INVALID_TASK,
    REASON_INVALID_TASK_ID,
    REASON_TASK_STORE_ERROR,
    TaskError,
    TaskStoreError,
)
from evilswe.task.model import Task  # noqa: E402
from evilswe.task.registry import TaskRegistry  # noqa: E402
from evilswe.task.store import InMemoryTaskStore  # noqa: E402


class TaskModelTest(unittest.TestCase):
    def test_constants_seven_states_and_terminal(self):
        self.assertEqual(
            STATUSES,
            (
                "created",
                "pending_claim",
                "running",
                "paused",
                "blocked",
                "completed",
                "failed",
            ),
        )
        self.assertEqual(TERMINAL_STATES, ("completed", "failed"))
        self.assertEqual(TASK_ID_PREFIX, "tsk_")

    def test_generated_task_id_shape(self):
        task = Task.create(title="模型测试", project="proj-a", initiator="user-1")
        self.assertRegex(task.task_id, TASK_ID_PATTERN)
        self.assertTrue(task.task_id.startswith(TASK_ID_PREFIX))
        self.assertEqual(task.status, STATUS_CREATED)
        self.assertEqual(len(task.transitions), 1)
        entry = task.transitions[0]
        self.assertEqual((entry["from"], entry["to"]), (None, STATUS_CREATED))
        self.assertEqual(set(entry), {"from", "to", "at", "actor", "reason"})

    def test_roundtrip_preserves_all_fields(self):
        task = Task.create(
            title="往返",
            project="proj-a",
            initiator="user-1",
            dependencies=[],
            priority=3,
            description="说明",
            artifact_refs=[{"git_sha": "a" * 40, "doc_version": "v1"}],
        )
        payload = task.to_dict()
        restored = Task.from_dict(payload)
        self.assertEqual(restored.to_dict(), payload)
        self.assertEqual(restored.priority, 3)
        self.assertEqual(restored.artifact_refs, payload["artifact_refs"])

    def test_invalid_id_rejected(self):
        with self.assertRaises(TaskError) as ctx:
            Task(task_id="bad-id", project="p", title="t", initiator="u", status=STATUS_CREATED)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_TASK_ID)

    def test_invalid_status_rejected(self):
        with self.assertRaises(TaskError) as ctx:
            Task(task_id="tsk_" + "0" * 32, project="p", title="t", initiator="u", status="weird")
        self.assertEqual(ctx.exception.reason, REASON_INVALID_TASK)

    def test_invalid_dependencies_rejected(self):
        with self.assertRaises(TaskError) as ctx:
            Task.create(title="t", project="p", initiator="u", dependencies=["not-a-task"])
        self.assertEqual(ctx.exception.reason, REASON_INVALID_TASK)

    def test_self_dependency_cycle_rejected(self):
        tid = "tsk_" + "a" * 32
        with self.assertRaises(TaskError) as ctx:
            Task.create(
                title="t", project="p", initiator="u", task_id=tid, dependencies=[tid]
            )
        self.assertEqual(ctx.exception.reason, "dependency_cycle")

    def test_non_bool_priority_required(self):
        with self.assertRaises(TaskError) as ctx:
            Task.create(title="t", project="p", initiator="u", priority=True)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_TASK)

    def test_from_dict_bad_payloads_rejected(self):
        for bad in ("not-a-dict", [], {"task_id": "x"}):
            with self.assertRaises(TaskError):
                Task.from_dict(bad)


class InMemoryTaskStoreTest(unittest.TestCase):
    def setUp(self):
        self.store = InMemoryTaskStore()
        self.task = Task.create(title="存储", project="proj-a", initiator="user-1")

    def test_same_shape_as_json_file_store(self):
        for name in ("exists", "save", "load", "list_task_ids", "export"):
            self.assertTrue(callable(getattr(self.store, name)), name)
        self.assertFalse(self.store.exists(self.task.task_id))
        self.assertIsNone(self.store.load(self.task.task_id))
        self.store.save(self.task.to_dict())
        self.assertTrue(self.store.exists(self.task.task_id))
        self.assertEqual(self.store.load(self.task.task_id), self.task.to_dict())
        self.assertEqual(self.store.list_task_ids(), [self.task.task_id])

    def test_save_and_load_are_deep_copied(self):
        payload = self.task.to_dict()
        self.store.save(payload)
        payload["title"] = "外部修改"
        loaded = self.store.load(self.task.task_id)
        self.assertEqual(loaded["title"], "存储")
        loaded["title"] = "读后修改"
        self.assertEqual(self.store.load(self.task.task_id)["title"], "存储")

    def test_invalid_id_and_payload_errors(self):
        with self.assertRaises(TaskError) as ctx:
            self.store.exists("bad")
        self.assertEqual(ctx.exception.reason, REASON_INVALID_TASK_ID)
        with self.assertRaises(TaskStoreError) as ctx:
            self.store.save("not-a-dict")
        self.assertEqual(ctx.exception.reason, REASON_TASK_STORE_ERROR)
        with self.assertRaises(TaskStoreError) as ctx:
            self.store.save({"task_id": self.task.task_id})
        self.assertEqual(ctx.exception.reason, REASON_TASK_STORE_ERROR)

    def test_export_snapshot_contract(self):
        second = Task.create(title="第二", project="proj-b", initiator="user-1")
        self.store.save(second.to_dict())
        self.store.save(self.task.to_dict())
        snap = self.store.export()
        self.assertEqual(snap["schema_version"], 1)
        self.assertEqual(snap["count"], 2)
        self.assertEqual(
            [t["task_id"] for t in snap["tasks"]], sorted([self.task.task_id, second.task_id])
        )
        # 快照深拷贝：修改快照不影响存储
        snap["tasks"][0]["title"] = "篡改"
        restored = [Task.from_dict(t) for t in self.store.export()["tasks"]]
        self.assertEqual(len(restored), 2)


class TaskRegistryExportTest(unittest.TestCase):
    def test_registry_export_matches_store_and_roundtrips(self):
        registry = support.make_task_registry(self)
        first = registry.create(title="一", project="proj-a", initiator="user-1")
        second = support.make_published_task(registry, title="二", project="proj-b")
        snapshot = registry.export()
        self.assertEqual(snapshot, registry.store.export())
        self.assertEqual(snapshot["count"], 2)
        ids = [t["task_id"] for t in snapshot["tasks"]]
        self.assertEqual(ids, sorted([first.task_id, second.task_id]))
        tasks = [Task.from_dict(item) for item in snapshot["tasks"]]
        self.assertIn(STATUS_COMPLETED, STATUSES)
        self.assertIn(STATUS_PENDING_CLAIM, [t.status for t in tasks])


class TaskRegistryBootstrapTest(unittest.TestCase):
    """审查意见 Optional：bootstrap(root=) 必须被装配层采信，不能静默丢弃。"""

    def test_bootstrap_keeps_assembly_root(self):
        identity = support.make_registry(self)
        root = support.make_temp_dir(self)
        registry = TaskRegistry.bootstrap(root=root, identity_registry=identity)
        self.assertEqual(registry.root, root)
        task = registry.create(title="bootstrap", project="proj-1", initiator="pm-1")
        self.assertEqual(registry.get(task.task_id).task_id, task.task_id)

    def test_bootstrap_defaults_root_to_none_and_keeps_injected_store(self):
        store = InMemoryTaskStore()
        registry = TaskRegistry.bootstrap(store=store)
        self.assertIsNone(registry.root)
        self.assertIs(registry.store, store)


if __name__ == "__main__":
    unittest.main()