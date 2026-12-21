"""权限移交与旧成员回收测试（Issue #30 / AC-04 越权用例 / ADR-0007）。

断言口径：移交后新成员获得旧成员权限、组织成员与负责人再绑定；旧成员权限被回收，
越权操作被拒并留证；移交前旧成员仍可执行其授权操作。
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
    REASON_PERMISSION_DENIED,
    TRIGGER_EXITED,
)
from evilswe.identity.errors import IdentityError, REASON_WORKER_NOT_FOUND
from evilswe.organization.errors import OrganizationError, REASON_LEAD_NOT_MEMBER


class HandoverPermissionTest(unittest.TestCase):
    def setUp(self):
        self.env = make_handover_env(self)
        self.seed = seed_handover_env(self.env)
        self.manager = self.env["handover"]
        record = self.manager.trigger(
            self.seed["old_worker"], TRIGGER_EXITED, actor="hr", reason="调岗"
        )
        self.handover_id = self.manager.pack(record["handover_id"])["handover_id"]
        self.manager.bind(self.handover_id, self.seed["new_worker"], actor="hr")

    def _permissions(self, worker_id):
        return self.env["identity"].get_attributes(worker_id, ["permission"])["permission"]

    def test_old_member_authorized_before_transfer(self):
        self.assertTrue(
            self.manager.authorize(
                self.handover_id, self.seed["old_worker"], "repo:write"
            )
        )

    def test_transfer_grants_new_and_revokes_old(self):
        old_permissions = self._permissions(self.seed["old_worker"])
        record = self.manager.transfer(self.handover_id, actor="hr")
        new_permissions = self._permissions(self.seed["new_worker"])
        self.assertEqual(set(new_permissions), set(old_permissions))
        self.assertEqual(record["transfer"]["granted_permissions"], sorted(old_permissions))
        self.assertEqual(self._permissions(self.seed["old_worker"]), [])
        self.assertEqual(
            sorted(record["transfer"]["revoked_permissions"]), sorted(old_permissions)
        )

    def test_old_member_denied_after_transfer(self):
        self.manager.transfer(self.handover_id, actor="hr")
        with self.assertRaises(HandoverError) as ctx:
            self.manager.authorize(
                self.handover_id, self.seed["old_worker"], "repo:write"
            )
        self.assertEqual(ctx.exception.reason, REASON_PERMISSION_DENIED)
        record = self.manager.get(self.handover_id)
        self.assertIn(
            "handover_legacy_permission_denied",
            [alert["code"] for alert in record["alerts"]],
        )

    def test_new_member_authorized_after_transfer(self):
        self.manager.transfer(self.handover_id, actor="hr")
        self.assertTrue(
            self.manager.authorize(
                self.handover_id, self.seed["new_worker"], "repo:write"
            )
        )

    def test_unauthorized_permission_denied(self):
        self.manager.transfer(self.handover_id, actor="hr")
        with self.assertRaises(HandoverError) as ctx:
            self.manager.authorize(
                self.handover_id, self.seed["new_worker"], "deploy:production"
            )
        self.assertEqual(ctx.exception.reason, REASON_PERMISSION_DENIED)

    def test_organization_membership_and_lead_rebound(self):
        self.manager.transfer(self.handover_id, actor="hr")
        department = self.env["organization"].get("dept_software")
        self.assertNotIn(self.seed["old_worker"], department["members"])
        self.assertIn(self.seed["new_worker"], department["members"])
        self.assertEqual(department["lead_worker_id"], self.seed["new_worker"])
        self.assertEqual(department["lead_history"][-1]["worker_id"], self.seed["new_worker"])
        roles = self.manager.get(self.handover_id)["transfer"]["organizations"]
        self.assertTrue(roles[0]["lead_transferred"])

    def test_transfer_merges_existing_new_member_permissions(self):
        original_old = sorted(self._permissions(self.seed["old_worker"]))
        self.env["identity"].update_attributes(
            self.seed["new_worker"], {"permission": ["review:read"]}, actor="hr"
        )
        self.manager.transfer(self.handover_id, actor="hr")
        permissions = set(self._permissions(self.seed["new_worker"]))
        self.assertIn("review:read", permissions)
        self.assertIn("repo:write", permissions)
        record = self.manager.get(self.handover_id)
        self.assertEqual(
            record["transfer"]["granted_permissions"],
            sorted(set(original_old) | {"review:read"}),
        )

    def test_transfer_fails_closed_when_old_permissions_unreadable(self):
        original_old = sorted(self._permissions(self.seed["old_worker"]))
        with mock.patch.object(
            self.env["identity"],
            "get_attributes",
            side_effect=IdentityError(REASON_WORKER_NOT_FOUND, "身份不可读"),
        ):
            with self.assertRaises(HandoverError) as ctx:
                self.manager.transfer(self.handover_id, actor="hr")
        self.assertEqual(ctx.exception.reason, "handover_identity_unavailable")
        record = self.manager.get(self.handover_id)
        self.assertEqual(record["status"], "bound")
        self.assertIsNone(record["transfer"])
        self.assertTrue(
            any(alert["code"] == "handover_transfer_failed" for alert in record["alerts"])
        )
        self.assertEqual(sorted(self._permissions(self.seed["old_worker"])), original_old)
        self.assertEqual(self._permissions(self.seed["new_worker"]), [])

    def test_transfer_fails_closed_when_new_permissions_unreadable(self):
        original_old = sorted(self._permissions(self.seed["old_worker"]))
        real = self.env["identity"].get_attributes

        def fake(worker_id, names=None):
            if worker_id == self.seed["new_worker"]:
                raise IdentityError(REASON_WORKER_NOT_FOUND, "身份不可读")
            return real(worker_id, names)

        with mock.patch.object(self.env["identity"], "get_attributes", side_effect=fake):
            with self.assertRaises(HandoverError) as ctx:
                self.manager.transfer(self.handover_id, actor="hr")
        self.assertEqual(ctx.exception.reason, "handover_identity_unavailable")
        record = self.manager.get(self.handover_id)
        self.assertEqual(record["status"], "bound")
        self.assertIsNone(record["transfer"])
        self.assertTrue(
            any(alert["code"] == "handover_transfer_failed" for alert in record["alerts"])
        )
        self.assertEqual(sorted(self._permissions(self.seed["old_worker"])), original_old)
        self.assertEqual(self._permissions(self.seed["new_worker"]), [])

    def test_transfer_fails_closed_when_organization_snapshot_fails(self):
        original_old = sorted(self._permissions(self.seed["old_worker"]))
        with mock.patch.object(
            self.env["organization"],
            "list_objects",
            side_effect=OrganizationError(REASON_LEAD_NOT_MEMBER, "组织读取失败"),
        ):
            with self.assertRaises(HandoverError) as ctx:
                self.manager.transfer(self.handover_id, actor="hr")
        self.assertEqual(ctx.exception.reason, "handover_organization_sync_failed")
        record = self.manager.get(self.handover_id)
        self.assertEqual(record["status"], "bound")
        self.assertIsNone(record["transfer"])
        alerts = [
            alert for alert in record["alerts"] if alert["code"] == "handover_transfer_failed"
        ]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["details"]["stage"], "snapshot_organizations")
        self.assertEqual(sorted(self._permissions(self.seed["old_worker"])), original_old)
        self.assertEqual(self._permissions(self.seed["new_worker"]), [])

    def test_transfer_rolls_back_when_organization_transfer_fails(self):
        original_old = sorted(self._permissions(self.seed["old_worker"]))
        with mock.patch.object(
            self.env["organization"],
            "assign_lead",
            side_effect=OrganizationError(REASON_LEAD_NOT_MEMBER, "负责人移交失败"),
        ):
            with self.assertRaises(HandoverError) as ctx:
                self.manager.transfer(self.handover_id, actor="hr")
        self.assertEqual(ctx.exception.reason, "handover_organization_sync_failed")
        record = self.manager.get(self.handover_id)
        self.assertEqual(record["status"], "bound")
        self.assertIsNone(record["transfer"])
        alerts = [
            alert for alert in record["alerts"] if alert["code"] == "handover_transfer_failed"
        ]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["details"]["rollback_errors"], [])
        department = self.env["organization"].get("dept_software")
        self.assertEqual(department["members"], [self.seed["old_worker"]])
        self.assertEqual(department["lead_worker_id"], self.seed["old_worker"])
        self.assertEqual(self._permissions(self.seed["new_worker"]), [])
        self.assertEqual(sorted(self._permissions(self.seed["old_worker"])), original_old)

    def test_transfer_skips_revoked_organization_object(self):
        # 已撤销组织对象仍保留成员表（撤销只改 status、不清 members）：
        # 移交若不分状态遍历，会对它调 adjust/assign_lead 抛 already_revoked，
        # 连带回滚已授予权限 → transfer 必然失败。
        organization = self.env["organization"]
        organization.revoke("dept_software", actor="hr", reason="部门撤销")
        revoked = organization.get("dept_software")
        self.assertIn(
            self.seed["old_worker"],
            revoked["members"],
            "复现前提：已撤销对象仍保留成员表",
        )
        old_permissions = sorted(self._permissions(self.seed["old_worker"]))
        record = self.manager.transfer(self.handover_id, actor="hr")
        self.assertEqual(record["status"], "transferred")
        self.assertEqual(record["transfer"]["organizations"], [])
        self.assertEqual(
            set(self._permissions(self.seed["new_worker"])), set(old_permissions)
        )
        self.assertEqual(self._permissions(self.seed["old_worker"]), [])
        after = organization.get("dept_software")
        self.assertEqual(after["members"], revoked["members"])
        self.assertEqual(after["lead_worker_id"], revoked["lead_worker_id"])
        self.assertEqual(after["status"], "revoked")

    def test_transfer_fails_closed_without_identity_registry(self):
        # 未装配 IdentityRegistry 时旧实现跳过授予/回收却照写 transfer 证据并迁移
        # transferred → 旧成员权限仍在、新成员为空（假成功）。必须 fail-closed 保持 bound。
        manager = self._manager_without_identity("no-identity-transfer")
        record = manager.trigger(self.seed["old_worker"], TRIGGER_EXITED, actor="hr")
        record = manager.pack(record["handover_id"])
        self.assertEqual(record["status"], "packed")
        handover_id = record["handover_id"]
        manager.bind(handover_id, self.seed["new_worker"], actor="hr")
        old_permissions = sorted(self._permissions(self.seed["old_worker"]))
        with self.assertRaises(HandoverError) as ctx:
            manager.transfer(handover_id, actor="hr")
        self.assertEqual(ctx.exception.reason, "handover_identity_unavailable")
        record = manager.get(handover_id)
        self.assertEqual(record["status"], "bound")
        self.assertIsNone(record["transfer"])
        alerts = [
            alert for alert in record["alerts"] if alert["code"] == "handover_transfer_failed"
        ]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["details"]["stage"], "require_identity_registry")
        self.assertEqual(sorted(self._permissions(self.seed["old_worker"])), old_permissions)
        self.assertEqual(self._permissions(self.seed["new_worker"]), [])
        department = self.env["organization"].get("dept_software")
        self.assertEqual(department["members"], [self.seed["old_worker"]])
        self.assertEqual(department["lead_worker_id"], self.seed["old_worker"])

    def _manager_without_identity(self, name):
        # 不装配 IdentityRegistry：验证权限移交 fail-closed（不得假成功）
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

    def test_transfer_rolls_back_when_revoke_fails(self):
        self.env["identity"].update_attributes(
            self.seed["new_worker"], {"permission": ["review:read"]}, actor="hr"
        )
        original_old = sorted(self._permissions(self.seed["old_worker"]))
        real = self.env["identity"].update_attributes

        def fake(worker_id, mapping, actor="kernel", reason=""):
            if worker_id == self.seed["old_worker"] and mapping == {"permission": []}:
                raise IdentityError(REASON_WORKER_NOT_FOUND, "权限回收写盘失败")
            return real(worker_id, mapping, actor=actor, reason=reason)

        with mock.patch.object(self.env["identity"], "update_attributes", side_effect=fake):
            with self.assertRaises(HandoverError) as ctx:
                self.manager.transfer(self.handover_id, actor="hr")
        self.assertEqual(ctx.exception.reason, "handover_identity_unavailable")
        record = self.manager.get(self.handover_id)
        self.assertEqual(record["status"], "bound")
        self.assertIsNone(record["transfer"])
        alerts = [
            alert for alert in record["alerts"] if alert["code"] == "handover_transfer_failed"
        ]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["details"]["rollback_errors"], [])
        department = self.env["organization"].get("dept_software")
        self.assertEqual(department["members"], [self.seed["old_worker"]])
        self.assertEqual(department["lead_worker_id"], self.seed["old_worker"])
        self.assertEqual(self._permissions(self.seed["new_worker"]), ["review:read"])
        self.assertEqual(sorted(self._permissions(self.seed["old_worker"])), original_old)


if __name__ == "__main__":
    unittest.main()