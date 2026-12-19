"""检查点、恢复加载、NFR-001 间隔与 kill 后重启、产物零丢失。"""

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.persistence.artifacts import ArtifactCatalog  # noqa: E402
from evilswe.persistence.checkpoint import CheckpointManager  # noqa: E402
from evilswe.persistence.constants import (  # noqa: E402
    CHECKPOINT_INTERVAL_SECONDS,
    SCHEMA_VERSION,
)
from evilswe.persistence.errors import (  # noqa: E402
    REASON_CHECKPOINT_CORRUPT,
    REASON_INVALID_CHECKPOINT_INTERVAL,
    PersistenceError,
)
from evilswe.persistence.manager import PersistenceManager  # noqa: E402
from evilswe.persistence.store import JsonPersistenceStore  # noqa: E402
from evilswe.persistence.task_store import PersistentTaskStore  # noqa: E402
from evilswe.task.model import Task  # noqa: E402

KILL_CHILD_PROGRAM = r"""
import json, os, signal, sys
sys.path.insert(0, sys.argv[1])
from evilswe.persistence.manager import PersistenceManager
from evilswe.task.model import Task

base_dir = sys.argv[2]
mgr = PersistenceManager(base_dir)
task = Task.create(
    title="kill-恢复任务", project="proj-kill", initiator="pm-kill",
    task_id="tsk_" + "2" * 32,
)
task_dict = task.to_dict()
task_dict["status"] = "running"
task_dict["progress"] = {"step": 2}
task_dict["artifact_refs"] = [{"git_sha": "a" * 40, "doc_version": "v1.0"}]
mgr.task_store().save(task_dict)
artifacts = [
    mgr.record_artifact(
        task.task_id, "src/killed.py", "code", "a" * 40, "v1.0"
    ),
    mgr.record_artifact(
        task.task_id, "docs/killed.md", "doc", "b" * 40, "v1.1"
    ),
]
mgr.mark_step(task.task_id, "step-1")
mgr.mark_step(task.task_id, "step-2")
checkpoint = mgr.write_checkpoint(task_dict, now=100.0)
print(json.dumps({
    "task_id": task.task_id,
    "artifact_ids": sorted(a["artifact_id"] for a in artifacts),
    "seq": checkpoint["seq"],
}), flush=True)
os.kill(os.getpid(), signal.SIGKILL)
"""


def make_task(task_id=None, **overrides):
    task = Task.create(
        title="检查点任务", project="proj-1", initiator="pm-1",
        task_id=task_id or ("tsk_" + "3" * 32),
    )
    data = task.to_dict()
    data.update(overrides)
    return data


class CheckpointRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.base_dir = support.make_temp_dir(self)
        self.store = JsonPersistenceStore(self.base_dir)
        self.task = make_task()

    def test_cold_start_without_checkpoint_returns_none(self):
        mgr = PersistenceManager(self.base_dir)
        self.assertIsNone(mgr.load_latest())
        self.assertIsNone(mgr.recover())
        self.assertEqual(mgr.task_store().list_task_ids(), [])

    def test_checkpoint_interval_sequence_within_nfr001(self):
        manager = CheckpointManager(self.store, interval_seconds=60)
        first = manager.maybe_checkpoint(self.task, now=0.0)
        self.assertIsNotNone(first)
        self.assertIsNone(manager.maybe_checkpoint(self.task, now=20.0))
        self.assertIsNone(manager.maybe_checkpoint(self.task, now=40.0))
        second = manager.maybe_checkpoint(self.task, now=60.0)
        self.assertIsNotNone(second)
        self.assertIsNone(manager.maybe_checkpoint(self.task, now=80.0))
        third = manager.maybe_checkpoint(self.task, now=120.0)
        self.assertIsNotNone(third)

        checkpoints = manager.list_checkpoints(self.task["task_id"])
        self.assertEqual([cp["seq"] for cp in checkpoints], [1, 2, 3])
        timestamps = [cp["timestamp"] for cp in checkpoints]
        self.assertEqual(timestamps, [0.0, 60.0, 120.0])
        gaps = [
            timestamps[index] - timestamps[index - 1]
            for index in range(1, len(timestamps))
        ]
        self.assertTrue(gaps)
        for gap in gaps:
            self.assertLessEqual(gap, CHECKPOINT_INTERVAL_SECONDS)
            self.assertLessEqual(gap, 60)
        for cp in checkpoints:
            self.assertLessEqual(cp["interval_seconds"], 60)

    def test_interval_configuration_rejects_out_of_range(self):
        for interval in (0, -1, 61):
            with self.assertRaises(PersistenceError) as ctx:
                CheckpointManager(self.store, interval_seconds=interval)
            self.assertEqual(ctx.exception.reason, REASON_INVALID_CHECKPOINT_INTERVAL)

    def test_recover_restores_latest_checkpoint_and_step_markers(self):
        task_id = self.task["task_id"]
        mgr = PersistenceManager(self.base_dir)
        first_state = dict(self.task, status="running", progress={"step": 1})
        mgr.task_store().save(first_state)
        mgr.mark_step(task_id, "step-1")
        mgr.write_checkpoint(first_state, now=10.0)

        second_state = dict(self.task, status="running", progress={"step": 2})
        mgr.task_store().save(second_state)
        mgr.mark_step(task_id, "step-2")
        mgr.write_checkpoint(second_state, now=70.0)

        # 检查点之后任务库继续前进，模拟未落检查点的运行状态
        later_state = dict(
            self.task, status="completed", progress={"step": 9},
            artifact_refs=[{"git_sha": "c" * 40, "doc_version": "v1.0"}],
        )
        mgr.task_store().save(later_state)

        restarted = PersistenceManager(self.base_dir)
        result = restarted.recover()
        self.assertIsNotNone(result)
        self.assertEqual(result["seq"], 2)
        self.assertEqual(result["task_id"], task_id)
        self.assertEqual(result["task"]["status"], "running")
        self.assertEqual(result["task"]["progress"], {"step": 2})
        self.assertEqual(result["completed_steps"], ["step-1", "step-2"])
        # 任务库被重建到最近检查点状态
        reloaded = restarted.task_store().load(task_id)
        self.assertEqual(reloaded["status"], "running")
        self.assertEqual(reloaded["progress"], {"step": 2})

    def test_recover_restores_completed_steps_into_second_restart_checkpoint(self):
        task_id = self.task["task_id"]
        mgr = PersistenceManager(self.base_dir)
        mgr.task_store().save(self.task)
        mgr.mark_step(task_id, "step-1")
        mgr.mark_step(task_id, "step-2")
        mgr.write_checkpoint(self.task, now=10.0)

        # 第一次重启：恢复最近检查点后继续运行并再写检查点
        first_restart = PersistenceManager(self.base_dir)
        recovered = first_restart.recover(task_id)
        self.assertEqual(recovered["completed_steps"], ["step-1", "step-2"])
        self.assertEqual(
            first_restart.checkpoints.completed_steps(task_id), ["step-1", "step-2"]
        )
        first_restart.mark_step(task_id, "step-3")
        continued = first_restart.write_checkpoint(self.task, now=70.0)
        self.assertEqual(
            continued["completed_steps"], ["step-1", "step-2", "step-3"]
        )

        # 第二次重启：completed_steps 必须保持完整，不能因中间重启被清空
        second_restart = PersistenceManager(self.base_dir)
        recovered_again = second_restart.recover(task_id)
        self.assertEqual(
            recovered_again["completed_steps"], ["step-1", "step-2", "step-3"]
        )
        self.assertEqual(
            second_restart.checkpoints.completed_steps(task_id),
            ["step-1", "step-2", "step-3"],
        )

    def test_checksum_covers_top_level_artifact_refs(self):
        task_id = self.task["task_id"]
        task = make_task(
            artifact_refs=[{"git_sha": "a" * 40, "doc_version": "v1.0"}]
        )
        mgr = PersistenceManager(self.base_dir)
        mgr.task_store().save(task)
        checkpoint = mgr.write_checkpoint(task, now=1.0)
        tampered = dict(
            checkpoint,
            artifact_refs=[{"git_sha": "d" * 40, "doc_version": "v9.9"}],
        )
        self.store.put("checkpoints", checkpoint["checkpoint_id"], tampered)

        restarted = PersistenceManager(self.base_dir)
        with self.assertRaises(PersistenceError) as ctx:
            restarted.load_latest(task_id)
        self.assertEqual(ctx.exception.reason, REASON_CHECKPOINT_CORRUPT)
        with self.assertRaises(PersistenceError):
            restarted.recover(task_id)

    def test_checkpoint_retention_prunes_oldest_per_task(self):
        task_id = self.task["task_id"]
        mgr = CheckpointManager(self.store, max_checkpoints=2)
        mgr.write_checkpoint(self.task, now=1.0)
        mgr.write_checkpoint(self.task, now=2.0)
        mgr.write_checkpoint(self.task, now=3.0)
        checkpoints = mgr.list_checkpoints(task_id)
        self.assertEqual([cp["seq"] for cp in checkpoints], [2, 3])
        self.assertEqual(mgr.load_latest(task_id)["seq"], 3)

        with self.assertRaises(PersistenceError):
            CheckpointManager(self.store, max_checkpoints=0)

    def test_completion_transition_checkpoint_survives_recover(self):
        """完成态迁移触发的检查点：快照含本次新增产物引用，recover 后不丢失。"""
        from evilswe.task.constants import STATUS_COMPLETED  # noqa: E402
        from evilswe.task.registry import TaskRegistry  # noqa: E402

        clock = [1000.0]
        mgr = PersistenceManager(self.base_dir, now_fn=lambda: clock[0])
        identity = support.make_registry(self)
        worker_id = support.make_started_worker(identity)
        registry = TaskRegistry.bootstrap(
            root=self.base_dir,
            store=mgr.task_store(),
            identity_registry=identity,
            event_hook=mgr.on_task_event,
            completion_validator=mgr.validate_completion,
        )
        task = support.make_published_task(
            registry, project="proj-1", title="完成态检查点", initiator="pm-1"
        )
        task_id = task.task_id
        registry.claim(task.task_id, worker_id)
        clock[0] += 60.0  # 间隔到期：complete 的事件钩子写出新检查点

        refs = [{"git_sha": "e" * 40, "doc_version": "v2.0"}]
        registry.complete(task.task_id, worker_id=worker_id, artifact_refs=refs)

        checkpoint = mgr.load_latest(task_id)
        self.assertEqual(checkpoint["task"]["status"], STATUS_COMPLETED)
        self.assertEqual(checkpoint["task"]["artifact_refs"], refs)
        self.assertEqual(checkpoint["artifact_refs"], refs)

        restarted = PersistenceManager(self.base_dir)
        recovered = restarted.recover(task_id)
        self.assertEqual(recovered["task"]["artifact_refs"], refs)
        self.assertEqual(recovered["artifact_refs"], refs)
        self.assertEqual(restarted.task_store().load(task_id)["artifact_refs"], refs)

    def test_checksum_tampered_checkpoint_rejected_without_overwrite(self):
        task_id = self.task["task_id"]
        mgr = PersistenceManager(self.base_dir)
        mgr.task_store().save(self.task)
        mgr.mark_step(task_id, "step-1")
        checkpoint = mgr.write_checkpoint(self.task, now=1.0)
        tampered = dict(checkpoint, completed_steps=["step-1", "forged"])
        self.store.put("checkpoints", checkpoint["checkpoint_id"], tampered)
        before = self.store.get("tasks", task_id)

        restarted = PersistenceManager(self.base_dir)
        with self.assertRaises(PersistenceError) as ctx:
            restarted.load_latest(task_id)
        self.assertEqual(ctx.exception.reason, REASON_CHECKPOINT_CORRUPT)
        with self.assertRaises(PersistenceError) as ctx:
            restarted.recover(task_id)
        self.assertEqual(ctx.exception.reason, REASON_CHECKPOINT_CORRUPT)
        self.assertEqual(restarted.task_store().load(task_id), before)

    def test_half_written_state_file_rejects_checkpoint_load(self):
        task_id = self.task["task_id"]
        mgr = PersistenceManager(self.base_dir)
        mgr.write_checkpoint(self.task, now=1.0)
        with open(self.store.state_path, "r", encoding="utf-8") as fh:
            content = fh.read()
        with open(self.store.state_path, "w", encoding="utf-8") as fh:
            fh.write(content[: len(content) // 2])
        with self.assertRaises(PersistenceError) as ctx:
            mgr.load_latest(task_id)
        self.assertEqual(ctx.exception.reason, REASON_CHECKPOINT_CORRUPT)
        with self.assertRaises(PersistenceError):
            mgr.recover(task_id)

    def test_invalid_checkpoint_shape_rejected(self):
        task_id = self.task["task_id"]
        bad = {
            "schema_version": SCHEMA_VERSION,
            "checkpoint_id": "cp_000000000001",
            "seq": 1,
            "task_id": task_id,
            "at": "2026-12-19T00:00:00+00:00",
            "timestamp": 1.0,
            "interval_seconds": 60,
            "completed_steps": [],
            "task": {"broken": True},
            "artifact_refs": [],
            "checksum": "deadbeef",
        }
        self.store.put("checkpoints", bad["checkpoint_id"], bad)
        with self.assertRaises(PersistenceError) as ctx:
            CheckpointManager(self.store).load_latest(task_id)
        self.assertEqual(ctx.exception.reason, REASON_CHECKPOINT_CORRUPT)

    def test_kill_then_restart_recovers_and_artifacts_loss_rate_zero(self):
        completed = subprocess.run(
            [sys.executable, "-c", KILL_CHILD_PROGRAM, support.SRC, self.base_dir],
            capture_output=True,
            text=True,
            timeout=60,
        )
        # 子进程被 SIGKILL 终止（POSIX 下 returncode=-9）
        self.assertEqual(completed.returncode, -9, completed.stderr)
        before = json.loads(completed.stdout.strip().splitlines()[-1])

        restarted = PersistenceManager(self.base_dir)
        recovered = restarted.recover(before["task_id"])
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered["seq"], before["seq"])
        self.assertEqual(recovered["completed_steps"], ["step-1", "step-2"])
        self.assertEqual(recovered["task"]["status"], "running")
        self.assertEqual(recovered["task"]["progress"], {"step": 2})
        reloaded_task = restarted.task_store().load(before["task_id"])
        self.assertEqual(reloaded_task["status"], "running")

        catalog = restarted.artifacts
        after_ids = sorted(item["artifact_id"] for item in catalog.list())
        self.assertEqual(after_ids, before["artifact_ids"])
        lost = set(before["artifact_ids"]) - set(after_ids)
        loss_rate = len(lost) / float(len(before["artifact_ids"]))
        self.assertEqual(loss_rate, 0.0)
        report = catalog.scan()
        self.assertEqual(report["orphan_count"], 0)
        self.assertEqual(report["total"], len(before["artifact_ids"]))

    def test_persisted_artifacts_survive_new_manager_instance(self):
        mgr = PersistenceManager(self.base_dir)
        first = mgr.record_artifact(
            self.task["task_id"], "a.py", "code", "a" * 40, "v1.0"
        )
        second = mgr.record_artifact(
            self.task["task_id"], "b.md", "doc", "b" * 40, "v1.0"
        )
        restarted = PersistenceManager(self.base_dir)
        ids = sorted(item["artifact_id"] for item in restarted.artifacts.list())
        self.assertEqual(ids, sorted([first["artifact_id"], second["artifact_id"]]))
        self.assertEqual(restarted.artifacts.scan()["orphan_count"], 0)


if __name__ == "__main__":
    unittest.main()