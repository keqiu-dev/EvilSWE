"""部门负责人机制测试（ADR-0007 固定指派 + 权责转移留痕，ORG-006）。"""

import unittest

from support import (
    make_identity_at,
    make_organization_manager,
    make_organization_workers,
    make_temp_dir,
)

from evilswe.organization import ACTION_ASSIGN_LEAD, OrganizationError


class DepartmentLeadTest(unittest.TestCase):
    def setUp(self):
        self.base = make_temp_dir(self)
        self.identity = make_identity_at(self.base)
        self.workers = make_organization_workers(self.identity, 3)
        self.manager = make_organization_manager(
            self, identity_registry=self.identity, base_dir=self.base
        )

    def test_assign_and_replace_lead_with_history(self):
        record = self.manager.create_department(
            "架构部门",
            ["架构决策"],
            object_id="dept_arch",
            members=self.workers[:2],
            lead_worker_id=self.workers[0],
            actor="owner",
        )
        updated = self.manager.assign_lead(
            record["object_id"], self.workers[1], actor="owner", reason="负责人轮换"
        )
        self.assertEqual(updated["lead_worker_id"], self.workers[1])
        self.assertEqual(updated["version"], 2)
        self.assertEqual(len(updated["lead_history"]), 1)
        entry = updated["lead_history"][0]
        self.assertEqual(entry["worker_id"], self.workers[1])
        self.assertEqual(entry["replaced"], self.workers[0])
        self.assertEqual(entry["actor"], "owner")

        log = self.manager.operation_log()
        self.assertEqual(log[-1]["action"], ACTION_ASSIGN_LEAD)
        self.assertEqual(log[-1]["before"]["lead_worker_id"], self.workers[0])
        self.assertEqual(log[-1]["after"]["lead_worker_id"], self.workers[1])

    def test_lead_must_be_member(self):
        record = self.manager.create_department(
            "质量部门", ["质量门禁"], object_id="dept_qa", members=[self.workers[0]]
        )
        with self.assertRaises(OrganizationError):
            self.manager.assign_lead(record["object_id"], self.workers[2])

    def test_lead_must_be_known_identity(self):
        with self.assertRaises(OrganizationError) as ctx:
            self.manager.create_department(
                "未知成员部门",
                ["职责"],
                object_id="dept_unknown",
                members=["wkr_" + "0" * 32],
                lead_worker_id="wkr_" + "0" * 32,
            )
        self.assertEqual(ctx.exception.reason, "member_not_found")
        self.assertEqual(self.manager.snapshot(include_revoked=True), [])

    def test_adjust_cannot_change_lead_directly(self):
        record = self.manager.create_department(
            "留痕部门",
            ["职责"],
            object_id="dept_lead_lock",
            members=self.workers[:2],
            lead_worker_id=self.workers[0],
            actor="owner",
        )
        with self.assertRaises(OrganizationError) as ctx:
            self.manager.adjust(
                record["object_id"],
                {"lead_worker_id": self.workers[1]},
                actor="hr-agent",
                reason="绕过 assign_lead 直改",
            )
        self.assertEqual(ctx.exception.reason, "invalid_field")
        reloaded = self.manager.get(record["object_id"])
        self.assertEqual(reloaded["lead_worker_id"], self.workers[0])
        self.assertEqual(reloaded["lead_history"], [])
        self.assertEqual(reloaded["version"], 1)
        self.assertEqual(
            [entry["action"] for entry in self.manager.operation_log()], ["create"]
        )

    def test_sync_failure_rolls_back_all_members(self):
        original_before = self.identity.get_attributes(self.workers[0], ["department"])[
            "department"
        ]
        failing = _FailingRegistry(self.identity, fail_on=self.workers[1])
        manager = make_organization_manager(
            self, identity_registry=failing, base_dir=self.base
        )
        with self.assertRaises(OrganizationError) as ctx:
            manager.create_department(
                "回滚部门",
                ["职责"],
                object_id="dept_rollback",
                members=[self.workers[0], self.workers[1]],
                lead_worker_id=self.workers[0],
            )
        self.assertEqual(ctx.exception.reason, "identity_sync_failed")
        self.assertEqual(
            self.identity.get_attributes(self.workers[0], ["department"])["department"],
            original_before,
        )
        self.assertEqual(manager.snapshot(include_revoked=True), [])
        self.assertEqual(manager.operation_log(), [])


class _FailingRegistry:
    """包装真实注册表，在指定成员的属性更新上失败，用于回滚路径测试。"""

    def __init__(self, registry, fail_on):
        self._registry = registry
        self._fail_on = fail_on

    def __getattr__(self, name):
        return getattr(self._registry, name)

    def update_attributes(self, worker_id, mapping, actor="kernel", reason=""):
        if worker_id == self._fail_on:
            raise RuntimeError("模拟身份同步失败")
        return self._registry.update_attributes(
            worker_id, mapping, actor=actor, reason=reason
        )


if __name__ == "__main__":
    unittest.main()