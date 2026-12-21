"""已决事项零丢失校验测试（Issue #30 / NFR-006 / AC-04）。

断言口径：打包时交接包与组织记忆/项目记录逐项比对缺失 0；打包后新增的已决事项
（设计决定 / 用户反馈 / 进行中任务 / 个人记忆）在再次比对时被发现，缺失计数与
缺失清单准确，告警落盘且交接包被标记不完整。
"""

import unittest

import support
from support import (
    HANDOVER_DOC_VERSION,
    HANDOVER_GIT_SHA,
    make_handover_env,
    seed_handover_env,
)

from evilswe.handover import (
    STATUS_INCOMPLETE,
    STATUS_PACKED,
    TRIGGER_EXITED,
)


class HandoverZeroLossTest(unittest.TestCase):
    def setUp(self):
        self.env = make_handover_env(self)
        self.seed = seed_handover_env(self.env)
        self.manager = self.env["handover"]
        record = self.manager.trigger(
            self.seed["old_worker"], TRIGGER_EXITED, actor="hr"
        )
        self.record = self.manager.pack(record["handover_id"])
        self.handover_id = self.record["handover_id"]

    def test_zero_loss_passes_at_pack_time(self):
        self.assertTrue(self.record["zero_loss"]["passed"])
        self.assertEqual(self.record["zero_loss"]["missing_count"], 0)

    def test_new_decision_detected_as_missing(self):
        self.env["blackboard"].record_decision(
            self.seed["space_id"],
            self.seed["old_worker"],
            "打包后新增的已决事项",
            doc_version=HANDOVER_DOC_VERSION,
            git_sha=HANDOVER_GIT_SHA,
            task_id=self.seed["task_id"],
        )
        report = self.manager.check_zero_loss(self.handover_id)
        self.assertFalse(report["passed"])
        self.assertEqual(report["missing_count"], 1)
        self.assertEqual(
            report["missing_items"][0]["section"], "design_decisions"
        )
        record = self.manager.get(self.handover_id)
        self.assertEqual(record["status"], STATUS_INCOMPLETE)
        self.assertIn(
            "handover_zero_loss", [alert["code"] for alert in record["alerts"]]
        )

    def test_new_user_feedback_detected_as_missing(self):
        self.env["blackboard"].add_user_discussion(
            self.seed["space_id"], "alice", "新增的用户反馈：交接后需保留评审记录"
        )
        report = self.manager.check_zero_loss(self.handover_id)
        self.assertEqual(report["missing_count"], 1)
        self.assertEqual(report["missing_items"][0]["section"], "user_feedback")

    def test_new_in_progress_task_detected_as_missing(self):
        registry = self.env["task_registry"]
        task = registry.create(
            title="打包后新增的进行中任务",
            project=support.HANDOVER_PROJECT,
            initiator="pm-1",
        )
        registry.publish(task.task_id)
        registry.claim(task.task_id, self.seed["old_worker"])
        report = self.manager.check_zero_loss(self.handover_id)
        self.assertEqual(report["missing_count"], 1)
        self.assertEqual(
            report["missing_items"][0]["section"], "in_progress_tasks"
        )

    def test_new_personal_memory_detected_as_missing(self):
        self.env["memory"].add_entry(
            {
                "layer": "personal",
                "content": "打包后新增的个人记忆",
                "topics": ["交接"],
                "source": {"kind": "work_record", "ref": "wr_new"},
                "scope": {"kind": "worker", "id": self.seed["old_worker"]},
                "binding": {
                    "git_sha": HANDOVER_GIT_SHA,
                    "doc_version": HANDOVER_DOC_VERSION,
                },
                "created_at": self.env["clock"](),
                "updated_at": self.env["clock"](),
            }
        )
        report = self.manager.check_zero_loss(self.handover_id)
        self.assertEqual(report["missing_count"], 1)
        self.assertEqual(
            report["missing_items"][0]["section"], "personal_memory"
        )

    def test_repack_restores_complete_package(self):
        self.env["blackboard"].record_decision(
            self.seed["space_id"],
            self.seed["old_worker"],
            "重新打包前补齐的新决定",
            doc_version=HANDOVER_DOC_VERSION,
            git_sha=HANDOVER_GIT_SHA,
            task_id=self.seed["task_id"],
        )
        self.manager.check_zero_loss(self.handover_id)
        self.assertEqual(self.manager.get(self.handover_id)["status"], STATUS_INCOMPLETE)
        record = self.manager.pack(self.handover_id)
        self.assertEqual(record["status"], STATUS_PACKED)
        self.assertTrue(record["zero_loss"]["passed"])
        self.assertEqual(record["zero_loss"]["missing_count"], 0)


if __name__ == "__main__":
    unittest.main()