"""SOUL 热更新：任务步间隙加载新版本，不重启微核（NFR-005，验收项 3、5）。

口径（M2 出口判据 ⑤ 构件级能力）：
- 仅替换 SOUL（修订落盘）后，SoulRegistry 的 pid / kernel_started_at 不变，
  uptime 单调连续；
- 运行中的任务步循环不中断（状态记录连续）；
- 新版本在任务步间隙经 reload_if_newer / load_current 生效。
"""

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

GIT_SHA = "0123456789abcdef0123456789abcdef01234567"


class SoulHotReloadTest(unittest.TestCase):
    def setUp(self):
        self.identity = support.make_registry(self)
        self.worker = self.identity.create(
            attributes=support.sample_attributes(), label="SOUL-热更新-Worker"
        )
        self.soul_dir = support.make_temp_dir(self)
        self.registry = support.make_soul_registry(
            self, self.identity, base_dir=self.soul_dir
        )
        self.registry.install(
            self.worker.worker_id,
            header=support.sample_header(),
            body="v1 正文：按初级职责执行。",
            revision_by="org-admin",
            git_sha=GIT_SHA,
        )

    def revise_to_v2(self):
        return self.registry.revise(
            self.worker.worker_id,
            header={"job_responsibilities": "v2 职责：接管 SOUL 构件与版本演进"},
            body="v2 正文：按新职责执行。",
            revision_reason="岗位职责调整（热更新演练）",
            revision_by="hr-bot",
            git_sha="89abcdef0123456789abcdef0123456789abcdef",
        )

    def test_reload_if_newer_returns_none_when_unchanged(self):
        doc = self.registry.reload_if_newer(self.worker.worker_id, since_version=1)
        self.assertIsNone(doc)

    def test_reload_if_newer_returns_new_version_after_revision(self):
        self.revise_to_v2()
        doc = self.registry.reload_if_newer(self.worker.worker_id, since_version=1)
        self.assertIsNotNone(doc)
        self.assertEqual(doc.version, 2)
        self.assertEqual(doc.header["job_responsibilities"], "v2 职责：接管 SOUL 构件与版本演进")

    def test_reload_if_newer_stale_since_version_reloads_current(self):
        """落后的 since_version（错过多次间隙）也回到当前链尾。"""
        self.revise_to_v2()
        doc = self.registry.reload_if_newer(self.worker.worker_id, since_version=0)
        self.assertEqual(doc.version, 2)

    def test_hot_reload_task_loop_uptime_continuous(self):
        """NFR-005：修订落盘后任务步循环继续，pid 不变、uptime 单调、任务不中断。"""
        pid_before = self.registry.kernel_pid
        started_before = self.registry.kernel_started_at
        uptime_before = self.registry.uptime_seconds()

        task_steps = []
        loaded_versions = []
        for step in range(1, 6):
            # 任务步执行：按当前 SOUL 声明记录一步（任务状态连续）
            task_steps.append("step-%d-running" % step)
            if step == 3:
                # 第 3 步进行中发生外部修订（模拟「运行中替换 SOUL」）
                self.revise_to_v2()
                task_steps.append("step-%d-revision-applied" % step)
            # 任务步间隙：热加载（不重启、不中断循环）
            doc = self.registry.load_current(self.worker.worker_id)
            loaded_versions.append(doc.version)
            time.sleep(0.01)

        pid_after = self.registry.kernel_pid
        started_after = self.registry.kernel_started_at
        uptime_after = self.registry.uptime_seconds()

        self.assertEqual(pid_before, pid_after, "热更新不得触发微核重启（pid 不变）")
        self.assertEqual(started_before, started_after)
        self.assertGreaterEqual(uptime_after, uptime_before, "uptime 必须单调连续")
        self.assertEqual(loaded_versions, [1, 1, 2, 2, 2], "新版本在第 3 步后间隙生效")
        self.assertEqual(
            [s for s in task_steps if s.endswith("-running")],
            ["step-%d-running" % i for i in range(1, 6)],
            "五个任务步全部连续完成（任务不中断）",
        )

    def test_identity_pointer_follows_hot_reload(self):
        """热加载后身份读取 API 返回的引用同步到新版本（下游按统一版本号标识）。"""
        self.revise_to_v2()
        self.registry.load_current(self.worker.worker_id)
        reference = self.identity.get_soul_reference(self.worker.worker_id)
        self.assertEqual(reference["version"], 2)

    def test_reload_unknown_worker_rejected(self):
        with self.assertRaises(Exception):
            self.registry.reload_if_newer(
                "wkr_0123456789abcdef0123456789abcdef", since_version=1
            )

    def test_reload_rejects_non_integer_since_version(self):
        with self.assertRaises(Exception) as ctx:
            self.registry.reload_if_newer(self.worker.worker_id, since_version="1")
        self.assertEqual(ctx.exception.reason, "soul_store_error")


if __name__ == "__main__":
    unittest.main()
