"""kill -9 注入回归（M1 出口判据 ④ / AC-08 任务级）：10 次注入全部恢复且零重复。

每次迭代：父进程准备身份 + running 任务 → 子进程执行步骤并用 `SIGKILL` 自杀
（`returncode == -9`，等价于进程被 kill -9）→ 父进程作为内核监督者上报
`process_killed`、从最近检查点恢复、沿用原 `task_id` 续跑剩余步骤 → 统计 RTO、
检查点间隔与已确认步骤重复次数。
"""

import json
import os
import statistics
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.persistence.constants import CHECKPOINT_INTERVAL_SECONDS  # noqa: E402
from evilswe.persistence.manager import PersistenceManager  # noqa: E402
from evilswe.recovery.constants import (  # noqa: E402
    EVENT_INTERRUPTION_DETECTED,
    EVENT_RECOVERY_COMPLETED,
    EVENT_STEP_SKIPPED,
    INTERRUPTION_PROCESS_KILLED,
    NFR009_VISIBLE_DELAY_SECONDS,
    RECOVERY_STATUS_RECOVERED,
    RTO_BUDGET_SECONDS,
)
from evilswe.recovery.detector import InterruptionDetector  # noqa: E402
from evilswe.recovery.manager import RecoveryManager  # noqa: E402
from evilswe.recovery.steps import StepGuard  # noqa: E402
from evilswe.recovery.timeline import RecoveryTimeline  # noqa: E402
from evilswe.task.constants import STATUS_COMPLETED, STATUS_RUNNING  # noqa: E402

IDENTITY_CONFIG = os.path.join(support.ROOT, "config", "identity-attributes.json")
INJECTION_ROUNDS = 10
TOTAL_STEPS = 5
KILL_AFTER_STEPS = 3
SHA_OK = "f" * 40

KILL_CHILD_PROGRAM = r"""
import json
import os
import signal
import sys

src, base_dir, task_id, kill_after, config_path = (
    sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5]
)
sys.path.insert(0, src)

from evilswe.identity.catalog import AttributeCatalog
from evilswe.identity.registry import IdentityRegistry
from evilswe.identity.store import JsonFileStore
from evilswe.persistence.manager import PersistenceManager
from evilswe.recovery.detector import InterruptionDetector
from evilswe.recovery.steps import StepGuard
from evilswe.recovery.timeline import RecoveryTimeline
from evilswe.task.registry import TaskRegistry

identity = IdentityRegistry(
    store=JsonFileStore(os.path.join(base_dir, "identity")),
    catalog=AttributeCatalog.load(config_path),
)
manager = PersistenceManager(base_dir)
registry = TaskRegistry(
    root=base_dir,
    store=manager.task_store(),
    identity_registry=identity,
    event_hook=manager.on_task_event,
    completion_validator=manager.validate_completion,
)
task = registry.get(task_id)
worker_id = task.assignee
detector = InterruptionDetector(manager, task_registry=registry, now_fn=None)
steps = StepGuard(
    manager, task_registry=registry, timeline=RecoveryTimeline(manager), now_fn=None
)
instance_id = "inst-" + str(os.getpid())

executed = []
for index in range(1, kill_after + 1):
    step_id = "step-%d" % index
    detector.record_heartbeat(task_id, instance_id=instance_id, worker_id=worker_id)
    registry.report_status(
        task_id, worker_id, status=None, progress={"step": index - 1},
        detail="executing step-%d" % index,
    )
    result = steps.run_step(task_id, step_id, lambda index=index: "done-%d" % index)
    executed.append(step_id)
    if not result["confirmed"]:
        print(json.dumps({"error": "step not confirmed"}), flush=True)
        sys.exit(3)

print(json.dumps({
    "task_id": task_id,
    "instance_id": instance_id,
    "executed": executed,
    "worker_id": worker_id,
}), flush=True)
# 等价于进程被 kill -9：不在任何收尾路径上退出
os.kill(os.getpid(), signal.SIGKILL)
"""


