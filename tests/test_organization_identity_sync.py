"""成员表与身份属性同步测试（ORG-002 / ORG-003，复用 identity 公共 API）。"""

import unittest

from support import (
    make_identity_at,
    make_organization_manager,
    make_organization_workers,
    make_temp_dir,
)

from evilswe.organization import KIND_DEPARTMENT, KIND_GROUP, OrganizationError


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


class MemberUnbindRollbackTest(unittest.TestCase):
    """R1：成员移出 / 对象撤销后，身份 department、role 必须回滚（双写一致）。"""

    def setUp(self):
        self.base = make_temp_dir(self)
        self.identity = make_identity_at(self.base)
        self.workers = make_organization_workers(self.identity, 3)
        self.manager = make_organization_manager(
            self, identity_registry=self.identity, base_dir=self.base
        )
        self.original_department = self.identity.get_attributes(
            self.workers[0], ["department"]
        )["department"]
        self.original_role = self.identity.get_attributes(self.workers[1], ["role"])[
            "role"
        ]

    def test_removed_member_department_restored(self):
        record = self.manager.create_department(
            "软件部门",
            ["实现"],
            object_id="dept_unbind",
            members=[self.workers[0], self.workers[1]],
        )
        self.manager.adjust(record["object_id"], {"members": [self.workers[1]]})
        self.assertEqual(
            self.identity.get_attributes(self.workers[0], ["department"])["department"],
            self.original_department,
        )
        self.assertEqual(
            self.identity.get_attributes(self.workers[1], ["department"])["department"],
            "软件部门",
        )

    def test_revoked_object_restores_all_member_attributes(self):
        record = self.manager.create_group(
            "临时小组",
            ["专项"],
            object_id="grp_unbind",
            members=[self.workers[1], self.workers[2]],
        )
        self.manager.revoke(record["object_id"], actor="owner", reason="任务结束")
        for worker in (self.workers[1], self.workers[2]):
            self.assertEqual(
                self.identity.get_attributes(worker, ["role"])["role"],
                self.original_role,
            )
        self.assertEqual(self.manager.attribute_conflicts(), [])

    def test_expired_group_restores_member_attributes(self):
        manager = make_organization_manager(
            self,
            identity_registry=self.identity,
            base_dir=self.base,
            clock=lambda: "2026-12-19T00:00:00+00:00",
        )
        manager.create_group(
            "到期释绑小组",
            ["临时任务"],
            object_id="grp_unbind_expire",
            members=[self.workers[1]],
            expires_at="2026-12-20T00:00:00+00:00",
        )
        manager.purge_expired("2026-12-20T00:00:00+00:00")
        self.assertEqual(
            self.identity.get_attributes(self.workers[1], ["role"])["role"],
            self.original_role,
        )

    def test_removal_restores_next_active_owner(self):
        self.manager.create_group(
            "平台组", ["平台"], object_id="grp_first", members=[self.workers[1]]
        )
        self.manager.create_group(
            "数据组", ["数据"], object_id="grp_second", members=[self.workers[1]]
        )
        self.assertEqual(
            self.identity.get_attributes(self.workers[1], ["role"])["role"], "数据组"
        )
        self.manager.revoke("grp_second", actor="owner", reason="数据组撤销")
        self.assertEqual(
            self.identity.get_attributes(self.workers[1], ["role"])["role"], "平台组"
        )


class MemberAttributeConflictTest(unittest.TestCase):
    """R3：多小组并存时 role 为单值属性，覆盖必须被检测并留痕。"""

    def setUp(self):
        self.base = make_temp_dir(self)
        self.identity = make_identity_at(self.base)
        self.workers = make_organization_workers(self.identity, 3)
        self.manager = make_organization_manager(
            self, identity_registry=self.identity, base_dir=self.base
        )

    def test_overwrite_is_detected_and_recorded(self):
        self.manager.create_group(
            "平台组", ["平台"], object_id="grp_alpha", members=[self.workers[0]]
        )
        self.manager.create_group(
            "数据组", ["数据"], object_id="grp_beta", members=[self.workers[0]]
        )
        conflicts = self.manager.attribute_conflicts()
        self.assertEqual(len(conflicts), 1)
        entry = conflicts[0]
        self.assertEqual(entry["worker_id"], self.workers[0])
        self.assertEqual(entry["attribute"], "role")
        self.assertEqual(set(entry["objects"]), {"grp_alpha", "grp_beta"})
        self.assertEqual(entry["effective"], "grp_beta")

        log = self.manager.operation_log()
        recorded = log[-1]["conflicts"]
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["conflicting_objects"], ["grp_alpha"])
        self.assertEqual(recorded[0]["worker_id"], self.workers[0])

    def test_rename_non_last_occupier_keeps_effective_binding(self):
        """Required 回归：非末位占用者改名不得夺走单值身份属性。"""
        self.manager.create_group(
            "平台组", ["平台"], object_id="grp_a", members=[self.workers[0]]
        )
        self.manager.create_group(
            "数据组", ["数据"], object_id="grp_b", members=[self.workers[0]]
        )
        self.assertEqual(
            self.identity.get_attributes(self.workers[0], ["role"])["role"], "数据组"
        )

        self.manager.adjust("grp_a", {"name": "平台组-改名"})

        self.assertEqual(
            self.identity.get_attributes(self.workers[0], ["role"])["role"], "数据组"
        )
        conflicts = self.manager.attribute_conflicts()
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["effective"], "grp_b")
        self.assertEqual(conflicts[0]["values"], ["平台组-改名", "数据组"])

    def test_rename_last_occupier_updates_identity(self):
        self.manager.create_group(
            "平台组", ["平台"], object_id="grp_a", members=[self.workers[0]]
        )
        self.manager.create_group(
            "数据组", ["数据"], object_id="grp_b", members=[self.workers[0]]
        )
        self.manager.adjust("grp_b", {"name": "数据组-改名"})
        self.assertEqual(
            self.identity.get_attributes(self.workers[0], ["role"])["role"],
            "数据组-改名",
        )

    def test_reject_policy_refuses_overwrite(self):
        strict = make_organization_manager(
            self,
            identity_registry=self.identity,
            base_dir=self.base,
            conflict_policy="reject",
        )
        strict.create_group(
            "严格平台组", ["平台"], object_id="grp_strict_a", members=[self.workers[0]]
        )
        with self.assertRaises(OrganizationError) as ctx:
            strict.create_group(
                "严格数据组",
                ["数据"],
                object_id="grp_strict_b",
                members=[self.workers[0]],
            )
        self.assertEqual(ctx.exception.reason, "identity_attribute_conflict")
        self.assertEqual(
            [record["object_id"] for record in strict.snapshot(include_revoked=True)],
            ["grp_strict_a"],
        )
        self.assertEqual(
            self.identity.get_attributes(self.workers[0], ["role"])["role"],
            "严格平台组",
        )
        self.assertEqual(strict.attribute_conflicts(), [])


if __name__ == "__main__":
    unittest.main()