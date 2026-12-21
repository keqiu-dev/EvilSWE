"""权限移交与旧成员回收测试（Issue #30 / AC-04 越权用例 / ADR-0007）。

断言口径：移交后新成员获得旧成员权限、组织成员与负责人再绑定；旧成员权限被回收，
越权操作被拒并留证；移交前旧成员仍可执行其授权操作。
"""

import unittest
from unittest import mock

import support
from support import make_handover_env, seed_handover_env

from evilswe.handover import HandoverError, REASON_PERMISSION_DENIED, TRIGGER_EXITED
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