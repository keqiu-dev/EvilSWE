"""中断检测（K-007 切片 1）：心跳登记、四种中断原因码、幂等与可见延迟。

断言全部落在 `InterruptionDetector` 公开 seam 上：心跳/中断事件只经
`work_records` 查询，不触碰私有状态。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.persistence.manager import PersistenceManager  # noqa: E402
from evilswe.recovery.constants import (  # noqa: E402
    DETECTION_SCAN_INTERVAL_SECONDS,
    EVENT_HEARTBEAT,
    EVENT_INTERRUPTION_DETECTED,
    HEARTBEAT_TIMEOUT_SECONDS,
    INTERRUPTION_HEARTBEAT_TIMEOUT,
    INTERRUPTION_INSTANCE_LOST,
    INTERRUPTION_PROCESS_KILLED,
    INTERRUPTION_REASON_CODES,
    INTERRUPTION_UNKNOWN,
    NFR009_VISIBLE_DELAY_SECONDS,
)
from evilswe.recovery.detector import InterruptionDetector  # noqa: E402
from evilswe.recovery.timeline import RecoveryTimeline  # noqa: E402
from evilswe.task.constants import STATUS_COMPLETED, STATUS_RUNNING  # noqa: E402
from evilswe.task.registry import TaskRegistry  # noqa: E402


class InterruptionDetectionTest(unittest.TestCase):
    """检测切片：原因码判定优先级、幂等与 NFR-009 可见延迟。"""

    def setUp(self):
        self.base_dir = support.make_temp_dir(self)
        self.identity = support.make_registry(self)
        self.worker_id = support.make_started_worker(self.identity)
        self.clock = [1000.0]
        self.manager = PersistenceManager(
            self.base_dir, now_fn=lambda: self.clock[0]
        )
        self.registry = TaskRegistry.bootstrap(
            root=self.base_dir,
            store=self.manager.task_store(),
            identity_registry=self.identity,
            event_hook=self.manager.on_task_event,
            completion_validator=self.manager.validate_completion,
        )
        self.detector = InterruptionDetector(
            self.manager,
            task_registry=self.registry,
            now_fn=lambda: self.clock[0],
        )

    # ---- helpers ----

    def running_task(self, title="中断检测任务"):
        task = support.make_published_task(
            self.registry, project="proj-1", title=title, initiator="pm-1"
        )
        return self.registry.claim(task.task_id, self.worker_id)

    def heartbeat(self, task_id, at=1000.0, instance_id="inst-1"):
        return self.detector.record_heartbeat(
            task_id, instance_id=instance_id, worker_id=self.worker_id, at=at
        )

    # ---- 原因码 ----

    def test_heartbeat_timeout_reason_code_and_nfr009_visible_delay(self):
        task = self.running_task()
        self.heartbeat(task.task_id, at=1000.0)
        # 阈值穿越点 = 最后心跳 + 心跳阈值；扫描发生在 ≤30 s 之后
        self.clock[0] = 1000.0 + HEARTBEAT_TIMEOUT_SECONDS + DETECTION_SCAN_INTERVAL_SECONDS
        events = self.detector.scan()

        self.assertEqual(len(events), 1, events)
        event = events[0]
        self.assertEqual(event["payload"]["reason_code"], INTERRUPTION_HEARTBEAT_TIMEOUT)
        self.assertEqual(event["payload"]["task_id"], task.task_id)
        self.assertEqual(event["payload"]["interrupted_at"], 1000.0 + HEARTBEAT_TIMEOUT_SECONDS)
        self.assertEqual(event["payload"]["heartbeat_at"], 1000.0)
        delay = event["payload"]["detected_at"] - event["payload"]["interrupted_at"]
        self.assertLessEqual(delay, NFR009_VISIBLE_DELAY_SECONDS)
        self.assertGreaterEqual(delay, 0.0)

    def test_instance_lost_takes_precedence_over_heartbeat_timeout(self):
        task = self.running_task()
        self.heartbeat(task.task_id, at=1000.0, instance_id="inst-lost")
        self.detector.mark_instance_lost("inst-lost", at=1001.0)
        self.clock[0] = 1000.0 + HEARTBEAT_TIMEOUT_SECONDS + 10.0
        events = self.detector.scan()

        self.assertEqual(len(events), 1, events)
        payload = events[0]["payload"]
        self.assertEqual(payload["reason_code"], INTERRUPTION_INSTANCE_LOST)
        self.assertEqual(payload["interrupted_at"], 1000.0)
        self.assertEqual(payload["instance_id"], "inst-lost")

    def test_process_killed_reported_by_supervisor(self):
        task = self.running_task()
        self.heartbeat(task.task_id, at=1000.0)
        event = self.detector.report_interruption(
            task.task_id, reason_code=INTERRUPTION_PROCESS_KILLED, detected_at=1004.0
        )
        payload = event["payload"]
        self.assertEqual(payload["reason_code"], INTERRUPTION_PROCESS_KILLED)
        # 进程被 kill 的中断时间取最后心跳时间
        self.assertEqual(payload["interrupted_at"], 1000.0)
        self.assertEqual(payload["detected_at"], 1004.0)
        self.assertEqual(payload["status_before"], STATUS_RUNNING)

    def test_running_task_without_any_heartbeat_is_unknown_interruption(self):
        task = self.running_task()
        self.clock[0] = 1100.0
        events = self.detector.scan()

        self.assertEqual(len(events), 1, events)
        payload = events[0]["payload"]
        self.assertEqual(payload["reason_code"], INTERRUPTION_UNKNOWN)
        self.assertEqual(payload["interrupted_at"], 1100.0)
        self.assertIsNone(payload["heartbeat_at"])

    def test_reason_codes_are_closed_set(self):
        self.assertEqual(
            set(INTERRUPTION_REASON_CODES),
            {
                INTERRUPTION_PROCESS_KILLED,
                INTERRUPTION_INSTANCE_LOST,
                INTERRUPTION_HEARTBEAT_TIMEOUT,
                INTERRUPTION_UNKNOWN,
            },
        )

    def test_scan_interval_and_heartbeat_timeout_satisfy_observability_baseline(self):
        self.assertLessEqual(DETECTION_SCAN_INTERVAL_SECONDS, NFR009_VISIBLE_DELAY_SECONDS)
        self.assertGreater(HEARTBEAT_TIMEOUT_SECONDS, 0)
        self.assertLess(HEARTBEAT_TIMEOUT_SECONDS, DETECTION_SCAN_INTERVAL_SECONDS)

    # ---- 幂等 ----

    def test_duplicate_heartbeat_registration_is_idempotent(self):
        task = self.running_task()
        self.heartbeat(task.task_id, at=1000.0, instance_id="inst-1")
        self.heartbeat(task.task_id, at=1000.0, instance_id="inst-1")
        records = [
            item
            for item in self.manager.work_records.list(task.task_id)
            if item["kind"] == EVENT_HEARTBEAT
        ]
        self.assertEqual(len(records), 1, records)

        self.heartbeat(task.task_id, at=1020.0, instance_id="inst-1")
        records = [
            item
            for item in self.manager.work_records.list(task.task_id)
            if item["kind"] == EVENT_HEARTBEAT
        ]
        self.assertEqual(len(records), 2, records)

    def test_repeated_scan_does_not_duplicate_interruption_events(self):
        task = self.running_task()
        self.heartbeat(task.task_id, at=1000.0)
        self.clock[0] = 1000.0 + HEARTBEAT_TIMEOUT_SECONDS + 1.0
        first = self.detector.scan()
        self.clock[0] = 1000.0 + HEARTBEAT_TIMEOUT_SECONDS + 5.0
        second = self.detector.scan()
        self.clock[0] = 1000.0 + HEARTBEAT_TIMEOUT_SECONDS + 40.0
        third = self.detector.scan()

        self.assertEqual(len(first), 1, first)
        self.assertEqual(second, [])
        self.assertEqual(third, [])
        events = [
            item
            for item in self.manager.work_records.list(task.task_id)
            if item["kind"] == EVENT_INTERRUPTION_DETECTED
        ]
        self.assertEqual(len(events), 1, events)

    def test_repeated_scan_without_heartbeat_keeps_single_event_and_episode(self):
        task = self.running_task()
        self.clock[0] = 1100.0
        first = self.detector.scan()
        self.clock[0] = 1120.0
        second = self.detector.scan()
        self.clock[0] = 1150.0
        third = self.detector.scan()

        self.assertEqual(len(first), 1, first)
        self.assertEqual(second, [])
        self.assertEqual(third, [])
        events = [
            item
            for item in self.manager.work_records.list(task.task_id)
            if item["kind"] == EVENT_INTERRUPTION_DETECTED
        ]
        self.assertEqual(len(events), 1, events)
        episodes = RecoveryTimeline(self.manager, now_fn=lambda: self.clock[0]).episodes(
            task.task_id
        )
        self.assertEqual(len(episodes), 1, episodes)

    def test_repeated_unknown_report_without_heartbeat_is_idempotent(self):
        task = self.running_task()
        first = self.detector.report_interruption(
            task.task_id, reason_code=INTERRUPTION_UNKNOWN, detected_at=1100.0
        )
        second = self.detector.report_interruption(
            task.task_id, reason_code=INTERRUPTION_UNKNOWN, detected_at=1200.0
        )

        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertEqual(len(self.detector.interruptions(task.task_id)), 1)

    def test_report_interruption_is_idempotent(self):
        task = self.running_task()
        self.heartbeat(task.task_id, at=1000.0)
        self.detector.report_interruption(
            task.task_id, reason_code=INTERRUPTION_PROCESS_KILLED, detected_at=1003.0
        )
        self.detector.report_interruption(
            task.task_id, reason_code=INTERRUPTION_PROCESS_KILLED, detected_at=1009.0
        )
        self.assertEqual(len(self.detector.interruptions(task.task_id)), 1)

    # ---- 存活与终态 ----

    def test_live_task_with_fresh_heartbeat_is_not_interrupted(self):
        task = self.running_task()
        self.heartbeat(task.task_id, at=1000.0)
        self.clock[0] = 1000.0 + HEARTBEAT_TIMEOUT_SECONDS - 1.0
        self.assertEqual(self.detector.scan(), [])
        self.assertEqual(self.detector.interruptions(task.task_id), [])

    def test_terminal_task_is_never_marked_interrupted(self):
        task = self.running_task()
        self.registry.complete(
            task.task_id, worker_id=self.worker_id,
            artifact_refs=[{"git_sha": "a" * 40, "doc_version": "v1.0"}],
        )
        self.assertEqual(self.registry.get(task.task_id).status, STATUS_COMPLETED)
        self.clock[0] = 5000.0
        self.assertEqual(self.detector.scan(), [])

    def test_interruptions_query_filters_by_task(self):
        first = self.running_task(title="任务 A")
        second = self.running_task(title="任务 B")
        self.heartbeat(first.task_id, at=1000.0, instance_id="inst-a")
        self.heartbeat(second.task_id, at=1000.0, instance_id="inst-b")
        self.clock[0] = 1000.0 + HEARTBEAT_TIMEOUT_SECONDS + 1.0
        self.detector.scan()

        self.assertEqual(len(self.detector.interruptions()), 2)
        only_first = self.detector.interruptions(first.task_id)
        self.assertEqual(len(only_first), 1)
        self.assertEqual(only_first[0]["payload"]["task_id"], first.task_id)


if __name__ == "__main__":
    unittest.main()