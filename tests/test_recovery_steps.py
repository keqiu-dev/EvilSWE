"""步骤幂等守卫与恢复时间线（K-007 切片 3）：零重复、可重试、RTO 与检查点留证。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.persistence.constants import CHECKPOINT_INTERVAL_SECONDS  # noqa: E402
from evilswe.persistence.manager import PersistenceManager  # noqa: E402
from evilswe.recovery.constants import (  # noqa: E402
    EVENT_RECOVERY_COMPLETED,
    EVENT_STEP_CONFIRMED,
    EVENT_STEP_EXECUTED,
    EVENT_STEP_SKIPPED,
    INTERRUPTION_PROCESS_KILLED,
    RECOVERY_STATUS_BLOCKED,
    RECOVERY_STATUS_RECOVERED,
    RECOVERY_STATUS_RECOVERING,
    RECOVERY_STATUS_SUPERSEDED,
    RTO_BUDGET_SECONDS,
    RECOVERY_STATUS_DETECTED,
    STEP_STATUS_FAILED,
    STEP_STATUS_SUCCEEDED,
)
from evilswe.recovery.errors import (  # noqa: E402
    REASON_CHECKPOINT_CORRUPT,
    REASON_INVALID_STEP_REQUEST,
    RecoveryError,
)
from evilswe.recovery.manager import RecoveryManager  # noqa: E402
from evilswe.recovery.steps import StepGuard  # noqa: E402
from evilswe.recovery.timeline import RecoveryTimeline  # noqa: E402
from evilswe.task.constants import (  # noqa: E402
    BLOCK_REASON_CHECKPOINT_UNAVAILABLE,
    REASON_DEPARTMENTS,
)

SHA_OK = "b" * 40


class StepGuardTest(unittest.TestCase):
    """步骤守卫：已确认步骤跳过、未确认步骤执行并立即固化。"""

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
        self.timeline = RecoveryTimeline(self.manager, now_fn=self.now)
        self.steps = StepGuard(
            self.manager, task_registry=self.registry, timeline=self.timeline,
            now_fn=self.now,
        )
        self.task = support.make_running_persistent_task(self.registry, self.worker_id)
        self.calls = []

    def now(self):
        return self.clock[0]

    # ---- helpers ----

    def mark_completed(self, steps, progress=None, at=1000.0):
        for step in steps:
            self.manager.mark_step(self.task.task_id, step)
        task = self.registry.get(self.task.task_id)
        if progress is not None:
            task.progress = progress
        task_dict = task.to_dict()
        self.manager.task_store().save(task_dict)
        self.clock[0] = at
        return self.manager.write_checkpoint(task_dict, now=at)

    def recording_action(self, value="ok", fail_times=0):
        state = {"left": fail_times}

        def action():
            if state["left"] > 0:
                state["left"] -= 1
                raise RuntimeError("动作失败（可重试）")
            self.calls.append(value)
            return value

        return action

    def interrupt_and_recover(self, interrupted_at=1000.0, detected_at=1005.0, recover_at=1010.0):
        self.detector.record_heartbeat(
            self.task.task_id, instance_id="inst-1", worker_id=self.worker_id, at=1000.0
        )
        self.clock[0] = detected_at
        self.detector.report_interruption(
            self.task.task_id,
            reason_code=INTERRUPTION_PROCESS_KILLED,
            detected_at=detected_at,
            interrupted_at=interrupted_at,
        )
        manager = PersistenceManager(self.base_dir, now_fn=self.now)
        identity = support.make_identity_at(self.base_dir)
        registry = support.make_persistent_task_registry(manager, identity)
        recovery = RecoveryManager(
            manager, task_registry=registry, identity_registry=identity, now_fn=self.now
        )
        self.clock[0] = recover_at
        result = recovery.recover(self.task.task_id)
        self.assertTrue(result["recovered"], result)
        return manager, registry, recovery

    def events(self, kind, task_id=None):
        return [
            item
            for item in self.manager.work_records.list(task_id or self.task.task_id)
            if item["kind"] == kind
        ]

    # ---- 零重复 ----

    def test_confirmed_step_is_skipped_without_calling_action(self):
        self.mark_completed(["step-1"])
        action = self.recording_action("should-not-run")

        result = self.steps.run_step(self.task.task_id, "step-1", action)

        self.assertFalse(result["executed"], result)
        self.assertTrue(result["skipped"])
        self.assertEqual(self.calls, [])
        self.assertEqual(len(self.events(EVENT_STEP_SKIPPED)), 1)
        skipped = self.events(EVENT_STEP_SKIPPED)[0]["payload"]
        self.assertEqual(skipped["step_id"], "step-1")
        self.assertTrue(skipped["covered_by"])
        self.assertEqual(self.steps.duplicate_executions(self.task.task_id), 0)

    def test_new_step_executes_and_immediately_writes_checkpoint(self):
        self.mark_completed(["step-1"], at=1000.0)
        self.clock[0] = 1030.0

        result = self.steps.run_step(self.task.task_id, "step-2", self.recording_action())

        self.assertTrue(result["executed"])
        self.assertTrue(result["confirmed"])
        self.assertEqual(self.calls, ["ok"])
        self.assertIn("step-2", self.steps.completed_steps(self.task.task_id))
        checkpoint = self.manager.load_latest(self.task.task_id)
        self.assertIn("step-2", checkpoint["completed_steps"])
        self.assertEqual(checkpoint["timestamp"], 1030.0)
        self.assertEqual(result["checkpoint_id"], checkpoint["checkpoint_id"])
        confirmed = self.events(EVENT_STEP_CONFIRMED)
        self.assertEqual(len(confirmed), 1)
        self.assertEqual(confirmed[0]["payload"]["checkpoint_id"], checkpoint["checkpoint_id"])
        self.assertEqual(self.steps.duplicate_executions(self.task.task_id), 0)

    def test_slow_action_uses_completion_time_for_checkpoint(self):
        self.mark_completed(["step-1"], at=1000.0)
        self.clock[0] = 1030.0

        def slow_action():
            self.calls.append("slow")
            self.clock[0] = 1150.0
            return "slow"

        result = self.steps.run_step(self.task.task_id, "step-2", slow_action)

        self.assertTrue(result["executed"])
        self.assertTrue(result["confirmed"])
        checkpoint = self.manager.load_latest(self.task.task_id)
        # 检查点时间戳 = action 完成后的确认时间，覆盖 action 耗时（1150 而非 1030）
        self.assertEqual(checkpoint["timestamp"], 1150.0)
        self.assertEqual(result["at"], 1150.0)
        confirmed = self.events(EVENT_STEP_CONFIRMED)
        self.assertEqual(confirmed[-1]["payload"]["at"], 1150.0)

    def test_action_failure_is_not_confirmed_and_retry_succeeds(self):
        self.mark_completed(["step-1"], at=1000.0)
        self.clock[0] = 1010.0
        before = self.manager.load_latest(self.task.task_id)

        with self.assertRaises(RuntimeError):
            self.steps.run_step(
                self.task.task_id, "step-2", self.recording_action(fail_times=1)
            )
        self.assertNotIn("step-2", self.steps.completed_steps(self.task.task_id))
        self.assertEqual(
            self.manager.load_latest(self.task.task_id)["checkpoint_id"],
            before["checkpoint_id"],
        )
        failed = self.events(EVENT_STEP_EXECUTED)
        self.assertEqual(failed[-1]["payload"]["status"], STEP_STATUS_FAILED)
        self.assertEqual(self.steps.duplicate_executions(self.task.task_id), 0)

        self.clock[0] = 1020.0
        result = self.steps.run_step(self.task.task_id, "step-2", self.recording_action())
        self.assertTrue(result["confirmed"])
        self.assertEqual(self.calls, ["ok"])
        self.assertEqual(self.steps.duplicate_executions(self.task.task_id), 0)

    def test_recovered_task_skips_already_confirmed_steps(self):
        self.mark_completed(["step-1", "step-2"], progress={"step": 2}, at=1000.0)
        manager, registry, recovery = self.interrupt_and_recover()
        steps = StepGuard(
            manager, task_registry=registry, timeline=RecoveryTimeline(manager),
            now_fn=self.now,
        )

        for step in ("step-1", "step-2"):
            result = steps.run_step(self.task.task_id, step, self.recording_action(step))
            self.assertFalse(result["executed"], result)
        self.assertEqual(self.calls, [])
        self.assertEqual(steps.duplicate_executions(self.task.task_id), 0)

        self.clock[0] = 1040.0
        done = steps.run_step(self.task.task_id, "step-3", self.recording_action("step-3"))
        self.assertTrue(done["confirmed"])
        self.assertEqual(self.calls, ["step-3"])
        self.assertEqual(steps.duplicate_executions(self.task.task_id), 0)

    def test_duplicate_execution_counter_detects_repeated_success(self):
        self.manager.record_work(
            self.task.task_id, EVENT_STEP_EXECUTED,
            payload={"step_id": "step-1", "status": STEP_STATUS_SUCCEEDED},
        )
        self.manager.record_work(
            self.task.task_id, EVENT_STEP_EXECUTED,
            payload={"step_id": "step-1", "status": STEP_STATUS_SUCCEEDED},
        )
        self.assertEqual(self.steps.duplicate_executions(self.task.task_id), 1)

    def test_corrupt_checkpoint_refuses_to_execute_step(self):
        checkpoint = self.mark_completed(["step-1"], at=1000.0)
        self.manager.store.put(
            "checkpoints", checkpoint["checkpoint_id"],
            dict(checkpoint, completed_steps=["step-1", "injected"]),
        )
        with self.assertRaises(RecoveryError) as ctx:
            self.steps.run_step(self.task.task_id, "step-2", self.recording_action())
        self.assertEqual(ctx.exception.reason, REASON_CHECKPOINT_CORRUPT)
        self.assertEqual(self.calls, [])

    def test_invalid_step_request_is_rejected(self):
        with self.assertRaises(RecoveryError) as ctx:
            self.steps.run_step(self.task.task_id, "", self.recording_action())
        self.assertEqual(ctx.exception.reason, REASON_INVALID_STEP_REQUEST)
        with self.assertRaises(RecoveryError) as ctx:
            self.steps.run_step(self.task.task_id, "step-1", None)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_STEP_REQUEST)


class RecoveryTimelineTest(unittest.TestCase):
    """时间线：episode 聚合、RTO、检查点序列与阻塞留证。"""

    def setUp(self):
        self.base_dir = support.make_temp_dir(self)
        self.clock = [1000.0]
        self.identity = support.make_identity_at(self.base_dir)
        self.worker_id = support.make_started_worker(self.identity)
        self.manager = PersistenceManager(self.base_dir, now_fn=self.now)
        self.registry = support.make_persistent_task_registry(self.manager, self.identity)
        self.timeline = RecoveryTimeline(self.manager, now_fn=self.now)
        self.steps = StepGuard(
            self.manager, task_registry=self.registry, timeline=self.timeline,
            now_fn=self.now,
        )
        self.task = support.make_running_persistent_task(self.registry, self.worker_id)

    def now(self):
        return self.clock[0]

    def restart_recovery(self):
        manager = PersistenceManager(self.base_dir, now_fn=self.now)
        identity = support.make_identity_at(self.base_dir)
        registry = support.make_persistent_task_registry(manager, identity)
        recovery = RecoveryManager(
            manager, task_registry=registry, identity_registry=identity, now_fn=self.now
        )
        return manager, registry, recovery

    def checkpoint_with(self, steps, at):
        for step in steps:
            self.manager.mark_step(self.task.task_id, step)
        task_dict = self.registry.get(self.task.task_id).to_dict()
        self.manager.task_store().save(task_dict)
        self.clock[0] = at
        return self.manager.write_checkpoint(task_dict, now=at)

    def interrupt(self, interrupted_at, detected_at, reason=INTERRUPTION_PROCESS_KILLED):
        self.clock[0] = detected_at
        return self.manager.record_work(
            self.task.task_id,
            "interruption_detected",
            payload={
                "task_id": self.task.task_id,
                "reason_code": reason,
                "instance_id": "inst-1",
                "worker_id": self.worker_id,
                "interrupted_at": interrupted_at,
                "detected_at": detected_at,
                "heartbeat_at": interrupted_at,
                "status_before": "running",
            },
        )

    def test_first_confirmed_step_closes_episode_and_computes_rto(self):
        self.checkpoint_with(["step-1"], at=1000.0)
        self.interrupt(interrupted_at=1000.0, detected_at=1005.0)
        manager, registry, recovery = self.restart_recovery()
        self.clock[0] = 1010.0
        self.assertTrue(recovery.recover(self.task.task_id)["recovered"])

        timeline = RecoveryTimeline(manager, now_fn=self.now)
        steps = StepGuard(manager, task_registry=registry, timeline=timeline,
                          now_fn=self.now)
        open_episodes = timeline.episodes(self.task.task_id)
        self.assertEqual(len(open_episodes), 1)
        self.assertEqual(open_episodes[0]["recovery_status"], RECOVERY_STATUS_RECOVERING)

        self.clock[0] = 1030.0
        steps.run_step(self.task.task_id, "step-2", lambda: "done")

        episodes = timeline.episodes(self.task.task_id)
        self.assertEqual(len(episodes), 1)
        episode = episodes[0]
        self.assertEqual(episode["recovery_status"], RECOVERY_STATUS_RECOVERED)
        self.assertEqual(episode["interruption_reason_code"], INTERRUPTION_PROCESS_KILLED)
        self.assertEqual(episode["interrupted_at"], 1000.0)
        self.assertEqual(episode["detected_at"], 1005.0)
        self.assertEqual(episode["detection_delay_seconds"], 5.0)
        self.assertEqual(episode["recovery_started_at"], 1010.0)
        self.assertEqual(episode["first_step_at"], 1030.0)
        self.assertEqual(episode["rto_seconds"], 30.0)
        self.assertLessEqual(episode["rto_seconds"], RTO_BUDGET_SECONDS)

        completed = [
            item for item in manager.work_records.list(self.task.task_id)
            if item["kind"] == EVENT_RECOVERY_COMPLETED
        ]
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0]["payload"]["rto_seconds"], 30.0)

    def test_re_interruption_during_recovery_gets_new_started_and_rto(self):
        self.checkpoint_with(["step-1"], at=1000.0)
        self.interrupt(interrupted_at=1000.0, detected_at=1005.0)
        manager, registry, recovery = self.restart_recovery()
        self.clock[0] = 1010.0
        self.assertTrue(recovery.recover(self.task.task_id)["recovered"])

        # 恢复尚未收口（首个确认步骤之前）时再次中断：第 2 个 episode 必须
        # 重新写 recovery_started，而不是复用第 1 条 started。
        self.interrupt(interrupted_at=1020.0, detected_at=1025.0)
        manager2, registry2, recovery2 = self.restart_recovery()
        self.clock[0] = 1030.0
        self.assertTrue(recovery2.recover(self.task.task_id)["recovered"])

        timeline = RecoveryTimeline(manager2, now_fn=self.now)
        episodes = timeline.episodes(self.task.task_id)
        self.assertEqual(len(episodes), 2, episodes)
        self.assertEqual(episodes[0]["recovery_started_at"], 1010.0)
        self.assertEqual(episodes[1]["recovery_started_at"], 1030.0)

        steps = StepGuard(manager2, task_registry=registry2, timeline=timeline,
                          now_fn=self.now)
        self.clock[0] = 1050.0
        steps.run_step(self.task.task_id, "step-2", lambda: "ok")

        episodes = timeline.episodes(self.task.task_id)
        self.assertEqual(episodes[1]["recovery_status"], RECOVERY_STATUS_RECOVERED)
        self.assertEqual(episodes[1]["interrupted_at"], 1020.0)
        self.assertEqual(episodes[1]["first_step_at"], 1050.0)
        self.assertEqual(episodes[1]["rto_seconds"], 30.0)

    def test_superseded_episode_does_not_remain_recovering(self):
        self.checkpoint_with(["step-1"], at=1000.0)
        self.interrupt(interrupted_at=1000.0, detected_at=1005.0)
        manager, registry, recovery = self.restart_recovery()
        self.clock[0] = 1010.0
        self.assertTrue(recovery.recover(self.task.task_id)["recovered"])

        # 恢复未收口时再次中断：被覆盖的旧 episode 必须收口为 superseded，
        # 不能永久停留在 recovering。
        self.interrupt(interrupted_at=1020.0, detected_at=1025.0)
        manager2, _, _ = self.restart_recovery()
        timeline = RecoveryTimeline(manager2, now_fn=self.now)
        episodes = timeline.episodes(self.task.task_id)

        self.assertEqual(len(episodes), 2, episodes)
        self.assertEqual(episodes[0]["recovery_status"], RECOVERY_STATUS_SUPERSEDED)
        self.assertNotEqual(
            episodes[0]["recovery_status"], RECOVERY_STATUS_RECOVERING
        )
        self.assertEqual(episodes[1]["recovery_status"], RECOVERY_STATUS_DETECTED)

    def test_rto_includes_action_duration_via_completion_time(self):
        self.checkpoint_with(["step-1"], at=1000.0)
        self.interrupt(interrupted_at=1000.0, detected_at=1005.0)
        manager, registry, recovery = self.restart_recovery()
        self.clock[0] = 1010.0
        self.assertTrue(recovery.recover(self.task.task_id)["recovered"])
        timeline = RecoveryTimeline(manager, now_fn=self.now)
        steps = StepGuard(manager, task_registry=registry, timeline=timeline,
                          now_fn=self.now)

        def slow_action():
            self.clock[0] = 1150.0
            return "done"

        self.clock[0] = 1030.0
        steps.run_step(self.task.task_id, "step-2", slow_action)

        episode = timeline.episodes(self.task.task_id)[0]
        # RTO = 确认时间(1150) - 中断时间(1000) = 150 s，而非仅 30 s
        self.assertEqual(episode["first_step_at"], 1150.0)
        self.assertEqual(episode["rto_seconds"], 150.0)

    def test_two_episodes_have_independent_rto_and_statistics(self):
        self.checkpoint_with(["step-1"], at=1000.0)
        self.interrupt(interrupted_at=1000.0, detected_at=1005.0)
        manager, registry, recovery = self.restart_recovery()
        self.clock[0] = 1010.0
        recovery.recover(self.task.task_id)
        timeline = RecoveryTimeline(manager, now_fn=self.now)
        steps = StepGuard(manager, task_registry=registry, timeline=timeline,
                          now_fn=self.now)
        self.clock[0] = 1030.0
        steps.run_step(self.task.task_id, "step-2", lambda: "ok")

        # 第二次中断：同一任务再次被杀
        self.interrupt(interrupted_at=2000.0, detected_at=2005.0)
        manager2, registry2, recovery2 = self.restart_recovery()
        self.clock[0] = 2010.0
        recovery2.recover(self.task.task_id)
        timeline2 = RecoveryTimeline(manager2, now_fn=self.now)
        steps2 = StepGuard(manager2, task_registry=registry2, timeline=timeline2,
                           now_fn=self.now)
        self.clock[0] = 2025.0
        steps2.run_step(self.task.task_id, "step-3", lambda: "ok")

        episodes = timeline2.episodes(self.task.task_id)
        self.assertEqual(len(episodes), 2, episodes)
        self.assertEqual([item["rto_seconds"] for item in episodes], [30.0, 25.0])
        report = timeline2.timeline(self.task.task_id)
        self.assertEqual(report["worst_rto"], 30.0)
        self.assertEqual(report["median_rto"], 27.5)
        self.assertEqual(len(report["episodes"]), 2)
        # 检查点间隔：模拟时钟跨越中断停机期的那一段不计入（在线运行的间隔见
        # test_timeline_reports_checkpoint_sequence_and_intervals 与 kill 注入用例）
        online_gaps = [
            gap
            for gap in report["checkpoint_intervals"]
            if gap <= CHECKPOINT_INTERVAL_SECONDS
        ]
        self.assertTrue(online_gaps)
        self.assertEqual(report["checkpoint_interval_limit"], CHECKPOINT_INTERVAL_SECONDS)

    def test_timeline_reports_checkpoint_sequence_and_intervals(self):
        self.checkpoint_with(["step-1"], at=1000.0)
        self.checkpoint_with(["step-2"], at=1030.0)
        self.checkpoint_with(["step-3"], at=1090.0)

        report = self.timeline.timeline(self.task.task_id)

        timestamps = report["checkpoint_timestamps"]
        self.assertGreaterEqual(len(timestamps), 3)
        self.assertEqual(timestamps, sorted(timestamps))
        intervals = report["checkpoint_intervals"]
        self.assertEqual(len(intervals), len(timestamps) - 1)
        for gap in intervals:
            self.assertLessEqual(gap, CHECKPOINT_INTERVAL_SECONDS)
        self.assertLessEqual(report["max_checkpoint_gap"], CHECKPOINT_INTERVAL_SECONDS)
        self.assertEqual(report["checkpoint_interval_limit"], CHECKPOINT_INTERVAL_SECONDS)
        self.assertIsNone(report["checkpoint_error"])
        self.assertEqual(report["duplicate_step_executions"], 0)

    def test_timeline_completed_steps_survive_restart_via_checkpoint(self):
        self.checkpoint_with(["step-1", "step-2"], at=1000.0)

        # 模拟进程重启：内存步骤标记为空，只剩检查点里的已完成步骤
        manager, registry, _ = self.restart_recovery()
        timeline = RecoveryTimeline(manager, now_fn=self.now)
        report = timeline.timeline(self.task.task_id)

        self.assertIn("step-1", report["completed_steps"])
        self.assertIn("step-2", report["completed_steps"])
        steps = StepGuard(manager, task_registry=registry, timeline=timeline,
                          now_fn=self.now)
        self.assertEqual(
            steps.completed_steps(self.task.task_id), report["completed_steps"]
        )

    def test_blocked_episode_is_visible_with_reason_and_department(self):
        # 无检查点 → 恢复阻塞
        for checkpoint in self.manager.list_checkpoints():
            self.manager.store.delete("checkpoints", checkpoint["checkpoint_id"])
        self.interrupt(interrupted_at=1000.0, detected_at=1005.0)
        manager, registry, recovery = self.restart_recovery()
        self.clock[0] = 1010.0
        result = recovery.recover(self.task.task_id)
        self.assertEqual(result["status"], RECOVERY_STATUS_BLOCKED)

        timeline = RecoveryTimeline(manager, now_fn=self.now)
        episodes = timeline.episodes(self.task.task_id)
        self.assertEqual(len(episodes), 1)
        episode = episodes[0]
        self.assertEqual(episode["recovery_status"], RECOVERY_STATUS_BLOCKED)
        self.assertEqual(episode["blocked"]["reason_code"], BLOCK_REASON_CHECKPOINT_UNAVAILABLE)
        self.assertEqual(
            episode["blocked"]["responsible_department"],
            REASON_DEPARTMENTS[BLOCK_REASON_CHECKPOINT_UNAVAILABLE],
        )

    def test_timeline_survives_corrupt_checkpoint_with_error_field(self):
        checkpoint = self.checkpoint_with(["step-1"], at=1000.0)
        self.manager.store.put(
            "checkpoints", checkpoint["checkpoint_id"],
            dict(checkpoint, completed_steps=["injected"]),
        )
        report = self.timeline.timeline(self.task.task_id)
        self.assertTrue(report["checkpoint_error"])
        self.assertEqual(report["checkpoint_timestamps"], [])

    def test_recovery_events_include_steps_and_interruptions(self):
        self.checkpoint_with(["step-1"], at=1000.0)
        self.interrupt(interrupted_at=1000.0, detected_at=1005.0)
        manager, registry, recovery = self.restart_recovery()
        self.clock[0] = 1010.0
        recovery.recover(self.task.task_id)
        timeline = RecoveryTimeline(manager, now_fn=self.now)
        steps = StepGuard(manager, task_registry=registry, timeline=timeline,
                          now_fn=self.now)
        self.clock[0] = 1030.0
        steps.run_step(self.task.task_id, "step-2", lambda: "ok")

        kinds = [item["kind"] for item in timeline.recovery_events(self.task.task_id)]
        self.assertIn("interruption_detected", kinds)
        self.assertIn("recovery_started", kinds)
        self.assertIn("step_executed", kinds)
        self.assertIn("step_confirmed", kinds)
        self.assertIn("recovery_completed", kinds)


if __name__ == "__main__":
    unittest.main()