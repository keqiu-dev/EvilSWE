"""部门/小组创建、调整、撤销与操作日志测试（ORG-001 / ORG-006 / NFR-006）。"""

import unittest

from support import (
    make_identity_at,
    make_organization_manager,
    make_organization_workers,
    make_temp_dir,
)

from evilswe.organization import (
    ACTION_ADJUST,
    ACTION_CREATE,
    ACTION_REVOKE,
    KIND_DEPARTMENT,
    KIND_GROUP,
    STATUS_ACTIVE,
    STATUS_REVOKED,
    OrganizationError,
    OrganizationStore,
)
from evilswe.organization.manager import OrganizationManager


class OrganizationManagerTest(unittest.TestCase):
    def setUp(self):
        self.base = make_temp_dir(self)
        self.identity = make_identity_at(self.base)
        self.workers = make_organization_workers(self.identity, 3)
        self.manager = make_organization_manager(
            self, identity_registry=self.identity, base_dir=self.base
        )

    def test_create_department_persists_and_reads_back(self):
        record = self.manager.create_department(
            "平台部门",
            ["平台构件实现"],
            decision_authority=["技术选型"],
            members=[self.workers[0]],
            lead_worker_id=self.workers[0],
            actor="hr-agent",
            reason="initial org",
        )
        self.assertEqual(record["kind"], KIND_DEPARTMENT)
        self.assertTrue(record["object_id"].startswith("dept_"))
        self.assertEqual(record["version"], 1)

        reopened = OrganizationManager(
            store=OrganizationStore(self.base),
            catalog=self.manager.catalog,
            identity_registry=self.identity,
            git_sha=lambda: "test-sha",
        )
        loaded = reopened.get(record["object_id"])
        self.assertEqual(loaded["name"], "平台部门")
        self.assertEqual(loaded["status"], STATUS_ACTIVE)

    def test_duplicate_object_id_rejected(self):
        self.manager.create_department("部门A", ["职责"], object_id="dept_dup")
        with self.assertRaises(OrganizationError) as ctx:
            self.manager.create_department("部门B", ["职责"], object_id="dept_dup")
        self.assertEqual(ctx.exception.reason, "duplicate_object")

    def test_create_group_requires_existing_parent(self):
        with self.assertRaises(OrganizationError) as ctx:
            self.manager.create_group(
                "无主小组", ["职责"], object_id="grp_orphan", parent_department="dept_none"
            )
        self.assertEqual(ctx.exception.reason, "object_not_found")

    def test_adjust_increments_version_and_records_log(self):
        record = self.manager.create_department(
            "需求部门", ["需求分析"], object_id="dept_req", members=[self.workers[0]]
        )
        adjusted = self.manager.adjust(
            record["object_id"],
            {"name": "需求与规格部门", "responsibilities": ["需求分析", "规格编写"]},
            actor="arch-agent",
            reason="职责调整",
        )
        self.assertEqual(adjusted["version"], 2)
        self.assertEqual(adjusted["name"], "需求与规格部门")
        self.assertEqual(len(adjusted["responsibilities"]), 2)

        log = self.manager.operation_log()
        self.assertEqual([e["action"] for e in log], [ACTION_CREATE, ACTION_ADJUST])
        adjust_entry = log[-1]
        self.assertEqual(adjust_entry["object_version"], 2)
        self.assertEqual(adjust_entry["actor"], "arch-agent")
        self.assertEqual(adjust_entry["reason"], "职责调整")
        self.assertEqual(adjust_entry["before"]["name"], "需求部门")
        self.assertEqual(adjust_entry["after"]["name"], "需求与规格部门")

    def test_adjust_rejects_locked_field(self):
        record = self.manager.create_department("部门C", ["职责"], object_id="dept_lock")
        with self.assertRaises(OrganizationError):
            self.manager.adjust(record["object_id"], {"object_id": "dept_other"})

    def test_adjust_rejects_member_over_limit(self):
        record = self.manager.create_department(
            "小组D", ["职责"], object_id="dept_limit", members=[self.workers[0]]
        )
        with self.assertRaises(OrganizationError):
            self.manager.adjust(
                record["object_id"],
                {"members": [self.workers[0], self.workers[1]], "member_limit": 1},
            )

    def test_revoke_excludes_from_snapshot_and_blocks_adjust(self):
        record = self.manager.create_department("待撤销部门", ["职责"], object_id="dept_gone")
        revoked = self.manager.revoke(record["object_id"], actor="owner", reason="组织重排")
        self.assertEqual(revoked["status"], STATUS_REVOKED)
        self.assertEqual(revoked["version"], 2)
        self.assertEqual(revoked["object_id"] if "object_id" in revoked else record["object_id"], record["object_id"])
        self.assertEqual(self.manager.snapshot(), [])
        self.assertEqual(len(self.manager.snapshot(include_revoked=True)), 1)
        with self.assertRaises(OrganizationError) as ctx:
            self.manager.adjust(record["object_id"], {"name": "复活"})
        self.assertEqual(ctx.exception.reason, "already_revoked")
        with self.assertRaises(OrganizationError):
            self.manager.revoke(record["object_id"])

    def test_revoke_department_with_active_child_rejected(self):
        self.manager.create_department(
            "父部门", ["统筹"], object_id="dept_parent"
        )
        self.manager.create_group(
            "子小组", ["执行"], object_id="grp_parent_child",
            parent_department="dept_parent",
        )
        with self.assertRaises(OrganizationError) as ctx:
            self.manager.revoke("dept_parent")
        self.assertEqual(ctx.exception.reason, "has_active_children")
        self.assertEqual(self.manager.get("dept_parent")["status"], STATUS_ACTIVE)

        self.manager.revoke("grp_parent_child")
        self.assertEqual(
            self.manager.revoke("dept_parent")["status"], STATUS_REVOKED
        )

    def test_operation_log_binds_actor_version_timestamp_and_git_sha(self):
        record = self.manager.create_department(
            "日志部门", ["职责"], object_id="dept_log", actor="hr-agent", reason="create"
        )
        self.manager.revoke(record["object_id"], actor="owner", reason="cleanup")
        for entry in self.manager.operation_log():
            self.assertTrue(entry["actor"])
            self.assertGreaterEqual(entry["object_version"], 1)
            self.assertTrue(entry["at"].endswith("+00:00"))
            self.assertEqual(entry["git_sha"], "test-sha")
            self.assertIn("config", entry["evidence"])
            self.assertEqual(entry["kind"], KIND_DEPARTMENT)

    def test_at_least_ten_departments_and_groups_coexist(self):
        catalog = self.manager.catalog
        for index, spec in enumerate(catalog.initial_departments):
            self.manager.create_department(
                spec["name"],
                spec["responsibilities"],
                object_id=spec["id"],
                decision_authority=spec.get("decision_authority", []),
                member_limit=spec.get("member_limit", 8),
                actor="hr-agent",
            )
        for index, spec in enumerate(catalog.sample_groups):
            self.manager.create_group(
                spec["name"],
                spec["responsibilities"],
                object_id=spec["id"],
                parent_department=spec.get("parent_department"),
                decision_authority=spec.get("decision_authority", []),
                expires_at=spec.get("expires_at"),
                actor="pm-agent",
            )
        for index in range(3):
            self.manager.create_group(
                "临时小组%d" % (index + 1),
                ["临时任务"],
                object_id="grp_temp_%d" % (index + 1),
                parent_department="dept_software",
            )
        snapshot = self.manager.snapshot()
        self.assertGreaterEqual(len(snapshot), 10)
        kinds = {record["kind"] for record in snapshot}
        self.assertEqual(kinds, {KIND_DEPARTMENT, KIND_GROUP})


if __name__ == "__main__":
    unittest.main()