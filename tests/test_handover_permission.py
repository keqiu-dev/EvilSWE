"""权限移交与旧成员回收测试（Issue #30 / AC-04 越权用例 / ADR-0007）。

断言口径：移交后新成员获得旧成员权限、组织成员与负责人再绑定；旧成员权限被回收，
越权操作被拒并留证；移交前旧成员仍可执行其授权操作。
"""

import unittest

import support
from support import make_handover_env, seed_handover_env

from evilswe.handover import HandoverError, REASON_PERMISSION_DENIED, TRIGGER_EXITED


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
        self.env["identity"].update_attributes(
            self.seed["new_worker"], {"permission": ["review:read"]}, actor="hr"
        )
        self.manager.transfer(self.handover_id, actor="hr")
        permissions = set(self._permissions(self.seed["new_worker"]))
        self.assertIn("review:read", permissions)
        self.assertIn("repo:write", permissions)


if __name__ == "__main__":
    unittest.main()