class KillInjectionRecoveryTest(unittest.TestCase):
    """kill -9 注入 10 次：全部恢复、RTO 满足 NFR-001、零重复。"""

    def prepare(self):
        base_dir = support.make_temp_dir(self)
        identity = support.make_identity_at(base_dir)
        worker_id = support.make_started_worker(identity)
        manager = PersistenceManager(base_dir)
        registry = support.make_persistent_task_registry(manager, identity)
        task = support.make_running_persistent_task(registry, worker_id, title="kill-注入任务")
        return base_dir, worker_id, task.task_id

    def run_child(self, base_dir, task_id):
        completed = subprocess.run(
            [
                sys.executable, "-c", KILL_CHILD_PROGRAM, support.SRC, base_dir,
                task_id, str(KILL_AFTER_STEPS), IDENTITY_CONFIG,
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(completed.returncode, -9, completed.stderr[-2000:])
        report = json.loads(completed.stdout.strip().splitlines()[-1])
        self.assertEqual(report["task_id"], task_id)
        self.assertEqual(report["executed"], ["step-%d" % i for i in range(1, KILL_AFTER_STEPS + 1)])
        return report

    def recover_and_continue(self, base_dir, task_id, worker_id):
        manager = PersistenceManager(base_dir)
        identity = support.make_identity_at(base_dir)
        registry = support.make_persistent_task_registry(manager, identity)
        detector = InterruptionDetector(manager, task_registry=registry)
        recovery = RecoveryManager(
            manager, task_registry=registry, identity_registry=identity,
            detector=detector,
        )
        timeline = RecoveryTimeline(manager)
        steps = StepGuard(manager, task_registry=registry, timeline=timeline)

        interruption = detector.report_interruption(
            task_id, reason_code=INTERRUPTION_PROCESS_KILLED
        )
        self.assertIsNotNone(interruption, "中断事件未落库")
        detected = registry.get(task_id)
        self.assertEqual(detected.status, STATUS_RUNNING)

        result = recovery.recover(task_id)
        self.assertTrue(result["recovered"], result)
        context = result["context"]
        self.assertEqual(context["task_id"], task_id)
        confirmed_before = {
            step for step in context["completed_steps"] if step.startswith("step-")
        }
        self.assertEqual(
            confirmed_before,
            {"step-%d" % index for index in range(1, KILL_AFTER_STEPS + 1)},
        )

        calls = []

        def make_action(step_id):
            def action():
                calls.append(step_id)
                return step_id

            return action

        skipped = []
        for index in range(1, TOTAL_STEPS + 1):
            step_id = "step-%d" % index
            outcome = steps.run_step(task_id, step_id, make_action(step_id))
            if outcome["skipped"]:
                skipped.append(step_id)
        # 已确认步骤全部跳过，action 只对未确认步骤执行（零重复）
        self.assertEqual(skipped, ["step-%d" % i for i in range(1, KILL_AFTER_STEPS + 1)])
        self.assertEqual(
            calls, ["step-%d" % i for i in range(KILL_AFTER_STEPS + 1, TOTAL_STEPS + 1)]
        )
        self.assertEqual(steps.duplicate_executions(task_id), 0)

        done = registry.complete(
            task_id, worker_id=worker_id,
            artifact_refs=[{"git_sha": SHA_OK, "doc_version": "v1.0"}],
        )
        self.assertEqual(done.status, STATUS_COMPLETED)

        report = timeline.timeline(task_id)
        self.assertEqual(report["recovery_status"], RECOVERY_STATUS_RECOVERED)
        self.assertEqual(len(report["episodes"]), 1)
        episode = report["episodes"][0]
        self.assertEqual(episode["interruption_reason_code"], INTERRUPTION_PROCESS_KILLED)
        self.assertIsNotNone(episode["rto_seconds"])
        self.assertLessEqual(episode["detection_delay_seconds"], NFR009_VISIBLE_DELAY_SECONDS)
        self.assertLessEqual(report["max_checkpoint_gap"], CHECKPOINT_INTERVAL_SECONDS)
        self.assertEqual(report["duplicate_step_executions"], 0)

        events = [item["kind"] for item in timeline.recovery_events(task_id)]
        self.assertIn(EVENT_INTERRUPTION_DETECTED, events)
        self.assertIn(EVENT_STEP_SKIPPED, events)
        self.assertIn(EVENT_RECOVERY_COMPLETED, events)

        # 终态任务不重复恢复
        again = recovery.recover(task_id)
        self.assertFalse(again["recovered"])
        self.assertEqual(again["reason"], "terminal_state")

        return {
            "rto_seconds": episode["rto_seconds"],
            "detection_delay_seconds": episode["detection_delay_seconds"],
            "max_checkpoint_gap": report["max_checkpoint_gap"],
            "duplicate_executions": report["duplicate_step_executions"],
            "skipped": skipped,
            "executed": calls,
            "checkpoint_timestamps": report["checkpoint_timestamps"],
            "checkpoint_intervals": report["checkpoint_intervals"],
            "events": events,
        }

    def test_ten_kill_injections_all_recover_within_rto_and_zero_duplicates(self):
        samples = []
        for round_index in range(INJECTION_ROUNDS):
            with self.subTest(round=round_index + 1):
                base_dir, worker_id, task_id = self.prepare()
                self.run_child(base_dir, task_id)
                samples.append(self.recover_and_continue(base_dir, task_id, worker_id))

        self.assertEqual(len(samples), INJECTION_ROUNDS)
        rtos = [sample["rto_seconds"] for sample in samples]
        worst = max(rtos)
        median = statistics.median(rtos)
        self.assertLessEqual(worst, RTO_BUDGET_SECONDS, "最差 RTO 超线：%s" % worst)
        self.assertLessEqual(median, RTO_BUDGET_SECONDS, "中位 RTO 超线：%s" % median)
        for sample in samples:
            self.assertLessEqual(
                sample["max_checkpoint_gap"], CHECKPOINT_INTERVAL_SECONDS
            )
            self.assertEqual(sample["duplicate_executions"], 0)
            self.assertLessEqual(
                sample["detection_delay_seconds"], NFR009_VISIBLE_DELAY_SECONDS
            )
        print(
            "\nkill 注入统计：%d/%d 恢复；最差 RTO=%.3fs，中位 RTO=%.3fs；最大检查点间隔=%.3fs；重复计数 %d"
            % (
                len(samples), INJECTION_ROUNDS, worst, median,
                max(sample["max_checkpoint_gap"] for sample in samples),
                sum(sample["duplicate_executions"] for sample in samples),
            )
        )


if __name__ == "__main__":
    unittest.main()