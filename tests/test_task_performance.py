"""调度开销性能验收（NFR §4 口径：只计依赖判定 + 准入 + 记账，不含工具执行）。

200 次调度步骤 P95 ≤ 2 s（NFR 基线 §4 目标；本测试断言 2000 ms）。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.task.constants import STATUS_COMPLETED  # noqa: E402
from evilswe.task.scheduler import TaskScheduler  # noqa: E402


class SchedulingPerformanceTest(unittest.TestCase):
    def test_two_hundred_scheduling_steps_p95_within_2s(self):
        identity = support.make_registry(self)
        registry = support.make_task_registry(self, identity_registry=identity)
        worker_id = support.make_started_worker(identity)

        for index in range(200):
            task = support.make_published_task(
                registry,
                project="proj-perf",
                title="perf-%03d" % index,
                initiator="pm-1",
            )
            registry.claim(task.task_id, worker_id)
            registry.complete(task.task_id, worker_id=worker_id)

        stats = registry.scheduling_stats()
        self.assertGreaterEqual(stats["count"], 200)
        self.assertLessEqual(stats["p95_ms"], 2000.0)
        self.assertGreaterEqual(stats["max_ms"], 0.0)
        self.assertEqual(
            registry.get(task.task_id).status, STATUS_COMPLETED
        )
        # 200 个任务全部完成且平台容量已释放
        snap = registry.snapshot()
        self.assertEqual(snap["total"], 0)
        self.assertEqual(snap["running"], 0)

    def test_timing_stats_nearest_rank_p95(self):
        scheduler = TaskScheduler()
        # 100 个样本：1ms..100ms → nearest-rank P95 = 95ms
        for index in range(1, 101):
            scheduler.record_step(index / 1000.0)
        stats = scheduler.timing_stats()
        self.assertEqual(stats["count"], 100)
        self.assertAlmostEqual(stats["p95_ms"], 95.0, places=3)
        self.assertAlmostEqual(stats["p50_ms"], 50.0, places=3)
        self.assertAlmostEqual(stats["min_ms"], 1.0, places=3)
        self.assertAlmostEqual(stats["max_ms"], 100.0, places=3)

    def test_empty_timing_stats_safe(self):
        stats = TaskScheduler().timing_stats()
        self.assertEqual(stats["count"], 0)
        self.assertEqual(stats["p95_ms"], 0.0)


if __name__ == "__main__":
    unittest.main()