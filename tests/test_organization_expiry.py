"""临时工作小组到期撤销测试（ORG-007，注入时钟）。"""

import unittest

from support import make_organization_manager, make_temp_dir

from evilswe.organization import (
    ACTION_EXPIRE,
    STATUS_ACTIVE,
    STATUS_REVOKED,
    REASON_EXPIRED,
    OrganizationError,
)


class TemporaryGroupExpiryTest(unittest.TestCase):
    def setUp(self):
        self.manager = make_organization_manager(
            self, clock=lambda: "2026-12-19T00:00:00+00:00"
        )
        self.department = self.manager.create_department(
            "交付部门", ["交付"], object_id="dept_ops"
        )

    def test_purge_before_expiry_is_noop(self):
        group = self.manager.create_group(
            "未到期小组",
            ["临时任务"],
            object_id="grp_future",
            parent_department=self.department["object_id"],
            expires_at="2026-12-31T00:00:00+00:00",
        )
        self.assertEqual(self.manager.purge_expired("2026-12-30T23:59:59+00:00"), [])
        self.assertEqual(
            self.manager.get(group["object_id"])["status"], STATUS_ACTIVE
        )

    def test_purge_expired_revokes_and_records_event(self):
        group = self.manager.create_group(
            "到期小组",
            ["临时任务"],
            object_id="grp_expired",
            parent_department=self.department["object_id"],
            expires_at="2026-12-20T00:00:00+00:00",
        )
        expired = self.manager.purge_expired("2026-12-20T00:00:00+00:00")
        self.assertEqual([record["object_id"] for record in expired], [group["object_id"]])
        loaded = self.manager.get(group["object_id"])
        self.assertEqual(loaded["status"], STATUS_REVOKED)
        self.assertEqual(loaded["version"], 2)

        log = self.manager.operation_log()
        self.assertEqual(log[-1]["action"], ACTION_EXPIRE)
        self.assertEqual(log[-1]["reason"], REASON_EXPIRED)
        self.assertEqual(log[-1]["actor"], "organization")

    def test_purge_is_idempotent(self):
        self.manager.create_group(
            "到期小组2",
            ["临时任务"],
            object_id="grp_expired2",
            parent_department=self.department["object_id"],
            expires_at="2026-12-20T00:00:00+00:00",
        )
        self.assertEqual(len(self.manager.purge_expired("2026-12-21T00:00:00+00:00")), 1)
        self.assertEqual(self.manager.purge_expired("2026-12-22T00:00:00+00:00"), [])

    def test_naive_expires_at_rejected_at_validation(self):
        """R2：无时区时间戳不得通过校验（否则 purge_expired 比较时抛 TypeError）。"""
        with self.assertRaises(OrganizationError) as ctx:
            self.manager.create_group(
                "无时区小组",
                ["临时任务"],
                object_id="grp_naive",
                parent_department=self.department["object_id"],
                expires_at="2027-01-01T00:00:00",
            )
        self.assertEqual(ctx.exception.reason, "invalid_field")
        self.assertEqual(
            [record["object_id"] for record in self.manager.snapshot(include_revoked=True)],
            ["dept_ops"],
        )

    def test_purge_expired_with_naive_now_raises_organization_error(self):
        """R2：now 无时区时给稳定原因码，不泄漏 TypeError。"""
        self.manager.create_group(
            "到期小组3",
            ["临时任务"],
            object_id="grp_expired3",
            parent_department=self.department["object_id"],
            expires_at="2026-12-20T00:00:00+00:00",
        )
        with self.assertRaises(OrganizationError) as ctx:
            self.manager.purge_expired(now="2026-12-21T00:00:00")
        self.assertEqual(ctx.exception.reason, "invalid_field")
        self.assertEqual(
            self.manager.get("grp_expired3")["status"], STATUS_ACTIVE
        )

    def test_permanent_group_not_purged(self):
        group = self.manager.create_group(
            "常设小组",
            ["长期任务"],
            object_id="grp_permanent",
            parent_department=self.department["object_id"],
        )
        self.assertEqual(self.manager.purge_expired("2030-01-01T00:00:00+00:00"), [])
        self.assertEqual(
            self.manager.get(group["object_id"])["status"], STATUS_ACTIVE
        )


if __name__ == "__main__":
    unittest.main()