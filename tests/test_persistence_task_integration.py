"""task 状态机接入持久化钩子与完成态产物绑定门禁。"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.persistence.constants import SCHEMA_VERSION  # noqa: E402
from evilswe.persistence.errors import (  # noqa: E402
    REASON_ARTIFACT_UNBOUND,
    PersistenceError,
)
from evilswe.persistence.manager import PersistenceManager  # noqa: E402
from evilswe.task.constants import (  # noqa: E402
    STATUS_COMPLETED,
    STATUS_PAUSED,
    STATUS_PENDING_CLAIM,
    STATUS_RUNNING,
)
from evilswe.task.errors import (  # noqa: E402
    REASON_PLATFORM_CAPACITY,
    TaskError,
)
from evilswe.task.errors import REASON_ARTIFACT_UNBOUND as TASK_REASON_ARTIFACT_UNBOUND  # noqa: E402
from evilswe.task.registry import TaskRegistry  # noqa: E402

SHA_A = "a" * 40
SHA_B = "b" * 40


class PersistenceTaskIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.base_dir = support.make_temp_dir(self)
        self.identity = support.make_registry(self)
        self.worker_id = support.make_started_worker(self.identity)
        self.clock = [1000.0]
        self.manager = PersistenceManager(
            self.base_dir, now_fn=lambda: self.clock[0]
        )
        self.registry = self.make_registry()

    def make_registry(self):
        return TaskRegistry.bootstrap(
            root=self.base_dir,
            store=self.manager.task_store(),
            identity_registry=self.identity,
            event_hook=self.manager.on_task_event,
            completion_validator=self.manager.validate_completion,
        )

    def running_task(self, title="持久化任务"):
        task = support.make_published_task(
            self.registry, project="proj-1", title=title, initiator="pm-1"
        )
        return self.registry.claim(task.task_id, self.worker_id)

    def test_task_and_artifacts_survive_restart_with_history(self):
        task = self.running_task()
        artifact = self.manager.record_artifact(
            task.task_id, "src/demo.py", "code", SHA_A, "v1.0"
        )
        done = self.registry.complete(
            task.task_id,
            worker_id=self.worker_id,
            artifact_refs=[{"git_sha": SHA_A, "doc_version": "v1.0"}],
        )
        self.assertEqual(done.status, STATUS_COMPLETED)

        restarted_manager = PersistenceManager(self.base_dir)
        restarted = TaskRegistry.bootstrap(
            root=self.base_dir,
            store=restarted_manager.task_store(),
            identity_registry=self.identity,
            event_hook=restarted_manager.on_task_event,
            completion_validator=restarted_manager.validate_completion,
        )
        reloaded = restarted.get(task.task_id)
        self.assertEqual(reloaded.status, STATUS_COMPLETED)
        self.assertEqual(
            reloaded.artifact_refs,
            [{"git_sha": SHA_A, "doc_version": "v1.0"}],
        )
        history = restarted.history(task.task_id)
        self.assertEqual(
            [entry["to"] for entry in history],
            ["created", "pending_claim", "running", "completed"],
        )
        artifacts = restarted_manager.artifacts.list(task.task_id)
        self.assertEqual([item["artifact_id"] for item in artifacts], [artifact["artifact_id"]])
        self.assertEqual(artifacts[0]["git_sha"], SHA_A)
        self.assertEqual(artifacts[0]["doc_version"], "v1.0")
        self.assertEqual(restarted_manager.artifacts.scan()["orphan_count"], 0)

        records = restarted_manager.work_records.list(task.task_id)
        kinds = {item["kind"] for item in records}
        self.assertIn("transition", kinds)
        transition_records = [
            item["payload"]
            for item in records
            if item["kind"] == "transition"
        ]
        self.assertIn("published", [item.get("reason") for item in transition_records])
        self.assertIn("completed", [item.get("to") for item in transition_records])

    def test_transition_hook_records_work_and_periodic_checkpoints(self):
        task = support.make_published_task(
            self.registry, project="proj-1", title="检查点", initiator="pm-1"
        )
        self.registry.claim(task.task_id, self.worker_id)
        first = self.manager.load_latest(task.task_id)
        self.assertIsNotNone(first)
        self.assertEqual(first["seq"], 1)
        self.assertLessEqual(first["interval_seconds"], 60)

        self.clock[0] += 30.0
        self.assertIsNone(self.manager.tick())
        self.assertEqual(len(self.manager.checkpoints.list_checkpoints(task.task_id)), 1)

        self.clock[0] += 30.0
        written = self.manager.tick()
        self.assertTrue(written)
        cps = self.manager.checkpoints.list_checkpoints(task.task_id)
        self.assertEqual(len(cps), 2)
        gap = cps[-1]["timestamp"] - cps[-2]["timestamp"]
        self.assertLessEqual(gap, 60.0)

        self.registry.pause(task.task_id)
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_PAUSED)
        records = self.manager.work_records.list(task.task_id)
        self.assertTrue(any(item["kind"] == "transition" for item in records))

    def test_unbound_artifact_blocks_completion_and_keeps_state(self):
        task = self.running_task("门禁任务")
        history_before = self.registry.history(task.task_id)

        with self.assertRaises(TaskError) as ctx:
            self.registry.complete(
                task.task_id,
                worker_id=self.worker_id,
                artifact_refs=[{"name": "unbound"}],
            )
        self.assertEqual(ctx.exception.reason, REASON_ARTIFACT_UNBOUND)
        self.assertEqual(ctx.exception.reason, TASK_REASON_ARTIFACT_UNBOUND)
        current = self.registry.get(task.task_id)
        self.assertEqual(current.status, STATUS_RUNNING)
        self.assertEqual(self.registry.history(task.task_id), history_before)
        self.assertEqual(current.artifact_refs, [])

        done = self.registry.complete(
            task.task_id,
            worker_id=self.worker_id,
            artifact_refs=[{"git_sha": SHA_B, "doc_version": "v1.0"}],
        )
        self.assertEqual(done.status, STATUS_COMPLETED)

    def test_previously_attached_unbound_ref_still_blocks_completion(self):
        task = self.running_task("既有游离产物")
        self.registry.report_status(
            task.task_id,
            self.worker_id,
            status="running",
            artifact_refs=[{"git_sha": "", "doc_version": "v1.0"}],
        )
        with self.assertRaises(TaskError) as ctx:
            self.registry.complete(
                task.task_id,
                worker_id=self.worker_id,
                artifact_refs=[{"git_sha": SHA_A, "doc_version": "v1.0"}],
            )
        self.assertEqual(ctx.exception.reason, REASON_ARTIFACT_UNBOUND)
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_RUNNING)

    def test_resume_failure_after_apply_discards_pending_transition_event(self):
        recorded = []

        def recording_hook(event_type, task_dict, payload):
            recorded.append((event_type, payload))
            self.manager.on_task_event(event_type, task_dict, payload)

        registry = TaskRegistry.bootstrap(
            root=self.base_dir,
            store=self.manager.task_store(),
            identity_registry=self.identity,
            event_hook=recording_hook,
            completion_validator=self.manager.validate_completion,
        )
        task = support.make_published_task(
            registry, project="proj-1", title="恢复失败任务", initiator="pm-1"
        )
        registry.claim(task.task_id, self.worker_id)
        registry.pause(task.task_id)
        history_before = registry.history(task.task_id)
        recorded.clear()

        # apply 之后、_save 之前失败：未落盘迁移不得残留待派发事件
        with mock.patch.object(registry.scheduler, "admit_object", return_value=False):
            with self.assertRaises(TaskError) as ctx:
                registry.resume(task.task_id)
        self.assertEqual(ctx.exception.reason, REASON_PLATFORM_CAPACITY)
        self.assertEqual(registry.get(task.task_id).status, STATUS_PAUSED)
        self.assertEqual(registry.history(task.task_id), history_before)

        # 后续任意 _save 不得把未落盘的 paused→running 迁移派发给事件钩子
        other = support.make_published_task(
            registry, project="proj-1", title="后续任务", initiator="pm-1"
        )
        stale = [
            payload
            for event_type, payload in recorded
            if event_type == "transition"
            and payload.get("from") == STATUS_PAUSED
            and payload.get("to") == STATUS_RUNNING
        ]
        self.assertEqual(stale, [])
        self.assertEqual(registry.get(other.task_id).status, STATUS_PENDING_CLAIM)
        # 持久化钩子未收到该事件：无“从未发生的 running”工作记录/步骤标记
        stale_records = [
            item
            for item in self.manager.work_records.list(task.task_id)
            if item["kind"] == "transition"
            and item["payload"].get("from") == STATUS_PAUSED
        ]
        self.assertEqual(stale_records, [])
        fake_step = "transition:%d:%s" % (len(history_before) + 1, STATUS_RUNNING)
        self.assertNotIn(
            fake_step, self.manager.checkpoints.completed_steps(task.task_id)
        )

    def test_event_hook_error_isolated_and_reported(self):
        calls = []

        def flaky_hook(event_type, task_dict, payload):
            calls.append((event_type, payload.get("to")))
            if event_type == "created":
                raise RuntimeError("hook boom")

        registry = TaskRegistry.bootstrap(
            root=self.base_dir,
            store=self.manager.task_store(),
            identity_registry=self.identity,
            event_hook=flaky_hook,
            completion_validator=self.manager.validate_completion,
        )
        task = support.make_published_task(
            registry, project="proj-1", title="钩子异常任务", initiator="pm-1"
        )

        # 钩子异常不阻断落盘与后续事件派发
        self.assertEqual(
            registry.get(task.task_id).status, STATUS_PENDING_CLAIM
        )
        self.assertEqual(calls, [("created", None), ("transition", STATUS_PENDING_CLAIM)])
        errors = registry.event_hook_errors
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["event_type"], "created")
        self.assertEqual(errors[0]["task_id"], task.task_id)
        self.assertIn("RuntimeError", errors[0]["error"])
        # 任务状态已按落盘提交（钩子异常不使调用方误判未落盘）
        stored = self.manager.task_store().load(task.task_id)
        self.assertEqual(stored["status"], STATUS_PENDING_CLAIM)

    def _fail_next_save(self):
        real_save = self.registry.store.save
        calls = {"n": 0}

        def failing_save(task):
            if calls["n"] == 0:
                calls["n"] += 1
                raise RuntimeError("injected save failure")
            return real_save(task)

        return mock.patch.object(
            self.registry.store, "save", side_effect=failing_save
        )

    def test_publish_save_failure_rolls_back_scheduler_ledger(self):
        task = self.registry.create(
            title="发布失败任务", project="proj-1", initiator="pm-1"
        )
        with self._fail_next_save():
            with self.assertRaises(RuntimeError):
                self.registry.publish(task.task_id)
        self.assertEqual(self.registry.get(task.task_id).status, "created")
        snap = self.registry.snapshot()
        self.assertEqual(snap["total"], 0)
        self.assertEqual(snap["projects"], {})

        self.registry.publish(task.task_id)
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_PENDING_CLAIM)

    def test_claim_save_failure_rolls_back_scheduler_ledger(self):
        task = support.make_published_task(
            self.registry, project="proj-1", title="认领失败任务", initiator="pm-1"
        )
        with self._fail_next_save():
            with self.assertRaises(RuntimeError):
                self.registry.claim(task.task_id, self.worker_id)
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_PENDING_CLAIM)
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 0)
        self.assertEqual(snap["queued"], 1)
        self.assertEqual(snap["projects"]["proj-1"]["running"], 0)
        self.assertEqual(snap["projects"]["proj-1"]["total"], 1)

        self.registry.claim(task.task_id, self.worker_id)
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_RUNNING)

    def test_resume_save_failure_rolls_back_scheduler_ledger(self):
        task = self.running_task("恢复失败账本")
        self.registry.pause(task.task_id)
        snap_before = self.registry.snapshot()
        self.assertEqual(snap_before["running"], 0)
        self.assertEqual(snap_before["paused"], 1)

        with self._fail_next_save():
            with self.assertRaises(RuntimeError):
                self.registry.resume(task.task_id)
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_PAUSED)
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 0)
        self.assertEqual(snap["paused"], 1)
        self.assertEqual(snap["projects"]["proj-1"]["running"], 0)
        self.assertEqual(snap["projects"]["proj-1"]["paused"], 1)

        self.registry.resume(task.task_id)
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_RUNNING)
        self.assertEqual(self.registry.snapshot()["running"], 1)

    def test_complete_save_failure_rolls_back_scheduler_ledger(self):
        task = self.running_task("完成失败账本")
        with self._fail_next_save():
            with self.assertRaises(RuntimeError):
                self.registry.complete(
                    task.task_id,
                    worker_id=self.worker_id,
                    artifact_refs=[{"git_sha": SHA_A, "doc_version": "v1.0"}],
                )
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_RUNNING)
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 1)
        self.assertEqual(snap["total"], 1)
        self.assertEqual(snap["projects"]["proj-1"]["running"], 1)
        self.assertEqual(snap["projects"]["proj-1"]["total"], 1)

        self.registry.complete(
            task.task_id,
            worker_id=self.worker_id,
            artifact_refs=[{"git_sha": SHA_A, "doc_version": "v1.0"}],
        )
        snap_after = self.registry.snapshot()
        self.assertEqual(snap_after["running"], 0)
        self.assertEqual(snap_after["total"], 0)
        self.assertEqual(snap_after["projects"], {})

    def test_fail_save_failure_rolls_back_scheduler_ledger(self):
        task = self.running_task("失败失败账本")
        with self._fail_next_save():
            with self.assertRaises(RuntimeError):
                self.registry.fail(task.task_id, reason="boom")
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_RUNNING)
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 1)
        self.assertEqual(snap["total"], 1)

        self.registry.fail(task.task_id, reason="boom")
        snap_after = self.registry.snapshot()
        self.assertEqual(snap_after["running"], 0)
        self.assertEqual(snap_after["total"], 0)

    def test_pause_save_failure_rolls_back_scheduler_ledger(self):
        task = self.running_task("暂停失败账本")
        with self._fail_next_save():
            with self.assertRaises(RuntimeError):
                self.registry.pause(task.task_id)
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_RUNNING)
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 1)
        self.assertEqual(snap["paused"], 0)
        self.assertEqual(snap["projects"]["proj-1"]["running"], 1)

    def test_block_save_failure_rolls_back_scheduler_ledger(self):
        from evilswe.task.constants import (
            BLOCK_REASON_TOOL_FAILURE,
            REASON_DEPARTMENTS,
        )

        task = self.running_task("阻塞失败账本")
        with self._fail_next_save():
            with self.assertRaises(RuntimeError):
                self.registry.block(
                    task.task_id,
                    worker_id=self.worker_id,
                    reason_code=BLOCK_REASON_TOOL_FAILURE,
                    responsible_department=REASON_DEPARTMENTS[
                        BLOCK_REASON_TOOL_FAILURE
                    ],
                )
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_RUNNING)
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 1)
        self.assertEqual(snap["blocked"], 0)
        self.assertEqual(snap["projects"]["proj-1"]["running"], 1)

    def test_completion_checkpoint_keeps_new_artifact_refs_after_recover(self):
        """完成态迁移触发的检查点必须含本次新增产物引用，recover 后不得丢失。"""
        task = self.running_task("完成态检查点")
        self.clock[0] += 60.0  # 间隔到期：complete 的事件钩子会写新检查点

        refs = [{"git_sha": SHA_A, "doc_version": "v1.0"}]
        done = self.registry.complete(
            task.task_id, worker_id=self.worker_id, artifact_refs=refs
        )
        self.assertEqual(done.artifact_refs, refs)
        latest = self.manager.load_latest(task.task_id)
        self.assertEqual(latest["task"]["status"], STATUS_COMPLETED)
        self.assertEqual(latest["task"]["artifact_refs"], refs)
        self.assertEqual(latest["artifact_refs"], refs)

        restarted = PersistenceManager(self.base_dir)
        recovered = restarted.recover(task.task_id)
        self.assertEqual(recovered["task"]["artifact_refs"], refs)
        self.assertEqual(recovered["artifact_refs"], refs)
        reloaded = restarted.task_store().load(task.task_id)
        self.assertEqual(reloaded["artifact_refs"], refs)

    def test_block_checkpoint_keeps_new_artifact_refs_after_recover(self):
        """阻塞态迁移触发的检查点同样必须含本次新增产物引用。"""
        from evilswe.task.constants import (
            BLOCK_REASON_TOOL_FAILURE,
            REASON_DEPARTMENTS,
        )

        task = self.running_task("阻塞态检查点")
        self.clock[0] += 60.0  # 间隔到期：block 的事件钩子会写新检查点

        refs = [{"git_sha": SHA_B, "doc_version": "v1.1"}]
        blocked = self.registry.block(
            task.task_id,
            worker_id=self.worker_id,
            artifact_refs=refs,
            reason_code=BLOCK_REASON_TOOL_FAILURE,
            responsible_department=REASON_DEPARTMENTS[BLOCK_REASON_TOOL_FAILURE],
        )
        self.assertEqual(blocked.artifact_refs, refs)
        self.assertEqual(blocked.reports[-1]["artifact_refs"], refs)
        latest = self.manager.load_latest(task.task_id)
        self.assertEqual(latest["task"]["artifact_refs"], refs)
        self.assertEqual(latest["task"]["reports"][-1]["artifact_refs"], refs)
        self.assertEqual(latest["artifact_refs"], refs)

        restarted = PersistenceManager(self.base_dir)
        recovered = restarted.recover(task.task_id)
        self.assertEqual(recovered["task"]["artifact_refs"], refs)
        self.assertEqual(recovered["task"]["reports"][-1]["artifact_refs"], refs)
        reloaded = restarted.task_store().load(task.task_id)
        self.assertEqual(reloaded["artifact_refs"], refs)
        self.assertEqual(reloaded["reports"][-1]["artifact_refs"], refs)

    def test_registry_without_hook_keeps_legacy_behavior(self):
        legacy = support.make_task_registry(self, identity_registry=self.identity)
        task = support.make_published_task(
            legacy, project="proj-1", title="旧语义", initiator="pm-1"
        )
        legacy.claim(task.task_id, self.worker_id)
        done = legacy.complete(task.task_id, worker_id=self.worker_id)
        self.assertEqual(done.status, STATUS_COMPLETED)


if __name__ == "__main__":
    unittest.main()