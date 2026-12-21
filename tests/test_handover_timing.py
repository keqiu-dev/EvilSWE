"""交接计时测试（Issue #30 / NFR-010 可恢复性基线）。

断言口径：从接手确认到产出第一个有效工作项计时，≤10 min 记达标；超时告警并
留证；未确认不可计时；时间倒流被拒。计时由注入时钟推进，不依赖真实等待。
"""

import unittest

import support
from support import make_handover_env, seed_handover_env

from evilswe.handover import HandoverError, TRIGGER_EXITED


class HandoverTimingTest(unittest.TestCase):
    def setUp(self):
        self.env = make_handover_env(self)
        self.clock = self.env["clock"]
        self.seed = seed_handover_env(self.env)
        self.manager = self.env["handover"]
        record = self.manager.trigger(
            self.seed["old_worker"], TRIGGER_EXITED, actor="hr"
        )
        self.handover_id = self.manager.pack(record["handover_id"])["handover_id"]
        self.manager.bind(self.handover_id, self.seed["new_worker"], actor="hr")
        self.manager.transfer(self.handover_id, actor="hr")
        self.confirmed = self.manager.confirm(
            self.handover_id, actor=self.seed["new_worker"]
        )

    def test_within_baseline_records_evidence(self):
        before = self.clock()
        self.clock.advance(300)
        first_item = self.manager.record_first_item(
            self.handover_id, "review-comment-1"
        )
        self.clock.advance(-300)
        self.assertTrue(first_item["within_baseline"])
        self.assertEqual(first_item["elapsed_seconds"], 300.0)
        self.assertEqual(first_item["limit_seconds"], 600)
        self.assertEqual(first_item["ref"], "review-comment-1")
        record = self.manager.get(self.handover_id)
        self.assertEqual(record["acceptance"]["confirmed_at"], before)
        self.assertEqual(
            record["acceptance"]["first_item"]["elapsed_seconds"], 300.0
        )

    def test_over_baseline_alerts_timeout(self):
        self.clock.advance(601)
        first_item = self.manager.record_first_item(
            self.handover_id, "review-comment-2"
        )
        self.clock.advance(-601)
        self.assertFalse(first_item["within_baseline"])
        self.assertEqual(first_item["elapsed_seconds"], 601.0)
        record = self.manager.get(self.handover_id)
        self.assertIn(
            "handover_accept_timeout", [alert["code"] for alert in record["alerts"]]
        )

    def test_first_item_before_confirm_rejected(self):
        record = self.manager.trigger(
            self.seed["old_worker"], TRIGGER_EXITED, actor="hr", handover_id=None
        )
        other = record["handover_id"]
        with self.assertRaises(HandoverError) as ctx:
            self.manager.record_first_item(other, "review-comment-3")
        self.assertEqual(ctx.exception.reason, "handover_invalid_state")

    def test_clock_skew_rejected(self):
        self.clock.advance(-10)
        with self.assertRaises(HandoverError) as ctx:
            self.manager.record_first_item(self.handover_id, "review-comment-4")
        self.clock.advance(10)
        self.assertEqual(ctx.exception.reason, "handover_timing_unavailable")

    def test_second_first_item_rejected_keeps_original_evidence(self):
        self.clock.advance(300)
        original = self.manager.record_first_item(
            self.handover_id, "review-comment-1"
        )
        self.assertTrue(original["within_baseline"])
        self.clock.advance(400)  # 距接手确认累计 700s，已超 600s 基线
        with self.assertRaises(HandoverError) as ctx:
            self.manager.record_first_item(self.handover_id, "review-comment-2")
        self.clock.advance(-700)
        self.assertEqual(ctx.exception.reason, "handover_invalid_state")
        record = self.manager.get(self.handover_id)
        self.assertEqual(record["acceptance"]["first_item"]["ref"], "review-comment-1")
        self.assertEqual(
            record["acceptance"]["first_item"]["elapsed_seconds"], 300.0
        )
        self.assertTrue(record["acceptance"]["first_item"]["within_baseline"])
        self.assertNotIn(
            "handover_accept_timeout", [alert["code"] for alert in record["alerts"]]
        )


if __name__ == "__main__":
    unittest.main()