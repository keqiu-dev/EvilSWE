"""恢复编排（K-007 切片 2）：上下文重建、同 task_id 续跑、阻塞原因码与终态短路。

断言全部落在 `RecoveryManager` 公开 seam 上：恢复结果字典、任务注册表状态、
`work_records` 中的恢复事件与任务模块的阻塞原因码契约。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.identity.constants import (  # noqa: E402
    STATUS_EXITED,
    STATUS_PAUSED as WORKER_PAUSED,
    STATUS_RECLAIMED,
)
from evilswe.identity.errors import REASON_WORKER_NOT_FOUND  # noqa: E402
from evilswe.persistence.errors import REASON_CHECKPOINT_CORRUPT  # noqa: E402
from evilswe.persistence.manager import PersistenceManager  # noqa: E402
from evilswe.recovery.constants import (  # noqa: E402
    EVENT_INTERRUPTION_DETECTED,
    EVENT_RECOVERY_BLOCKED,
    EVENT_RECOVERY_COMPLETED,
    EVENT_RECOVERY_STARTED,
    HEARTBEAT_TIMEOUT_SECONDS,
    INTERRUPTION_HEARTBEAT_TIMEOUT,
    INTERRUPTION_PROCESS_KILLED,
    RECOVERY_STATUS_BLOCKED,
    RECOVERY_STATUS_NOT_RECOVERED,
    RECOVERY_STATUS_RECOVERING,
)
from evilswe.recovery.detector import InterruptionDetector  # noqa: E402
from evilswe.recovery.errors import (  # noqa: E402
    REASON_RECOVERY_NOT_AVAILABLE,
    RecoveryError,
)
from evilswe.recovery.manager import RecoveryManager  # noqa: E402
from evilswe.task.constants import (  # noqa: E402
    BLOCK_REASON_AWAITING_HUMAN_DECISION,
    BLOCK_REASON_CHECKPOINT_UNAVAILABLE,
    BLOCK_REASON_CODES,
    BLOCK_REASON_IDENTITY_UNAVAILABLE,
    BLOCK_REASON_INTERRUPTION_RECOVERY,
    BLOCK_REASON_RESOURCE_EXHAUSTED,
    REASON_DEPARTMENTS,
    STATUS_BLOCKED,
    STATUS_COMPLETED,
    STATUS_CREATED,
    STATUS_PAUSED,
    STATUS_PENDING_CLAIM,
    STATUS_RUNNING,
)
from evilswe.task.errors import REASON_IDENTITY_NOT_ACTIVE, TaskError  # noqa: E402
from evilswe.task.lifecycle import TASK_TRANSITION_TABLE  # noqa: E402

SHA_OK = "a" * 40


class RecoveryManagerTest(unittest.TestCase):
    """恢复编排切片：重启后从最近检查点续跑。"""

    def setUp(self):
        self.base_dir = support.make_temp_dir(self)
        self.clock = [1000.0]
        self.identity = support.make_identity_at(self.base_dir)
        self.worker_id = support.make_started_worker(self.identity)
        self.manager = PersistenceManager(self.base_dir, now_fn=self.now)
        self.registry = support.make_persistent_task_registry(self.manager, self.identity)
        self.recovery = RecoveryManager(
            self.manager, task_registry=self.registry, identity_registry=self.identity,
            now_fn=self.now,
        )
        self.detector = self.recovery.detector
        self.task = support.make_running_persistent_task(self.registry, self.worker_id)

    def now(self):
        return self.clock[0]

    # ---- helpers ----

    def write_checkpoint_with_steps(self, steps, progress=None, at=None):
        self.clock[0] = at if at is not None else self.clock[0]
        task = self.registry.get(self.task.task_id)
        if progress is not None:
            task.progress = progress
        for step in steps:
            self.manager.mark_step(self.task.task_id, step)
        task_dict = task.to_dict()
        self.manager.task_store().save(task_dict)
        return self.manager.write_checkpoint(task_dict, now=self.clock[0])

    def restart(self, identity=None, **registry_overrides):
        """模拟内核重启：同一落盘目录装配全新构件实例。"""
        manager = PersistenceManager(self.base_dir, now_fn=self.now)
        identity = identity if identity is not None else support.make_identity_at(self.base_dir)
        registry = support.make_persistent_task_registry(
            manager, identity, **registry_overrides
        )
        recovery = RecoveryManager(
            manager, task_registry=registry, identity_registry=identity, now_fn=self.now
        )
        return manager, registry, recovery

    def recovery_events(self, kind, task_id=None):
        return [
            item
            for item in self.manager.work_records.list(task_id or self.task.task_id)
            if item["kind"] == kind
        ]

    # ---- 正常恢复 ----

    def test_recover_rebuilds_context_and_reuses_original_task_id(self):
        checkpoint = self.write_checkpoint_with_steps(
            ["step-1", "step-2"], progress={"step": 2}, at=1010.0
        )
        self.detector.record_heartbeat(
            self.task.task_id, instance_id="inst-1", worker_id=self.worker_id, at=1000.0
        )
        self.clock[0] = 1020.0
        self.detector.report_interruption(
            self.task.task_id, reason_code=INTERRUPTION_PROCESS_KILLED, detected_at=1020.0
        )
        task_ids_before = sorted(self.registry.list_task_ids())

        manager, registry, recovery = self.restart()
        result = recovery.recover(self.task.task_id)

        self.assertTrue(result["recovered"], result)
        self.assertEqual(result["status"], RECOVERY_STATUS_RECOVERING)
        self.assertEqual(result["task_id"], self.task.task_id)
        context = result["context"]
        self.assertEqual(context["task_id"], self.task.task_id)
        self.assertEqual(context["checkpoint_id"], checkpoint["checkpoint_id"])
        # 既有持久化钩子把每次状态迁移也记为步骤标记（transition:N:to），
        # 恢复上下文必须完整带回这些标记 + 本次步骤标记
        self.assertLessEqual({"step-1", "step-2"}, set(context["completed_steps"]))
        self.assertEqual(context["task"]["progress"], {"step": 2})
        self.assertEqual(context["interruption"]["reason_code"], INTERRUPTION_PROCESS_KILLED)
        self.assertEqual(context["identity"]["worker_id"], self.worker_id)
        self.assertEqual(context["identity"]["department"], "software")
        self.assertEqual(
            context["soul_reference"],
            self.identity.get_soul_reference(self.worker_id),
        )
        self.assertEqual(context["soul_reference"]["version"], 1)

        # 同 ID 续跑：任务数不变，任务回到 running（未生成新任务）
        self.assertEqual(sorted(registry.list_task_ids()), task_ids_before)
        self.assertEqual(registry.get(self.task.task_id).status, STATUS_RUNNING)
        # 中断-恢复链路事件齐备
        events = recovery.recovery_events(self.task.task_id)
        kinds = [item["kind"] for item in events]
        self.assertIn(EVENT_INTERRUPTION_DETECTED, kinds)
        self.assertIn(EVENT_RECOVERY_STARTED, kinds)

    def test_recovered_task_can_continue_and_complete_under_same_id(self):
        self.write_checkpoint_with_steps(["step-1"], at=1010.0)
        self.detector.record_heartbeat(
            self.task.task_id, instance_id="inst-1", worker_id=self.worker_id, at=1000.0
        )
        self.clock[0] = 1020.0
        self.detector.report_interruption(
            self.task.task_id, reason_code=INTERRUPTION_PROCESS_KILLED, detected_at=1020.0
        )
        manager, registry, recovery = self.restart()
        recovery.recover(self.task.task_id)

        task = registry.get(self.task.task_id)
        self.assertEqual(task.task_id, self.task.task_id)
        self.assertEqual(task.status, STATUS_RUNNING)
        self.assertIn("step-1", manager.checkpoints.completed_steps(self.task.task_id))

    def test_paused_task_is_requeued_through_resume(self):
        self.write_checkpoint_with_steps(["step-1"], at=1010.0)
        self.registry.pause(self.task.task_id)
        self.assertEqual(self.registry.get(self.task.task_id).status, STATUS_PAUSED)
        self.clock[0] = 1030.0
        self.detector.report_interruption(self.task.task_id, reason_code="process_killed")

        manager, registry, recovery = self.restart()
        result = recovery.recover(self.task.task_id)

        self.assertTrue(result["recovered"], result)
        self.assertEqual(registry.get(self.task.task_id).status, STATUS_RUNNING)

    def test_recover_interrupted_scans_and_recovers_every_running_task(self):
        second = support.make_running_persistent_task(self.registry, self.worker_id, title="任务 B")
        for task in (self.task, second):
            self.write_checkpoint_for(task.task_id, ["step-a"])
            self.detector.record_heartbeat(
                task.task_id, instance_id="inst-" + task.task_id[-4:],
                worker_id=self.worker_id, at=1000.0,
            )
        self.clock[0] = 1000.0 + 120.0

        manager, registry, recovery = self.restart()
        results = recovery.recover_interrupted()

        self.assertEqual(len(results), 2, results)
        self.assertTrue(all(item["recovered"] for item in results), results)
        self.assertEqual(registry.get(self.task.task_id).status, STATUS_RUNNING)
        self.assertEqual(registry.get(second.task_id).status, STATUS_RUNNING)

    def test_recovered_task_gets_new_instance_heartbeat_for_redetection(self):
        self.write_checkpoint_with_steps(["step-1"], at=1010.0)
        self.detector.record_heartbeat(
            self.task.task_id, instance_id="inst-1", worker_id=self.worker_id, at=1000.0
        )
        self.clock[0] = 1000.0 + HEARTBEAT_TIMEOUT_SECONDS + 5.0
        first = self.detector.scan()

        self.assertEqual(len(first), 1, first)
        self.assertEqual(
            first[0]["payload"]["reason_code"], INTERRUPTION_HEARTBEAT_TIMEOUT
        )

        result = self.recovery.recover(self.task.task_id)

        self.assertTrue(result["recovered"], result)
        self.assertEqual(self.registry.get(self.task.task_id).status, STATUS_RUNNING)
        # 恢复成功必须为新的执行实例登记心跳，作为后续中断检测基线
        latest = self.detector.latest_heartbeat(self.task.task_id)
        self.assertIsNotNone(latest)
        recovered_payload = latest["payload"]
        self.assertEqual(recovered_payload["heartbeat_at"], self.clock[0])
        self.assertNotEqual(recovered_payload["instance_id"], "inst-1")
        # 新实例尚在心跳阈值内：不得误判中断
        self.assertEqual(self.detector.scan(), [])

        # 恢复后同实例无新心跳再次超时：必须出现第 2 次中断与第 2 个 episode
        self.clock[0] = self.clock[0] + HEARTBEAT_TIMEOUT_SECONDS + 5.0
        second = self.detector.scan()
        self.assertEqual(len(second), 1, second)
        second_payload = second[0]["payload"]
        self.assertEqual(second_payload["reason_code"], INTERRUPTION_HEARTBEAT_TIMEOUT)
        self.assertNotEqual(second_payload["instance_id"], "inst-1")
        self.assertEqual(
            second_payload["interrupted_at"],
            recovered_payload["heartbeat_at"] + HEARTBEAT_TIMEOUT_SECONDS,
        )
        episodes = self.recovery.timeline.episodes(self.task.task_id)
        self.assertEqual(len(episodes), 2, episodes)

    def test_recover_without_task_registry_raises_recovery_error(self):
        self.write_checkpoint_with_steps(["step-1"], at=1010.0)
        self.clock[0] = 1015.0
        self.detector.report_interruption(
            self.task.task_id, reason_code=INTERRUPTION_PROCESS_KILLED
        )
        manager, registry, _ = self.restart()
        recovery = RecoveryManager(
            manager, task_registry=None, identity_registry=self.identity, now_fn=self.now
        )

        with self.assertRaises(RecoveryError) as ctx:
            recovery.recover(self.task.task_id)

        self.assertEqual(ctx.exception.reason, REASON_RECOVERY_NOT_AVAILABLE)
        self.assertEqual(registry.get(self.task.task_id).status, STATUS_RUNNING)

    def write_checkpoint_for(self, task_id, steps, at=None):
        clock = at if at is not None else self.clock[0]
        for step in steps:
            self.manager.mark_step(task_id, step)
        task_dict = self.registry.get(task_id).to_dict()
        self.manager.task_store().save(task_dict)
        return self.manager.write_checkpoint(task_dict, now=clock)

    # ---- 阻塞路径（NFR-009：原因码 + 责任部门）----

    def assert_blocked_with(self, result, registry, reason_code, department, detail_kw=None):
        self.assertFalse(result["recovered"], result)
        self.assertEqual(result["status"], RECOVERY_STATUS_BLOCKED)
        self.assertEqual(result["reason_code"], reason_code)
        self.assertEqual(result["responsible_department"], department)
        blocked = registry.get(self.task.task_id)
        self.assertEqual(blocked.status, STATUS_BLOCKED)
        self.assertEqual(blocked.reason_code, reason_code)
        self.assertEqual(blocked.responsible_department, department)
        events = self.recovery_events(EVENT_RECOVERY_BLOCKED)
        self.assertTrue(events, "缺少 recovery_blocked 事件")
        payload = events[-1]["payload"]
        self.assertEqual(payload["reason_code"], reason_code)
        self.assertEqual(payload["responsible_department"], department)
        return payload

    def clear_checkpoints(self):
        for checkpoint in self.manager.list_checkpoints():
            self.manager.store.delete("checkpoints", checkpoint["checkpoint_id"])

    def test_missing_checkpoint_blocks_with_reason_and_department(self):
        self.clear_checkpoints()
        self.clock[0] = 1010.0
        self.detector.report_interruption(self.task.task_id, reason_code="process_killed")

        manager, registry, recovery = self.restart()
        result = recovery.recover(self.task.task_id)

        self.assert_blocked_with(
            result, registry, BLOCK_REASON_CHECKPOINT_UNAVAILABLE,
            REASON_DEPARTMENTS[BLOCK_REASON_CHECKPOINT_UNAVAILABLE],
        )
        # 任务未被删除（不丢任务）
        self.assertIn(self.task.task_id, registry.list_task_ids())

    def test_corrupt_checkpoint_blocks_without_overwriting_task_store(self):
        checkpoint = self.write_checkpoint_with_steps(["step-1"], progress={"step": 1}, at=1010.0)
        tampered = dict(checkpoint, completed_steps=["step-1", "injected"])
        self.manager.store.put("checkpoints", checkpoint["checkpoint_id"], tampered)
        # 检查点之后的运行进度（未被检查点覆盖的真实状态）
        live = self.registry.get(self.task.task_id)
        live.progress = {"step": 9}
        self.manager.task_store().save(live.to_dict())
        self.clock[0] = 1015.0
        self.detector.report_interruption(self.task.task_id, reason_code="process_killed")

        manager, registry, recovery = self.restart()
        result = recovery.recover(self.task.task_id)

        payload = self.assert_blocked_with(
            result, registry, BLOCK_REASON_CHECKPOINT_UNAVAILABLE,
            REASON_DEPARTMENTS[BLOCK_REASON_CHECKPOINT_UNAVAILABLE],
        )
        self.assertEqual(payload["detail"], REASON_CHECKPOINT_CORRUPT)
        # 损坏检查点不得覆盖任务库：检查点之后的进度仍在
        self.assertEqual(
            manager.task_store().load(self.task.task_id)["progress"], {"step": 9}
        )

    def test_identity_unavailable_blocks_with_hr_department(self):
        self.write_checkpoint_with_steps(["step-1"], at=1010.0)
        self.clock[0] = 1015.0
        self.detector.report_interruption(self.task.task_id, reason_code="process_killed")

        empty_identity = support.make_identity_at(support.make_temp_dir(self))
        manager, registry, recovery = self.restart(identity=empty_identity)
        result = recovery.recover(self.task.task_id)

        self.assert_blocked_with(
            result, registry, BLOCK_REASON_IDENTITY_UNAVAILABLE,
            REASON_DEPARTMENTS[BLOCK_REASON_IDENTITY_UNAVAILABLE],
        )
        self.assertEqual(result["detail"], REASON_WORKER_NOT_FOUND)

    def test_inactive_identity_statuses_block_with_identity_unavailable(self):
        for target in (WORKER_PAUSED, STATUS_EXITED, STATUS_RECLAIMED):
            with self.subTest(identity_status=target):
                base_dir = support.make_temp_dir(self)
                clock = [1000.0]
                identity = support.make_identity_at(base_dir)
                worker_id = support.make_started_worker(identity)
                manager = PersistenceManager(base_dir, now_fn=lambda: clock[0])
                registry = support.make_persistent_task_registry(manager, identity)
                task = support.make_running_persistent_task(
                    registry, worker_id, title="身份不可认领的任务"
                )
                manager.mark_step(task.task_id, "step-1")
                task_dict = registry.get(task.task_id).to_dict()
                manager.task_store().save(task_dict)
                manager.write_checkpoint(task_dict, now=1000.0)
                clock[0] = 1015.0
                detector = InterruptionDetector(
                    manager, task_registry=registry, now_fn=lambda: clock[0]
                )
                detector.report_interruption(
                    task.task_id, reason_code=INTERRUPTION_PROCESS_KILLED
                )
                if target == STATUS_RECLAIMED:
                    identity.transition(worker_id, STATUS_EXITED)
                    identity.transition(worker_id, target)
                else:
                    identity.transition(worker_id, target)

                manager2 = PersistenceManager(base_dir, now_fn=lambda: clock[0])
                identity2 = support.make_identity_at(base_dir)
                registry2 = support.make_persistent_task_registry(manager2, identity2)
                recovery = RecoveryManager(
                    manager2,
                    task_registry=registry2,
                    identity_registry=identity2,
                    now_fn=lambda: clock[0],
                )
                result = recovery.recover(task.task_id)

                self.assertFalse(result["recovered"], result)
                self.assertEqual(result["status"], RECOVERY_STATUS_BLOCKED)
                self.assertEqual(result["reason_code"], BLOCK_REASON_IDENTITY_UNAVAILABLE)
                self.assertEqual(
                    result["responsible_department"],
                    REASON_DEPARTMENTS[BLOCK_REASON_IDENTITY_UNAVAILABLE],
                )
                self.assertEqual(result["detail"], REASON_IDENTITY_NOT_ACTIVE)
                blocked = registry2.get(task.task_id)
                self.assertEqual(blocked.status, STATUS_BLOCKED)
                self.assertEqual(blocked.reason_code, BLOCK_REASON_IDENTITY_UNAVAILABLE)
                self.assertEqual(
                    blocked.responsible_department,
                    REASON_DEPARTMENTS[BLOCK_REASON_IDENTITY_UNAVAILABLE],
                )
                events = [
                    item
                    for item in manager2.work_records.list(task.task_id)
                    if item["kind"] == EVENT_RECOVERY_BLOCKED
                ]
                self.assertTrue(events, "缺少 recovery_blocked 事件")
                self.assertNotIn("transition_error", events[-1]["payload"])

    def test_created_and_pending_claim_tasks_land_blocked_on_unrecoverable_path(self):
        created = self.registry.create(
            title="创建态任务", project="proj-1", initiator="pm-1"
        )
        pending = support.make_published_task(
            self.registry, project="proj-1", title="待认领任务", initiator="pm-1"
        )
        self.assertEqual(created.status, STATUS_CREATED)
        self.assertEqual(pending.status, STATUS_PENDING_CLAIM)
        self.clear_checkpoints()
        self.clock[0] = 1010.0
        for task in (created, pending):
            self.detector.report_interruption(
                task.task_id, reason_code="process_killed", detected_at=1010.0
            )

        manager, registry, recovery = self.restart()
        for task, source_status in (
            (created, STATUS_CREATED),
            (pending, STATUS_PENDING_CLAIM),
        ):
            with self.subTest(source_status=source_status):
                result = recovery.recover(task.task_id)

                self.assertFalse(result["recovered"], result)
                self.assertEqual(result["status"], RECOVERY_STATUS_BLOCKED)
                self.assertEqual(
                    result["reason_code"], BLOCK_REASON_CHECKPOINT_UNAVAILABLE
                )
                self.assertEqual(result["task_status"], STATUS_BLOCKED)
                blocked = registry.get(task.task_id)
                self.assertEqual(blocked.status, STATUS_BLOCKED)
                self.assertEqual(
                    blocked.reason_code, BLOCK_REASON_CHECKPOINT_UNAVAILABLE
                )
                self.assertEqual(
                    blocked.responsible_department,
                    REASON_DEPARTMENTS[BLOCK_REASON_CHECKPOINT_UNAVAILABLE],
                )
                events = [
                    item
                    for item in manager.work_records.list(task.task_id)
                    if item["kind"] == EVENT_RECOVERY_BLOCKED
                ]
                self.assertTrue(events, "缺少 recovery_blocked 事件")
                self.assertEqual(
                    events[-1]["payload"]["responsible_department"],
                    REASON_DEPARTMENTS[BLOCK_REASON_CHECKPOINT_UNAVAILABLE],
                )
                self.assertNotIn("transition_error", events[-1]["payload"])

    def test_capacity_exhausted_blocks_and_recovery_can_retry_after_release(self):
        self.write_checkpoint_with_steps(["step-1"], at=1010.0)
        self.clock[0] = 1015.0
        self.detector.report_interruption(self.task.task_id, reason_code="process_killed")

        manager, registry, recovery = self.restart(max_platform_objects=0)
        result = recovery.recover(self.task.task_id)
        self.assert_blocked_with(
            result, registry, BLOCK_REASON_RESOURCE_EXHAUSTED,
            REASON_DEPARTMENTS[BLOCK_REASON_RESOURCE_EXHAUSTED],
        )

        # 容量释放后重试恢复：blocked → running（任务不丢）
        manager2, registry2, recovery2 = self.restart()
        retry = recovery2.recover(self.task.task_id)
        self.assertTrue(retry["recovered"], retry)
        self.assertEqual(registry2.get(self.task.task_id).status, STATUS_RUNNING)

    def test_terminal_task_is_not_recovered_and_emits_no_recovery_events(self):
        self.write_checkpoint_with_steps(["step-1"], at=1010.0)
        self.registry.complete(
            self.task.task_id, worker_id=self.worker_id,
            artifact_refs=[{"git_sha": SHA_OK, "doc_version": "v1.0"}],
        )
        events_before = self.recovery.recovery_events(self.task.task_id)

        manager, registry, recovery = self.restart()
        first = recovery.recover(self.task.task_id)
        second = recovery.recover(self.task.task_id)

        for result in (first, second):
            self.assertFalse(result["recovered"])
            self.assertEqual(result["status"], RECOVERY_STATUS_NOT_RECOVERED)
            self.assertEqual(result["reason"], "terminal_state")
        self.assertEqual(
            [item["record_id"] for item in recovery.recovery_events(self.task.task_id)
             if item["kind"] != "heartbeat"],
            [item["record_id"] for item in events_before if item["kind"] != "heartbeat"],
        )
        self.assertEqual(registry.get(self.task.task_id).status, STATUS_COMPLETED)

    # ---- 反复恢复的幂等 ----

    def test_repeated_recovery_does_not_duplicate_started_events(self):
        self.write_checkpoint_with_steps(["step-1"], at=1010.0)
        self.clock[0] = 1015.0
        self.detector.report_interruption(self.task.task_id, reason_code="process_killed")

        manager, registry, recovery = self.restart()
        recovery.recover(self.task.task_id)
        recovery.recover(self.task.task_id)

        started = [
            item
            for item in self.manager.work_records.list(self.task.task_id)
            if item["kind"] == EVENT_RECOVERY_STARTED
        ]
        self.assertEqual(len(started), 1, started)


class TaskModuleRecoveryExtensionsTest(unittest.TestCase):
    """任务模块为恢复做的向后兼容最小扩展。"""

    def test_recovery_reason_codes_are_in_closed_set_with_departments(self):
        for code in (BLOCK_REASON_INTERRUPTION_RECOVERY, BLOCK_REASON_CHECKPOINT_UNAVAILABLE):
            self.assertIn(code, BLOCK_REASON_CODES)
            self.assertIn(code, REASON_DEPARTMENTS)
        self.assertEqual(set(REASON_DEPARTMENTS), set(BLOCK_REASON_CODES))
        # 既有原因码映射不变（不破坏既有测试与语义）
        self.assertEqual(
            REASON_DEPARTMENTS[BLOCK_REASON_AWAITING_HUMAN_DECISION], "project"
        )
        self.assertEqual(REASON_DEPARTMENTS[BLOCK_REASON_IDENTITY_UNAVAILABLE], "hr")

    def test_created_and_pending_claim_to_blocked_edges_allow_unrecoverable_block(self):
        for source in (STATUS_CREATED, STATUS_PENDING_CLAIM):
            self.assertIn((source, STATUS_BLOCKED), TASK_TRANSITION_TABLE)
            self.assertEqual(
                TASK_TRANSITION_TABLE[(source, STATUS_BLOCKED)], "blocked_metadata"
            )

    def test_paused_to_blocked_edge_is_allowed_only_with_blocked_metadata(self):
        self.assertIn((STATUS_PAUSED, STATUS_BLOCKED), TASK_TRANSITION_TABLE)
        self.assertEqual(
            TASK_TRANSITION_TABLE[(STATUS_PAUSED, STATUS_BLOCKED)], "blocked_metadata"
        )

        base_dir = support.make_temp_dir(self)
        identity = support.make_identity_at(base_dir)
        worker = support.make_started_worker(identity)
        manager = PersistenceManager(base_dir)
        registry = support.make_persistent_task_registry(manager, identity)
        task = support.make_running_persistent_task(registry, worker)
        registry.pause(task.task_id)

        with self.assertRaises(TaskError):
            registry.block(task.task_id, kernel_actor=True)
        blocked = registry.block(
            task.task_id,
            reason_code=BLOCK_REASON_INTERRUPTION_RECOVERY,
            responsible_department=REASON_DEPARTMENTS[BLOCK_REASON_INTERRUPTION_RECOVERY],
            kernel_actor=True,
        )
        self.assertEqual(blocked.status, STATUS_BLOCKED)
        self.assertEqual(blocked.reason_code, BLOCK_REASON_INTERRUPTION_RECOVERY)

    def test_kernel_actor_block_does_not_require_active_worker(self):
        base_dir = support.make_temp_dir(self)
        identity = support.make_identity_at(base_dir)
        worker = support.make_started_worker(identity)
        manager = PersistenceManager(base_dir)
        registry = support.make_persistent_task_registry(manager, identity)
        task = support.make_running_persistent_task(registry, worker)

        empty_identity = support.make_identity_at(support.make_temp_dir(self))
        restarted = support.make_persistent_task_registry(manager, empty_identity)
        blocked = restarted.block(
            task.task_id,
            reason_code=BLOCK_REASON_IDENTITY_UNAVAILABLE,
            responsible_department=REASON_DEPARTMENTS[BLOCK_REASON_IDENTITY_UNAVAILABLE],
            kernel_actor=True,
        )
        self.assertEqual(blocked.status, STATUS_BLOCKED)
        self.assertEqual(blocked.responsible_department, "hr")


if __name__ == "__main__":
    unittest.main()