"""成员表与身份属性同步测试（ORG-002 / ORG-003，复用 identity 公共 API）。"""

import unittest

from support import (
    make_identity_at,
    make_organization_manager,
    make_organization_workers,
    make_temp_dir,
)

from evilswe.organization import KIND_DEPARTMENT, KIND_GROUP


class MemberIdentitySyncTest(unittest.TestCase):
    def setUp(self):
        self.base = make_temp_dir(self)
        self.identity = make_identity_at(self.base)
        self.workers = make_organization_workers(self.identity, 3)
        self.manager = make_organization_manager(
            self, identity_registry=self.identity, base_dir=self.base
        )

    def test_department_membership_syncs_department_attribute(self):
        record = self.manager.create_department(
            "软件部门",
            ["实现"],
            object_id="dept_sw",
            members=[self.workers[0]],
            lead_worker_id=self.workers[0],
            actor="hr-agent",
            reason="入职配置",
        )
        self.assertEqual(record["kind"], KIND_DEPARTMENT)
        attrs = self.identity.get_attributes(self.workers[0], ["department"])
        self.assertEqual(attrs["department"], "软件部门")
        profile = self.identity.get(self.workers[0])
        last_change = profile.attribute_changes[-1]
        self.assertEqual(last_change["actor"], "hr-agent")
        self.assertEqual(last_change["reason"], "入职配置")

    def test_group_membership_syncs_role_attribute(self):
        group = self.manager.create_group(
            "平台组",
            ["平台构件"],
            object_id="grp_platform",
            members=[self.workers[1]],
            lead_worker_id=self.workers[1],
        )
        self.assertEqual(group["kind"], KIND_GROUP)
        attrs = self.identity.get_attributes(self.workers[1], ["role"])
        self.assertEqual(attrs["role"], "平台组")

    def test_adjust_members_updates_new_members(self):
        record = self.manager.create_department(
            "架构部门", ["架构"], object_id="dept_arch2", members=[self.workers[0]]
        )
        self.manager.adjust(
            record["object_id"], {"members": [self.workers[0], self.workers[2]]}
        )
        attrs = self.identity.get_attributes(self.workers[2], ["department"])
        self.assertEqual(attrs["department"], "架构部门")

    def test_unknown_member_rejected_without_persisting(self):
        with self.assertRaises(Exception) as ctx:
            self.manager.create_department(
                "坏部门",
                ["职责"],
                object_id="dept_bad",
                members=["wkr_" + "f" * 32],
            )
        self.assertEqual(getattr(ctx.exception, "reason", ""), "member_not_found")
        self.assertEqual(self.manager.snapshot(include_revoked=True), [])
        self.assertEqual(self.manager.operation_log(), [])


if __name__ == "__main__":
    unittest.main()