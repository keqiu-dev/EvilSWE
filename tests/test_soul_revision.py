"""SOUL 修订与防覆盖负向防护（验收项 2、4）。

修订：新版本号递增、增量合并、指针同步、修订元数据与 git sha 绑定。
负向：匿名覆盖历史版本拒绝、缺修订元数据拒绝、缺 git sha 拒绝。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.soul.errors import (  # noqa: E402
    REASON_ANONYMOUS_OVERWRITE,
    REASON_DUPLICATE_SOUL,
    REASON_MISSING_GIT_SHA,
    REASON_MISSING_REVISION_META,
    REASON_SOUL_NOT_FOUND,
    SoulError,
)

GIT_SHA = "0123456789abcdef0123456789abcdef01234567"


class SoulReviseTest(unittest.TestCase):
    def setUp(self):
        self.identity = support.make_registry(self)
        self.worker = self.identity.create(
            attributes=support.sample_attributes(), label="SOUL-修订-Worker"
        )
        self.soul_dir = support.make_temp_dir(self)
        self.registry = support.make_soul_registry(
            self, self.identity, base_dir=self.soul_dir
        )
        self.registry.install(
            self.worker.worker_id,
            header=support.sample_header(),
            body="初版正文：维护身份构件。",
            revision_by="org-admin",
            git_sha=GIT_SHA,
        )

    def revise_default(self, **overrides):
        kwargs = dict(
            header=None,
            body=None,
            revision_reason="岗位职责调整：接管 SOUL 构件",
            revision_by="hr-bot",
            git_sha="89abcdef0123456789abcdef0123456789abcdef",
        )
        kwargs.update(overrides)
        return self.registry.revise(self.worker.worker_id, **kwargs)

    def test_revise_increments_version_and_appends(self):
        doc = self.revise_default()
        self.assertEqual(doc.version, 2)
        self.assertEqual(self.registry.load_current(self.worker.worker_id).version, 2)

    def test_revise_merges_header_incrementally(self):
        """增量修订：未提供的头部字段沿用当前版本。"""
        doc = self.revise_default(
            header={"job_responsibilities": "维护 SOUL 构件与版本演进"}
        )
        self.assertEqual(doc.header["job_responsibilities"], "维护 SOUL 构件与版本演进")
        self.assertEqual(doc.header["who_am_i"], support.sample_header()["who_am_i"])

    def test_revise_updates_body_when_provided(self):
        doc = self.revise_default(body="修订后正文：维护 SOUL 与版本演进构件。")
        self.assertEqual(doc.body, "修订后正文：维护 SOUL 与版本演进构件。")
        again = self.revise_default()
        self.assertEqual(again.body, doc.body, "body 未提供时沿用当前版本")

    def test_revise_binds_metadata_and_git_sha(self):
        doc = self.revise_default()
        self.assertEqual(doc.revision_reason, "岗位职责调整：接管 SOUL 构件")
        self.assertEqual(doc.revision_by, "hr-bot")
        self.assertEqual(doc.git_sha, "89abcdef0123456789abcdef0123456789abcdef")
        self.assertTrue(doc.created_at)

    def test_revise_syncs_identity_pointer(self):
        self.revise_default()
        reference = self.identity.get_soul_reference(self.worker.worker_id)
        self.assertEqual(reference["version"], 2)
        self.assertEqual(reference["ref"], "soul://%s" % self.worker.worker_id)

    def test_revise_missing_reason_rejected(self):
        with self.assertRaises(SoulError) as ctx:
            self.revise_default(revision_reason="  ")
        self.assertEqual(ctx.exception.reason, REASON_MISSING_REVISION_META)

    def test_revise_missing_by_rejected(self):
        with self.assertRaises(SoulError) as ctx:
            self.revise_default(revision_by=None)
        self.assertEqual(ctx.exception.reason, REASON_MISSING_REVISION_META)

    def test_revise_missing_git_sha_rejected(self):
        """每版本必绑定 git sha（NFR-006）：显式/环境/git 三路全空 → 拒绝。"""
        env_key = "EVILSWE_GIT_SHA"
        original = os.environ.pop(env_key, None)
        try:
            # 临时把 REPO_ROOT 指向非 git 目录，使 rev-parse 兜底也失败
            import evilswe.soul.registry as registry_module

            original_root = registry_module.REPO_ROOT
            registry_module.REPO_ROOT = support.make_temp_dir(self)
            try:
                with self.assertRaises(SoulError) as ctx:
                    self.revise_default(git_sha=None)
                self.assertEqual(ctx.exception.reason, REASON_MISSING_GIT_SHA)
            finally:
                registry_module.REPO_ROOT = original_root
        finally:
            if original is not None:
                os.environ[env_key] = original

    def test_revise_unknown_worker_rejected(self):
        with self.assertRaises(SoulError) as ctx:
            self.registry.revise(
                "wkr_0123456789abcdef0123456789abcdef",
                header=None,
                body=None,
                revision_reason="r",
                revision_by="b",
                git_sha=GIT_SHA,
            )
        self.assertEqual(ctx.exception.reason, REASON_SOUL_NOT_FOUND)

    def test_anonymous_overwrite_rejected(self):
        """NFR-006 负向用例：直接写已存在的旧版本号 → 匿名覆盖拒绝。"""
        current = self.revise_default()
        victim = current.to_dict()
        victim["version"] = 1  # 复写历史版本 v1
        victim["body"] = "被篡改的历史"
        with self.assertRaises(SoulError) as ctx:
            self.registry.store.save_version(victim)
        self.assertEqual(ctx.exception.reason, REASON_ANONYMOUS_OVERWRITE)

    def test_overwrite_current_version_rejected_too(self):
        """对「当前版本」的复写同样拒绝：版本链 append-only，无任何例外。"""
        current = self.registry.load_current(self.worker.worker_id)
        forged = current.to_dict()
        forged["body"] = "原地改写当前版本"
        with self.assertRaises(SoulError) as ctx:
            self.registry.store.save_version(forged)
        self.assertEqual(ctx.exception.reason, REASON_ANONYMOUS_OVERWRITE)

    def test_history_unchanged_after_rejected_overwrite(self):
        """覆盖被拒后，历史版本内容保持原样。"""
        current = self.revise_default()
        victim = current.to_dict()
        victim["version"] = 1
        victim["body"] = "被篡改的历史"
        with self.assertRaises(SoulError):
            self.registry.store.save_version(victim)
        history = self.registry.history(self.worker.worker_id)
        self.assertEqual(history[0].body, "初版正文：维护身份构件。")

    def test_install_rejected_when_chain_exists(self):
        with self.assertRaises(SoulError) as ctx:
            self.registry.install(
                self.worker.worker_id,
                header=support.sample_header(),
                body="再来一次",
                revision_by="org-admin",
                git_sha=GIT_SHA,
            )
        self.assertEqual(ctx.exception.reason, REASON_DUPLICATE_SOUL)


if __name__ == "__main__":
    unittest.main()
