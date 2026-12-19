"""黑板性能门禁测试（Issue #22 / nfr-baseline §4）。

两条指标口径固定为 nfr-baseline §4「黑板吞吐 ≥50 msg/s；群聊呈现延迟 P95 ≤2 s」：
吞吐 = 追加写入条数 ÷ 写入耗时；呈现延迟 = 消息 `at` 到 `chat_view` 读出时刻的毫秒差。
"""

import datetime
import time
import unittest

from support import make_temp_dir

from evilswe.blackboard import (
    BlackboardCatalog,
    BlackboardManager,
    BlackboardStore,
)

WORKER_A = "wrk_" + "a" * 32
WORKER_B = "wrk_" + "b" * 32
SPACE_ID = "space_dept_software"

THROUGHPUT_TARGET = 50.0  # msg/s
LATENCY_BUDGET_MS = 2000.0  # P95


def _manager(testcase, clock=None):
    root = make_temp_dir(testcase)
    manager = BlackboardManager(
        BlackboardStore(root), BlackboardCatalog.load(), clock=clock
    )
    manager.create_space(
        space_id=SPACE_ID,
        space_kind="department",
        name="软件开发部门",
        members=[WORKER_A, WORKER_B],
    )
    return manager


class ThroughputTest(unittest.TestCase):
    def setUp(self):
        self.manager = _manager(self)

    def test_publish_throughput_meets_baseline(self):
        count = 200
        started = time.perf_counter()
        for index in range(count):
            self.manager.publish(
                SPACE_ID,
                "discussion",
                actor=WORKER_A,
                payload={"topic": "吞吐压测", "body": "第 %d 条" % (index + 1)},
            )
        elapsed = max(time.perf_counter() - started, 1e-6)
        rate = count / elapsed
        self.assertGreaterEqual(
            rate,
            THROUGHPUT_TARGET,
            "黑板吞吐 %.1f msg/s 低于基线 %.0f msg/s" % (rate, THROUGHPUT_TARGET),
        )
        self.assertEqual(len(self.manager.messages(SPACE_ID)), count)

    def test_seq_is_contiguous_under_append(self):
        for index in range(50):
            self.manager.publish(
                SPACE_ID,
                "progress_report",
                actor=WORKER_A,
                payload={"task_id": "tsk_" + "1" * 32, "progress": index % 101},
            )
        seqs = [message["seq"] for message in self.manager.messages(SPACE_ID)]
        self.assertEqual(seqs, list(range(1, 51)))


class PresentationLatencyTest(unittest.TestCase):
    def test_p95_presentation_latency_within_budget(self):
        # 冻结时钟只验证「写入 → 读出」延迟公式可复算（样本恒为 1000 ms），
        # 不构成 P95 ≤2 s 的真机证据；真实时钟证据见
        # test_read_after_write_stays_within_budget 与 scripts/blackboard_demo.py 第 6 段。
        start = "2026-12-19T09:00:00+00:00"
        manager = _manager(self, clock=lambda: start)
        for index in range(40):
            manager.publish(
                SPACE_ID,
                "discussion",
                actor=WORKER_A,
                payload={"topic": "延迟口径", "body": "第 %d 条" % (index + 1)},
            )
        later = "2026-12-19T09:00:01+00:00"
        entries = manager.chat_view(SPACE_ID, now=later)
        self.assertEqual(len(entries), 40)
        for entry in entries:
            self.assertAlmostEqual(entry["presentation_latency_ms"], 1000.0, places=3)
        summary = manager.latency_summary()
        self.assertEqual(summary["count"], 40)
        self.assertLessEqual(summary["p95_ms"], LATENCY_BUDGET_MS)

    def test_read_after_write_stays_within_budget(self):
        # 真实时钟：写入后立即读出（延迟样本随真实耗时递增，非冻结时钟的常数）
        manager = _manager(self)
        for index in range(20):
            manager.publish(
                SPACE_ID,
                "knowledge_share",
                actor=WORKER_B,
                payload={"title": "读后写", "body": "第 %d 条" % (index + 1)},
            )
        manager.chat_view(SPACE_ID)
        summary = manager.latency_summary()
        self.assertEqual(summary["count"], 20)
        self.assertLessEqual(summary["p95_ms"], LATENCY_BUDGET_MS)

    def test_latency_window_is_bounded(self):
        manager = _manager(self)
        window = manager.catalog.latency_sample_window
        for index in range(window + 30):
            manager.publish(
                SPACE_ID,
                "discussion",
                actor=WORKER_A,
                payload={"topic": "窗口", "body": "第 %d 条" % (index + 1)},
            )
        manager.chat_view(SPACE_ID)
        self.assertEqual(manager.latency_summary()["count"], window)

    def test_view_does_not_grow_with_wall_clock_drift(self):
        # 迟到消息仍按时序呈现，延迟随时间单调不减（口径可复算）
        start = datetime.datetime(
            2026, 12, 19, 9, 0, 0, tzinfo=datetime.timezone.utc
        )
        manager = _manager(self, clock=lambda: start.isoformat())
        manager.publish(
            SPACE_ID,
            "discussion",
            actor=WORKER_A,
            payload={"topic": "漂移", "body": "单条"},
        )
        first = manager.chat_view(SPACE_ID, now="2026-12-19T09:00:00+00:00")
        second = manager.chat_view(SPACE_ID, now="2026-12-19T09:00:02+00:00")
        self.assertLessEqual(
            first[-1]["presentation_latency_ms"], second[-1]["presentation_latency_ms"]
        )
        self.assertAlmostEqual(second[-1]["presentation_latency_ms"], 2000.0, places=3)


if __name__ == "__main__":
    unittest.main()