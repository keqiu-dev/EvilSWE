"""NFR 落点不变量：NFR-005 变更不重启内核、NFR-006 原子写与产物绑定、NFR-009 状态即时可见。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402


class NFR005NoRestartTest(unittest.TestCase):
    """验收标准 4：身份变更不触发微核重启（uptime 连续）。"""

    def setUp(self):
        self.registry = support.make_registry(self)
        self.worker = self.registry.create(attributes=support.sample_attributes())

    def test_identity_change_keeps_kernel_identity(self):
        pid_before = self.registry.kernel_pid
        started_before = self.registry.kernel_started_at
        uptime_before = self.registry.uptime_seconds()

        self.registry.update_attributes(
            self.worker.worker_id, {"department": "architecture"}, actor="hr"
        )
        self.registry.update_attributes(
            self.worker.worker_id, {"level": "P6"}, actor="hr"
        )
        self.registry.transition(self.worker.worker_id, "started")

        self.assertEqual(self.registry.kernel_pid, pid_before)
        self.assertEqual(self.registry.kernel_started_at, started_before)
        self.assertGreaterEqual(self.registry.uptime_seconds(), uptime_before)

    def test_change_visible_without_reload(self):
        self.registry.update_attributes(self.worker.worker_id, {"role": "tech-lead"})
        self.assertEqual(
            self.registry.get(self.worker.worker_id).attributes["role"], "tech-lead"
        )


class NFR006ConsistencyTest(unittest.TestCase):
    def setUp(self):
        self.base_dir = support.make_temp_dir(self)
        self.registry = support.make_registry(self, base_dir=self.base_dir)
        self.worker = self.registry.create(attributes=support.sample_attributes())

    def test_no_temporary_file_left_behind(self):
        self.registry.update_attributes(self.worker.worker_id, {"level": "P6"})
        leftovers = [n for n in os.listdir(self.base_dir) if n.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_failed_atomic_write_keeps_previous_profile_intact(self):
        """故障注入：写到一半失败时，磁盘上的档案必须仍是完整可解析的旧版本。"""
        from unittest import mock

        from evilswe.identity.errors import REASON_STORE_ERROR, IdentityError

        before = self.registry.store.load(self.worker.worker_id)
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(IdentityError) as ctx:
                self.registry.store.save(dict(before, status="started"))
            self.assertEqual(ctx.exception.reason, REASON_STORE_ERROR)

        self.assertEqual(self.registry.store.load(self.worker.worker_id), before)
        leftovers = [n for n in os.listdir(self.base_dir) if n.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_unserializable_value_becomes_store_error(self):
        """序列化失败同样归并为 store_error，且不遗留临时文件。"""
        from evilswe.identity.errors import REASON_STORE_ERROR, IdentityError

        before = self.registry.store.load(self.worker.worker_id)
        broken = dict(before)
        broken["attributes"] = dict(before["attributes"], memory={"ns": object()})
        with self.assertRaises(IdentityError) as ctx:
            self.registry.store.save(broken)
        self.assertEqual(ctx.exception.reason, REASON_STORE_ERROR)

        self.assertEqual(self.registry.store.load(self.worker.worker_id), before)
        leftovers = [n for n in os.listdir(self.base_dir) if n.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_listing_matches_stored_profiles(self):
        """档案清单由目录派生：每个列出的身份都能读回，不会出现漏登记的游离档案。"""
        second = self.registry.create(attributes=support.sample_attributes())
        ids = self.registry.list_worker_ids()
        self.assertEqual(ids, sorted([self.worker.worker_id, second.worker_id]))
        for wid in ids:
            self.assertTrue(os.path.isfile(os.path.join(self.base_dir, "%s.json" % wid)))
            self.assertIsNotNone(self.registry.store.load(wid))

    def test_artifact_refs_required_shape(self):
        entry = self.registry.append_experience(
            self.worker.worker_id,
            task_id="T-1",
            status="done",
            artifact_refs=[{"git_sha": "c" * 40, "doc_version": "v1.0"}],
        )
        self.assertEqual(entry["artifact_refs"][0]["git_sha"], "c" * 40)


class NFR009ObservabilityTest(unittest.TestCase):
    """NFR-009：状态变化写盘即读回一致，拒绝必带原因码。"""

    def setUp(self):
        self.registry = support.make_registry(self)
        self.worker = self.registry.create(attributes=support.sample_attributes())

    def test_status_change_visible_immediately(self):
        self.registry.transition(self.worker.worker_id, "started")
        restarted = support.make_registry(self, base_dir=self.registry.store.base_dir)
        self.assertEqual(restarted.get(self.worker.worker_id).status, "started")

    def test_transition_audit_has_timestamp_and_reason(self):
        entry = self.registry.transition(
            self.worker.worker_id, "started", actor="scheduler", reason="任务派发"
        )
        self.assertEqual(entry["actor"], "scheduler")
        self.assertEqual(entry["reason"], "任务派发")
        self.assertRegex(entry["at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")

    def test_rejection_carries_reason_code(self):
        from evilswe.identity.errors import (
            REASON_ILLEGAL_TRANSITION,
            REASON_TERMINAL_STATE,
            IdentityError,
        )

        # 非退出源请求回收：非法迁移
        with self.assertRaises(IdentityError) as ctx:
            self.registry.transition(self.worker.worker_id, "reclaimed")
        self.assertEqual(ctx.exception.reason, REASON_ILLEGAL_TRANSITION)

        # 退出并回收后进入终态：再迁移按终态拒绝
        self.registry.transition(self.worker.worker_id, "started")
        self.registry.transition(self.worker.worker_id, "exited")
        self.registry.transition(self.worker.worker_id, "reclaimed")
        with self.assertRaises(IdentityError) as ctx:
            self.registry.transition(self.worker.worker_id, "started")
        self.assertEqual(ctx.exception.reason, REASON_TERMINAL_STATE)


if __name__ == "__main__":
    unittest.main()