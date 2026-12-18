"""阻塞元数据（NFR-009）与暂停/恢复语义（切片 3）。

覆盖：blocked 必带 reason_code + responsible_department（缺一拒绝进入）、
闭集原因码与 REASON_DEPARTMENTS 映射、阻塞查询输出齐备、pause 仅对 running 生效、
resume 复原产物引用与历史不清零、阻塞解除、状态上报校验与完成/失败委托。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.task.constants import (  # noqa: E402
    BLOCK_REASON_CODES,
    BLOCK_REASON_AWAITING_HUMAN_DECISION,
    BLOCK_REASON_TOOL_FAILURE,
    REASON_DEPARTMENTS,
    STATUS_BLOCKED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_PAUSED,
    STATUS_PENDING_CLAIM,
    STATUS_RUNNING,
)
from evilswe.task.errors import (  # noqa: E402
    REASON_BLOCKED_METADATA_MISSING,
    REASON_BLOCK_REASON_INVALID,
    REASON_DUPLICATE_COMPLETION,
    REASON_ILLEGAL_TRANSITION,
    REASON_INVALID_WORKER_ID,
    REASON_PROJECT_CAPACITY,
    REASON_TERMINAL_STATE,
    REASON_WORKER_MISMATCH,
    REASON_WORKER_NOT_FOUND,
    TaskError,
)


class BlockedPauseTestBase(unittest.TestCase):
    def setUp(self):
        self.identity = support.make_registry(self)
        self.registry = support.make_task_registry(self, identity_registry=self.identity)
        self.worker_id = support.make_started_worker(self.identity)

    def published(self, title="任务", project="proj-1", priority=0):
        return support.make_published_task(
            self.registry,
            project=project,
            title=title,
            initiator="pm-1",
            priority=priority,
        )

    def running(self, title="任务", project="proj-1"):
        task = self.published(title=title, project=project)
        return self.registry.claim(task.task_id, self.worker_id)

    def assert_reason(self, reason, fn, *args, **kwargs):
        with self.assertRaises(TaskError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.reason, reason, str(ctx.exception))
        return ctx.exception


class BlockedMetadataTest(BlockedPauseTestBase):
    def test_reason_codes_closed_set_and_department_mapping(self):
        self.assertTrue(BLOCK_REASON_CODES)
        self.assertEqual(set(REASON_DEPARTMENTS), set(BLOCK_REASON_CODES))
        for code, dept in REASON_DEPARTMENTS.items():
            self.assertIsInstance(code, str)
            self.assertTrue(code.strip())
            self.assertIsInstance(dept, str)
            self.assertTrue(dept.strip())

    def test_blocked_requires_both_reason_code_and_responsible_department(self):
        task = self.running()
        history_before = self.registry.history(task.task_id)
        # 缺 reason_code
        self.assert_reason(
            REASON_BLOCKED_METADATA_MISSING,
            self.registry.report_status,
            task.task_id,
            self.worker_id,
            status=STATUS_BLOCKED,
            responsible_department="operations",
        )
        # 缺 responsible_department
        self.assert_reason(
            REASON_BLOCKED_METADATA_MISSING,
            self.registry.report_status,
            task.task_id,
            self.worker_id,
            status=STATUS_BLOCKED,
            reason_code=BLOCK_REASON_TOOL_FAILURE,
        )
        # 两者都缺
        self.assert_reason(
            REASON_BLOCKED_METADATA_MISSING,
            self.registry.report_status,
            task.task_id,
            self.worker_id,
            status=STATUS_BLOCKED,
        )
        # 均未进入 blocked：状态与历史保持不变
        current = self.registry.get(task.task_id)
        self.assertEqual(current.status, STATUS_RUNNING)
        self.assertIsNone(current.reason_code)
        self.assertIsNone(current.responsible_department)
        self.assertEqual(self.registry.history(task.task_id), history_before)

    def test_unknown_reason_code_rejected(self):
        task = self.running()
        self.assert_reason(
            REASON_BLOCK_REASON_INVALID,
            self.registry.report_status,
            task.task_id,
            self.worker_id,
            status=STATUS_BLOCKED,
            reason_code="not_a_reason",
            responsible_department="software",
        )
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_RUNNING)

    def test_blocked_query_output_contains_reason_and_department(self):
        task = self.running()
        dept = REASON_DEPARTMENTS[BLOCK_REASON_TOOL_FAILURE]
        blocked = self.registry.report_status(
            task.task_id,
            self.worker_id,
            status=STATUS_BLOCKED,
            reason_code=BLOCK_REASON_TOOL_FAILURE,
            responsible_department=dept,
            progress={"step": 1},
        )
        self.assertEqual(blocked.status, STATUS_BLOCKED)
        payload = self.registry.get(task.task_id).to_dict()
        self.assertEqual(payload["status"], STATUS_BLOCKED)
        self.assertEqual(payload["reason_code"], BLOCK_REASON_TOOL_FAILURE)
        self.assertEqual(payload["responsible_department"], dept)
        listed = self.registry.list(status=STATUS_BLOCKED)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0].reason_code, BLOCK_REASON_TOOL_FAILURE)
        self.assertEqual(listed[0].responsible_department, dept)
        history = self.registry.history(task.task_id)
        entry = history[-1]
        self.assertEqual((entry["from"], entry["to"]), (STATUS_RUNNING, STATUS_BLOCKED))
        self.assertEqual(entry["reason_code"], BLOCK_REASON_TOOL_FAILURE)
        self.assertEqual(entry["responsible_department"], dept)
        snap = self.registry.snapshot()
        self.assertEqual(snap["blocked"], 1)
        self.assertTrue(snap.get("blocked_tasks"))
        blocked_info = snap["blocked_tasks"][0]
        self.assertEqual(blocked_info["task_id"], task.task_id)
        self.assertEqual(blocked_info["reason_code"], BLOCK_REASON_TOOL_FAILURE)
        self.assertEqual(blocked_info["responsible_department"], dept)

    def test_block_helper_and_resume_clears_metadata_preserving_history(self):
        task = self.running()
        self.registry.report_status(
            task.task_id,
            self.worker_id,
            status=STATUS_RUNNING,
            progress={"step": 2},
            artifact_refs=[{"git_sha": "d" * 40, "doc_version": "v1"}],
        )
        artifacts_before = list(self.registry.get(task.task_id).artifact_refs)
        reports_before = len(self.registry.get(task.task_id).reports)
        history_before = self.registry.history(task.task_id)
        dept = REASON_DEPARTMENTS[BLOCK_REASON_AWAITING_HUMAN_DECISION]
        blocked = self.registry.block(
            task.task_id,
            reason_code=BLOCK_REASON_AWAITING_HUMAN_DECISION,
            responsible_department=dept,
        )
        self.assertEqual(blocked.status, STATUS_BLOCKED)
        self.assertEqual(blocked.reason_code, BLOCK_REASON_AWAITING_HUMAN_DECISION)
        resumed = self.registry.resume(task.task_id)
        self.assertEqual(resumed.status, STATUS_RUNNING)
        self.assertIsNone(resumed.reason_code)
        self.assertIsNone(resumed.responsible_department)
        self.assertEqual(resumed.artifact_refs, artifacts_before)
        self.assertGreaterEqual(len(resumed.reports), reports_before)
        history_after = self.registry.history(task.task_id)
        self.assertEqual(history_after[: len(history_before)], history_before)
        self.assertEqual(history_after[-1]["to"], STATUS_RUNNING)
        self.assertEqual(
            history_after[-1]["resolved_reason_code"],
            BLOCK_REASON_AWAITING_HUMAN_DECISION,
        )


class PauseResumeTest(BlockedPauseTestBase):
    def test_pause_only_effective_on_running(self):
        task = self.published()
        self.assert_reason(REASON_ILLEGAL_TRANSITION, self.registry.pause, task.task_id)
        claimed = self.registry.claim(task.task_id, self.worker_id)
        paused = self.registry.pause(claimed.task_id)
        self.assertEqual(paused.status, STATUS_PAUSED)
        # 再次 pause 非法
        self.assert_reason(REASON_ILLEGAL_TRANSITION, self.registry.pause, task.task_id)
        done = self.running("done")
        self.registry.complete(done.task_id, worker_id=self.worker_id)
        self.assert_reason(REASON_TERMINAL_STATE, self.registry.pause, done.task_id)

    def test_report_status_paused_triggers_pause(self):
        task = self.running()
        paused = self.registry.report_status(
            task.task_id, self.worker_id, status=STATUS_PAUSED
        )
        self.assertEqual(paused.status, STATUS_PAUSED)

    def test_resume_restores_artifacts_and_history_without_reset(self):
        task = self.running()
        self.registry.report_status(
            task.task_id,
            self.worker_id,
            status=STATUS_RUNNING,
            progress={"step": 3},
            artifact_refs=[{"git_sha": "e" * 40, "doc_version": "v2"}],
        )
        before = self.registry.get(task.task_id)
        history_before = self.registry.history(task.task_id)
        reports_before = len(before.reports)
        self.registry.pause(task.task_id)
        paused = self.registry.get(task.task_id)
        self.assertEqual(paused.status, STATUS_PAUSED)
        self.assertEqual(paused.artifact_refs, before.artifact_refs)
        self.assertEqual(len(paused.reports), reports_before)
        resumed = self.registry.resume(task.task_id)
        self.assertEqual(resumed.status, STATUS_RUNNING)
        self.assertEqual(resumed.artifact_refs, before.artifact_refs)
        self.assertEqual(resumed.progress, before.progress)
        self.assertEqual(len(resumed.reports), reports_before)
        history_after = self.registry.history(task.task_id)
        self.assertEqual(history_after[: len(history_before)], history_before)
        self.assertEqual(
            [entry["to"] for entry in history_after[-2:]],
            [STATUS_PAUSED, STATUS_RUNNING],
        )

    def test_pause_releases_slot_and_resume_capacity_guard(self):
        tasks = [self.published("T%d" % i, project="proj-1") for i in range(9)]
        for task in tasks[:8]:
            self.registry.claim(task.task_id, self.worker_id)
        ninth = self.registry.claim(tasks[8].task_id, self.worker_id)
        self.assertEqual(ninth.status, STATUS_PENDING_CLAIM)

        # pause 释放运行槽并推动第 9 个任务
        self.registry.pause(tasks[0].task_id)
        self.assertEqual(self.registry.get(tasks[8].task_id).status, STATUS_RUNNING)
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 8)
        self.assertEqual(snap["paused"], 1)
        self.assertEqual(snap["total"], 9)

        # 项目运行槽已满：resume 被拒绝并记背压事件，任务保持 paused
        before_events = snap["backpressure_count"]
        self.assert_reason(
            REASON_PROJECT_CAPACITY, self.registry.resume, tasks[0].task_id
        )
        self.assertEqual(self.registry.get(tasks[0].task_id).status, STATUS_PAUSED)
        snap = self.registry.snapshot()
        self.assertGreaterEqual(snap["backpressure_count"], before_events + 1)

        # 释放一个运行槽后可恢复
        self.registry.complete(tasks[1].task_id, worker_id=self.worker_id)
        resumed = self.registry.resume(tasks[0].task_id)
        self.assertEqual(resumed.status, STATUS_RUNNING)
        self.assertEqual(self.registry.snapshot()["running"], 8)

    def test_pause_and_block_keep_platform_object_count(self):
        task = self.running()
        self.registry.pause(task.task_id)
        self.assertEqual(self.registry.snapshot()["total"], 1)
        self.registry.resume(task.task_id)
        dept = REASON_DEPARTMENTS[BLOCK_REASON_TOOL_FAILURE]
        self.registry.block(
            task.task_id,
            reason_code=BLOCK_REASON_TOOL_FAILURE,
            responsible_department=dept,
        )
        self.assertEqual(self.registry.snapshot()["total"], 1)
        self.assertEqual(self.registry.snapshot()["blocked"], 1)


class ReportStatusValidationTest(BlockedPauseTestBase):
    def test_report_status_worker_validation(self):
        task = self.running()
        other_worker = support.make_started_worker(self.identity, label="Other")
        self.assert_reason(
            REASON_WORKER_MISMATCH,
            self.registry.report_status,
            task.task_id,
            other_worker,
            status=STATUS_RUNNING,
        )
        self.assert_reason(
            REASON_WORKER_NOT_FOUND,
            self.registry.report_status,
            task.task_id,
            "wkr_" + "7" * 32,
            status=STATUS_RUNNING,
        )
        self.assert_reason(
            REASON_INVALID_WORKER_ID,
            self.registry.report_status,
            task.task_id,
            "bad-worker",
            status=STATUS_RUNNING,
        )

    def test_report_status_delegates_complete_and_fail(self):
        task = self.running()
        done = self.registry.report_status(
            task.task_id,
            self.worker_id,
            status=STATUS_COMPLETED,
            artifact_refs=[{"git_sha": "f" * 40, "doc_version": "v1"}],
        )
        self.assertEqual(done.status, STATUS_COMPLETED)
        self.assert_reason(
            REASON_DUPLICATE_COMPLETION,
            self.registry.report_status,
            task.task_id,
            self.worker_id,
            status=STATUS_COMPLETED,
        )
        failed_task = self.running("will-fail")
        failed = self.registry.report_status(
            failed_task.task_id,
            self.worker_id,
            status=STATUS_FAILED,
            detail="tool crashed",
        )
        self.assertEqual(failed.status, STATUS_FAILED)
        self.assert_reason(
            REASON_TERMINAL_STATE,
            self.registry.report_status,
            failed_task.task_id,
            self.worker_id,
            status=STATUS_RUNNING,
        )


class ReportRunningOnPendingClaimTest(BlockedPauseTestBase):
    """审查意见 ②：pending_claim 上报 running 必须真迁移/占槽，不得只记录不上账。"""

    def test_report_running_on_unclaimed_task_claims_and_occupies_slot(self):
        task = self.published()
        reported = self.registry.report_status(
            task.task_id, self.worker_id, status=STATUS_RUNNING, progress={"step": 1}
        )
        self.assertEqual(reported.status, STATUS_RUNNING)
        self.assertEqual(reported.assignee, self.worker_id)
        self.assertEqual(self.registry.history(task.task_id)[-1]["to"], STATUS_RUNNING)
        self.assertEqual(self.registry.snapshot()["running"], 1)
        self.assertEqual(
            [entry["status"] for entry in reported.reports], [STATUS_RUNNING]
        )

    def test_report_running_on_queued_task_stays_queued_without_running_report(self):
        tasks = [self.published(title="Q%d" % i) for i in range(9)]
        for task in tasks[:8]:
            self.registry.claim(task.task_id, self.worker_id)
        queued = self.registry.claim(tasks[8].task_id, self.worker_id)
        self.assertEqual(queued.status, STATUS_PENDING_CLAIM)
        before = self.registry.snapshot()

        reported = self.registry.report_status(
            queued.task_id, self.worker_id, status=STATUS_RUNNING, progress={"step": 1}
        )
        self.assertEqual(reported.status, STATUS_PENDING_CLAIM)
        self.assertEqual(reported.assignee, self.worker_id)
        after = self.registry.snapshot()
        self.assertEqual(after["running"], before["running"])
        self.assertEqual(after["queued"], before["queued"])
        self.assertGreaterEqual(after["backpressure_count"], before["backpressure_count"])
        self.assertNotIn(STATUS_RUNNING, [entry["status"] for entry in reported.reports])
        self.assertEqual(self.registry.history(queued.task_id)[-1]["to"], STATUS_PENDING_CLAIM)

        # 运行槽释放后由调度器提升（不抢占运行中任务）
        self.registry.complete(tasks[0].task_id, worker_id=self.worker_id)
        self.assertEqual(self.registry.get(queued.task_id).status, STATUS_RUNNING)


if __name__ == "__main__":
    unittest.main()