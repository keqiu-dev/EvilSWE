"""任务七态状态机与基础生命周期 API（切片 1）。

覆盖：全生命周期可查、非法迁移、未知 ID、身份不存在/未启动认领、重复完成回报、
pause/resume 基础语义。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.identity.constants import (  # noqa: E402
    STATUS_PAUSED as WORKER_PAUSED,
    STATUS_RESUMED,
    STATUS_STARTED,
)
from evilswe.task.constants import (  # noqa: E402
    STATUS_BLOCKED,
    STATUS_COMPLETED,
    STATUS_CREATED,
    STATUS_FAILED,
    STATUS_PAUSED,
    STATUS_PENDING_CLAIM,
    STATUS_RUNNING,
    TERMINAL_STATES,
)
from evilswe.task.errors import (  # noqa: E402
    REASON_DUPLICATE_COMPLETION,
    REASON_IDENTITY_NOT_ACTIVE,
    REASON_ILLEGAL_TRANSITION,
    REASON_INVALID_WORKER_ID,
    REASON_TASK_NOT_FOUND,
    REASON_TERMINAL_STATE,
    REASON_WORKER_MISMATCH,
    REASON_WORKER_NOT_FOUND,
    TaskError,
)
from evilswe.task.lifecycle import TASK_TRANSITION_TABLE, TaskLifecycle  # noqa: E402


class TaskLifecycleTestBase(unittest.TestCase):
    def setUp(self):
        self.identity = support.make_registry(self)
        self.registry = support.make_task_registry(self, identity_registry=self.identity)
        self.worker_id = support.make_started_worker(self.identity)

    def published(self, project="proj-1", title="任务", **kwargs):
        return support.make_published_task(
            self.registry, project=project, title=title, initiator="pm-1", **kwargs
        )

    def running(self, project="proj-1", title="任务"):
        task = self.published(project=project, title=title)
        return self.registry.claim(task.task_id, self.worker_id)

    def assert_reason(self, reason, fn, *args, **kwargs):
        with self.assertRaises(TaskError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.reason, reason, str(ctx.exception))
        return ctx.exception


class FullLifecycleTest(TaskLifecycleTestBase):
    def test_single_task_full_lifecycle_history(self):
        created = self.registry.create(title="全生命周期", project="proj-1", initiator="pm-1")
        self.assertEqual(created.status, STATUS_CREATED)
        published = self.registry.publish(created.task_id)
        self.assertEqual(published.status, STATUS_PENDING_CLAIM)
        running = self.registry.claim(created.task_id, self.worker_id)
        self.assertEqual(running.status, STATUS_RUNNING)
        self.assertEqual(running.assignee, self.worker_id)
        done = self.registry.complete(
            created.task_id,
            worker_id=self.worker_id,
            artifact_refs=[{"git_sha": "b" * 40, "doc_version": "v1"}],
        )
        self.assertEqual(done.status, STATUS_COMPLETED)
        self.assertEqual(done.artifact_refs, [{"git_sha": "b" * 40, "doc_version": "v1"}])

        history = self.registry.history(created.task_id)
        self.assertEqual(
            [entry["to"] for entry in history],
            [STATUS_CREATED, STATUS_PENDING_CLAIM, STATUS_RUNNING, STATUS_COMPLETED],
        )
        self.assertEqual(
            [entry["from"] for entry in history],
            [None, STATUS_CREATED, STATUS_PENDING_CLAIM, STATUS_RUNNING],
        )
        for entry in history:
            self.assertIn("at", entry)
            self.assertTrue(entry["at"])
            self.assertIn("actor", entry)
            self.assertTrue(entry["actor"])
            self.assertIn("reason", entry)
        self.assertEqual(history[2]["worker_id"], self.worker_id)
        # get 与 list 可查
        self.assertEqual(self.registry.get(created.task_id).status, STATUS_COMPLETED)
        self.assertEqual([t.task_id for t in self.registry.list()], [created.task_id])
        self.assertEqual([t.task_id for t in self.registry.list(status=STATUS_COMPLETED)], [created.task_id])
        self.assertEqual(self.registry.list(project="other"), [])

    def test_transition_table_declares_expected_edges(self):
        required = {
            (STATUS_CREATED, STATUS_PENDING_CLAIM),
            (STATUS_PENDING_CLAIM, STATUS_RUNNING),
            (STATUS_RUNNING, STATUS_PAUSED),
            (STATUS_PAUSED, STATUS_RUNNING),
            (STATUS_RUNNING, STATUS_BLOCKED),
            (STATUS_BLOCKED, STATUS_RUNNING),
            (STATUS_RUNNING, STATUS_COMPLETED),
            (STATUS_RUNNING, STATUS_FAILED),
            (STATUS_PENDING_CLAIM, STATUS_FAILED),
            (STATUS_CREATED, STATUS_FAILED),
        }
        self.assertTrue(required.issubset(set(TASK_TRANSITION_TABLE)))
        self.assertNotIn((STATUS_PAUSED, STATUS_COMPLETED), TASK_TRANSITION_TABLE)
        machine = TaskLifecycle()
        task = self.running()
        ok, reason = machine.can_transition(task, STATUS_COMPLETED)
        self.assertTrue(ok)
        ok, reason = machine.can_transition(task, STATUS_CREATED)
        self.assertFalse(ok)
        self.assertEqual(reason, REASON_ILLEGAL_TRANSITION)


class ErrorPathTest(TaskLifecycleTestBase):
    def test_unknown_task_id(self):
        unknown = "tsk_" + "f" * 32
        for fn in (
            self.registry.get,
            self.registry.publish,
            self.registry.complete,
            self.registry.history,
        ):
            self.assert_reason(REASON_TASK_NOT_FOUND, fn, unknown)
        self.assert_reason(
            REASON_TASK_NOT_FOUND, self.registry.claim, unknown, self.worker_id
        )

    def test_terminal_state_rejects_any_transition(self):
        task = self.running()
        self.registry.complete(task.task_id, worker_id=self.worker_id)
        for fn in (self.registry.publish, self.registry.pause, self.registry.resume):
            self.assert_reason(REASON_TERMINAL_STATE, fn, task.task_id)
        self.assert_reason(REASON_TERMINAL_STATE, self.registry.fail, task.task_id)
        self.assert_reason(
            REASON_TERMINAL_STATE, self.registry.claim, task.task_id, self.worker_id
        )

    def test_failed_is_terminal(self):
        task = self.published()
        failed = self.registry.fail(task.task_id, reason="boom")
        self.assertEqual(failed.status, STATUS_FAILED)
        self.assert_reason(
            REASON_TERMINAL_STATE, self.registry.complete, task.task_id
        )
        self.assert_reason(REASON_TERMINAL_STATE, self.registry.fail, task.task_id)
        self.assertIn(STATUS_FAILED, TERMINAL_STATES)

    def test_paused_to_completed_direct_jump_rejected(self):
        task = self.running()
        self.registry.pause(task.task_id)
        exc = self.assert_reason(
            REASON_ILLEGAL_TRANSITION, self.registry.complete, task.task_id
        )
        self.assertEqual(exc.details.get("source"), STATUS_PAUSED)
        self.assertEqual(exc.details.get("target"), STATUS_COMPLETED)
        # paused 可失败/可恢复
        resumed = self.registry.resume(task.task_id)
        self.assertEqual(resumed.status, STATUS_RUNNING)

    def test_created_to_running_not_allowed(self):
        task = self.registry.create(title="未发布", project="proj-1", initiator="pm-1")
        self.assert_reason(
            REASON_ILLEGAL_TRANSITION, self.registry.claim, task.task_id, self.worker_id
        )

    def test_duplicate_completion_report(self):
        task = self.running()
        self.registry.complete(task.task_id, worker_id=self.worker_id)
        exc = self.assert_reason(
            REASON_DUPLICATE_COMPLETION,
            self.registry.complete,
            task.task_id,
            worker_id=self.worker_id,
        )
        # 任务的完成记录只有一条
        history = self.registry.history(task.task_id)
        self.assertEqual(sum(1 for e in history if e["to"] == STATUS_COMPLETED), 1)

    def test_claim_requires_pending_claim(self):
        task = self.published()
        self.registry.claim(task.task_id, self.worker_id)
        self.assert_reason(
            REASON_ILLEGAL_TRANSITION, self.registry.claim, task.task_id, self.worker_id
        )

    def test_pause_only_effective_on_running(self):
        task = self.published()
        self.assert_reason(REASON_ILLEGAL_TRANSITION, self.registry.pause, task.task_id)
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_PENDING_CLAIM)
        done = self.running()
        self.registry.complete(done.task_id, worker_id=self.worker_id)
        self.assert_reason(REASON_TERMINAL_STATE, self.registry.pause, done.task_id)


class ClaimIdentityValidationTest(TaskLifecycleTestBase):
    def test_invalid_worker_id_shape(self):
        task = self.published()
        self.assert_reason(
            REASON_INVALID_WORKER_ID, self.registry.claim, task.task_id, "not-a-worker"
        )

    def test_unknown_identity_rejected(self):
        task = self.published()
        self.assert_reason(
            REASON_WORKER_NOT_FOUND,
            self.registry.claim,
            task.task_id,
            "wkr_" + "1" * 32,
        )

    def test_existing_but_unstarted_identity_rejected(self):
        profile = self.identity.create(attributes=support.sample_attributes())
        task = self.published()
        self.assert_reason(
            REASON_IDENTITY_NOT_ACTIVE, self.registry.claim, task.task_id, profile.worker_id
        )
        # 启动后可认领
        self.identity.transition(profile.worker_id, STATUS_STARTED)
        claimed = self.registry.claim(task.task_id, profile.worker_id)
        self.assertEqual(claimed.status, STATUS_RUNNING)

    def test_resumed_identity_can_claim(self):
        profile = self.identity.create(attributes=support.sample_attributes())
        self.identity.transition(profile.worker_id, STATUS_STARTED)
        self.identity.transition(profile.worker_id, WORKER_PAUSED)
        self.identity.transition(profile.worker_id, STATUS_RESUMED)
        task = self.published()
        claimed = self.registry.claim(task.task_id, profile.worker_id)
        self.assertEqual(claimed.status, STATUS_RUNNING)


class AssignAndPauseResumeTest(TaskLifecycleTestBase):
    def test_assign_starts_task_with_kernel_actor(self):
        task = self.published()
        assigned = self.registry.assign(task.task_id, self.worker_id)
        self.assertEqual(assigned.status, STATUS_RUNNING)
        self.assertEqual(assigned.assignee, self.worker_id)
        entry = self.registry.history(task.task_id)[-1]
        self.assertEqual(entry["actor"], "kernel")
        self.assertEqual(entry["to"], STATUS_RUNNING)

    def test_assign_validates_identity(self):
        task = self.published()
        self.assert_reason(
            REASON_WORKER_NOT_FOUND,
            self.registry.assign,
            task.task_id,
            "wkr_" + "2" * 32,
        )

    def test_resume_restores_artifacts_and_history(self):
        task = self.running()
        self.registry.report_status(
            task.task_id,
            self.worker_id,
            status="running",
            progress={"step": 2},
            artifact_refs=[{"git_sha": "c" * 40, "doc_version": "v1"}],
        )
        history_before = self.registry.history(task.task_id)
        artifacts_before = list(self.registry.get(task.task_id).artifact_refs)
        paused = self.registry.pause(task.task_id)
        self.assertEqual(paused.status, STATUS_PAUSED)
        self.assertEqual(self.registry.history(task.task_id)[-1]["to"], STATUS_PAUSED)
        resumed = self.registry.resume(task.task_id)
        self.assertEqual(resumed.status, STATUS_RUNNING)
        self.assertEqual(resumed.artifact_refs, artifacts_before)
        history_after = self.registry.history(task.task_id)
        self.assertEqual(history_after[: len(history_before)], history_before)
        self.assertEqual(history_after[-1]["to"], STATUS_RUNNING)


class ClaimConflictAndCompletionActorTest(TaskLifecycleTestBase):
    """审查意见 ①③：排队中任务的认领方不可被覆盖；完成/失败的执行方必须校验。"""

    def other_worker(self, label="Other"):
        return support.make_started_worker(self.identity, label=label)

    def queued_task(self):
        """proj-1 运行槽占满后，第 9 个任务被认领仍停在 pending_claim（已记录 assignee）。"""
        tasks = [self.published(title="C%d" % i) for i in range(9)]
        for task in tasks[:8]:
            self.assertEqual(
                self.registry.claim(task.task_id, self.worker_id).status, STATUS_RUNNING
            )
        queued = self.registry.claim(tasks[8].task_id, self.worker_id)
        self.assertEqual(queued.status, STATUS_PENDING_CLAIM)
        self.assertEqual(queued.assignee, self.worker_id)
        return tasks, queued

    def test_second_worker_cannot_overwrite_queued_assignee(self):
        tasks, queued = self.queued_task()
        other = self.other_worker()
        history_before = self.registry.history(queued.task_id)

        exc = self.assert_reason(
            REASON_WORKER_MISMATCH, self.registry.claim, queued.task_id, other
        )
        self.assertEqual(exc.details.get("assignee"), self.worker_id)
        self.assertEqual(exc.details.get("worker_id"), other)

        # 无静默改写、无新增历史
        current = self.registry.get(queued.task_id)
        self.assertEqual(current.status, STATUS_PENDING_CLAIM)
        self.assertEqual(current.assignee, self.worker_id)
        self.assertEqual(self.registry.history(queued.task_id), history_before)

        # 容量释放后以原认领者进入运行
        self.registry.complete(tasks[0].task_id, worker_id=self.worker_id)
        promoted = self.registry.get(queued.task_id)
        self.assertEqual(promoted.status, STATUS_RUNNING)
        self.assertEqual(promoted.assignee, self.worker_id)

    def test_assign_cannot_overwrite_queued_assignee(self):
        _tasks, queued = self.queued_task()
        other = self.other_worker()
        self.assert_reason(
            REASON_WORKER_MISMATCH, self.registry.assign, queued.task_id, other
        )
        self.assertEqual(self.registry.get(queued.task_id).assignee, self.worker_id)

    def test_same_worker_reclaim_is_idempotent(self):
        _tasks, queued = self.queued_task()
        history_before = self.registry.history(queued.task_id)
        again = self.registry.claim(queued.task_id, self.worker_id)
        self.assertEqual(again.status, STATUS_PENDING_CLAIM)
        self.assertEqual(again.assignee, self.worker_id)
        self.assertEqual(self.registry.history(queued.task_id), history_before)

    def test_complete_rejects_non_assignee_worker(self):
        task = self.running()
        other = self.other_worker()
        exc = self.assert_reason(
            REASON_WORKER_MISMATCH, self.registry.complete, task.task_id, worker_id=other
        )
        self.assertEqual(exc.details.get("assignee"), self.worker_id)
        current = self.registry.get(task.task_id)
        self.assertEqual(current.status, STATUS_RUNNING)
        self.assertNotIn(
            STATUS_COMPLETED, [entry["to"] for entry in self.registry.history(task.task_id)]
        )
        done = self.registry.complete(task.task_id, worker_id=self.worker_id)
        self.assertEqual(done.status, STATUS_COMPLETED)

    def test_fail_rejects_non_assignee_worker(self):
        task = self.running()
        other = self.other_worker()
        self.assert_reason(
            REASON_WORKER_MISMATCH,
            self.registry.fail,
            task.task_id,
            "boom",
            other,
        )
        current = self.registry.get(task.task_id)
        self.assertEqual(current.status, STATUS_RUNNING)
        failed = self.registry.fail(task.task_id, "boom", self.worker_id)
        self.assertEqual(failed.status, STATUS_FAILED)


if __name__ == "__main__":
    unittest.main()