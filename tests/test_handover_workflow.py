"""交接流程状态机测试（Issue #30 / 任务 11「交接流程」）。

断言口径：触发 → 打包 → 新成员身份绑定 → 权限移交 → 接手确认 逐状态可达；
越序操作被拒（fail-closed）；不完整交接包拒绝绑定；不可接手的新成员被拒。
"""

import unittest
from unittest import mock

import support
from support import (
    HANDOVER_DOC_VERSION,
    HANDOVER_GIT_SHA,
    HandoverClock,
    make_handover_env,
    seed_handover_env,
)

from evilswe.handover import (
    HandoverCatalog,
    HandoverError,
    HandoverManager,
    HandoverStore,
    STATUS_BOUND,
    STATUS_CONFIRMED,
    STATUS_INCOMPLETE,
    STATUS_PACKED,
    STATUS_TRANSFERRED,
    STATUS_TRIGGERED,
    TRIGGER_EXITED,
    TRIGGER_PAUSED,
)


class HandoverWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.env = make_handover_env(self)
        self.seed = seed_handover_env(self.env)
        self.manager = self.env["handover"]

    def _packed(self, trigger_type=TRIGGER_EXITED):
        record = self.manager.trigger(
            self.seed["old_worker"], trigger_type, actor="hr", reason="离岗"
        )
        return self.manager.pack(record["handover_id"])

    def test_full_workflow_reaches_confirmed(self):
        record = self._packed()
        handover_id = record["handover_id"]
        self.assertEqual(record["status"], STATUS_PACKED)
        record = self.manager.bind(handover_id, self.seed["new_worker"], actor="hr")
        self.assertEqual(record["status"], STATUS_BOUND)
        self.assertEqual(record["new_worker_id"], self.seed["new_worker"])
        record = self.manager.transfer(handover_id, actor="hr")
        self.assertEqual(record["status"], STATUS_TRANSFERRED)
        record = self.manager.confirm(handover_id, actor=self.seed["new_worker"])
        self.assertEqual(record["status"], STATUS_CONFIRMED)
        self.assertTrue(record["acceptance"]["confirmed_at"])
        states = [item["to"] for item in record["transitions"]]
        self.assertEqual(
            states,
            [
                STATUS_TRIGGERED,
                STATUS_PACKED,
                STATUS_BOUND,
                STATUS_TRANSFERRED,
                STATUS_CONFIRMED,
            ],
        )

    def test_paused_trigger_is_supported(self):
        record = self._packed(TRIGGER_PAUSED)
        self.assertEqual(record["trigger"]["type"], TRIGGER_PAUSED)
        self.assertEqual(record["status"], STATUS_PACKED)

    def test_transfer_before_bind_rejected(self):
        record = self._packed()
        with self.assertRaises(HandoverError) as ctx:
            self.manager.transfer(record["handover_id"], actor="hr")
        self.assertEqual(ctx.exception.reason, "handover_invalid_state")

    def test_confirm_before_transfer_rejected(self):
        record = self._packed()
        self.manager.bind(record["handover_id"], self.seed["new_worker"], actor="hr")
        with self.assertRaises(HandoverError) as ctx:
            self.manager.confirm(record["handover_id"], actor=self.seed["new_worker"])
        self.assertEqual(ctx.exception.reason, "handover_invalid_state")

    def test_pack_after_bind_rejected(self):
        record = self._packed()
        self.manager.bind(record["handover_id"], self.seed["new_worker"], actor="hr")
        with self.assertRaises(HandoverError) as ctx:
            self.manager.pack(record["handover_id"])
        self.assertEqual(ctx.exception.reason, "handover_invalid_state")

    def test_incomplete_package_refuses_binding(self):
        store = HandoverStore(self.env["base_dir"] + "/empty")
        manager = HandoverManager(
            store=store,
            catalog=HandoverCatalog.load(support.HANDOVER_CONFIG_PATH),
            identity_registry=self.env["identity"],
            now_fn=HandoverClock(),
            git_sha=lambda: HANDOVER_GIT_SHA,
            default_doc_version=HANDOVER_DOC_VERSION,
        )
        record = manager.trigger(
            self.seed["old_worker"], TRIGGER_EXITED, actor="hr"
        )
        record = manager.pack(record["handover_id"])
        self.assertEqual(record["status"], STATUS_INCOMPLETE)
        with self.assertRaises(HandoverError) as ctx:
            manager.bind(record["handover_id"], self.seed["new_worker"], actor="hr")
        self.assertEqual(ctx.exception.reason, "handover_incomplete")

    def test_bind_rejects_exited_new_member(self):
        from evilswe.identity.constants import STATUS_EXITED

        exited = self.env["identity"].create(
            attributes=support.sample_attributes(), label="已退出成员"
        )
        self.env["identity"].transition(exited.worker_id, "started")
        self.env["identity"].transition(exited.worker_id, STATUS_EXITED)
        record = self._packed()
        with self.assertRaises(HandoverError) as ctx:
            self.manager.bind(record["handover_id"], exited.worker_id, actor="hr")
        self.assertEqual(ctx.exception.reason, "handover_invalid_worker")

    def test_bind_rejects_same_member(self):
        record = self._packed()
        with self.assertRaises(HandoverError) as ctx:
            self.manager.bind(record["handover_id"], self.seed["old_worker"], actor="hr")
        self.assertEqual(ctx.exception.reason, "handover_invalid_worker")

    def test_confirm_survives_experience_append_failure_with_warning(self):
        # 经验追加失败不得静默吞掉：确认仍完成，但必须留 WARNING 证据
        record = self._packed()
        handover_id = record["handover_id"]
        self.manager.bind(handover_id, self.seed["new_worker"], actor="hr")
        self.manager.transfer(handover_id, actor="hr")
        from evilswe.identity.errors import IdentityError, REASON_WORKER_NOT_FOUND

        with mock.patch.object(
            self.env["identity"],
            "append_experience",
            side_effect=IdentityError(REASON_WORKER_NOT_FOUND, "经验追加失败"),
        ):
            with self.assertLogs("evilswe.handover", level="WARNING") as captured:
                record = self.manager.confirm(handover_id, actor=self.seed["new_worker"])
        self.assertEqual(record["status"], STATUS_CONFIRMED)
        self.assertTrue(
            any(
                "handover_experience_append_failed" in line
                for line in captured.output
            )
        )

    def test_missing_handover_reported(self):
        with self.assertRaises(HandoverError) as ctx:
            self.manager.get("ho_" + "0" * 32)
        self.assertEqual(ctx.exception.reason, "handover_not_found")

    def _manager_without_identity(self, name):
        # 不装配 IdentityRegistry：验证身份 ID 类型校验不被「未装配」旁路
        return HandoverManager(
            store=HandoverStore(self.env["base_dir"] + "/" + name),
            catalog=HandoverCatalog.load(support.HANDOVER_CONFIG_PATH),
            task_registry=self.env["task_registry"],
            checkpoint_manager=self.env["checkpoint"],
            memory_manager=self.env["memory"],
            context_manager=self.env["context"],
            blackboard=self.env["blackboard"],
            organization_manager=self.env["organization"],
            artifacts=self.env["artifacts"],
            now_fn=HandoverClock(),
            git_sha=lambda: HANDOVER_GIT_SHA,
            default_doc_version=HANDOVER_DOC_VERSION,
        )

    def test_trigger_rejects_non_string_worker_without_identity_registry(self):
        manager = self._manager_without_identity("no-identity-trigger")
        with self.assertRaises(HandoverError) as ctx:
            manager.trigger(12345, TRIGGER_EXITED, actor="hr")
        self.assertEqual(ctx.exception.reason, "handover_invalid_worker")

    def test_bind_rejects_non_string_worker_without_identity_registry(self):
        manager = self._manager_without_identity("no-identity-bind")
        record = manager.trigger(self.seed["old_worker"], TRIGGER_EXITED, actor="hr")
        record = manager.pack(record["handover_id"])
        self.assertEqual(record["status"], STATUS_PACKED)
        with self.assertRaises(HandoverError) as ctx:
            manager.bind(record["handover_id"], ["not-a-string"], actor="hr")
        self.assertEqual(ctx.exception.reason, "handover_invalid_worker")


if __name__ == "__main__":
    unittest.main()