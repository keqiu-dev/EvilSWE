"""SOUL 版本链追溯与存储健壮性（验收项 2 + 边界与错误路径）。

追溯：history() 升序返回、每条含修订原因/修订人/git sha/创建时间。
边界：目录派生清单、损坏存储报错、版本文件 ref 挂接校验、多 Worker 隔离。
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.soul.errors import (  # noqa: E402
    REASON_SOUL_NOT_FOUND,
    REASON_SOUL_REF_MISMATCH,
    REASON_SOUL_STORE_ERROR,
    SoulError,
)
from evilswe.soul.store import SoulFileStore  # noqa: E402

GIT_SHA = "0123456789abcdef0123456789abcdef01234567"


class SoulHistoryTest(unittest.TestCase):
    def setUp(self):
        self.identity = support.make_registry(self)
        self.worker = self.identity.create(
            attributes=support.sample_attributes(), label="SOUL-追溯-Worker"
        )
        self.soul_dir = support.make_temp_dir(self)
        self.registry = support.make_soul_registry(
            self, self.identity, base_dir=self.soul_dir
        )
        self.registry.install(
            self.worker.worker_id,
            header=support.sample_header(),
            body="v1 正文",
            revision_by="org-admin",
            git_sha=GIT_SHA,
        )

    def test_history_empty_for_unknown_worker(self):
        with self.assertRaises(SoulError) as ctx:
            self.registry.history("wkr_0123456789abcdef0123456789abcdef")
        self.assertEqual(ctx.exception.reason, REASON_SOUL_NOT_FOUND)

    def test_history_returns_ascending_versions_with_metadata(self):
        """验收项 2：修订后历史可查，≥2 版本且每条含原因/修订人/git sha。"""
        self.registry.revise(
            self.worker.worker_id,
            header={"job_responsibilities": "职责修订 v2"},
            body="v2 正文",
            revision_reason="组织调整",
            revision_by="hr-bot",
            git_sha="89abcdef0123456789abcdef0123456789abcdef",
        )
        self.registry.revise(
            self.worker.worker_id,
            body="v3 正文",
            revision_reason="表述精化",
            revision_by="arch-lead",
            git_sha="fedcba9876543210fedcba9876543210fedcba98",
        )
        history = self.registry.history(self.worker.worker_id)
        self.assertEqual([doc.version for doc in history], [1, 2, 3])
        for doc in history:
            self.assertTrue(doc.revision_reason.strip())
            self.assertTrue(doc.revision_by.strip())
            self.assertEqual(len(doc.git_sha), 40)
            self.assertTrue(doc.created_at)
        self.assertEqual(history[0].revision_by, "org-admin")
        self.assertEqual(history[1].revision_reason, "组织调整")
        self.assertEqual(history[2].body, "v3 正文")
        # 旧版本内容未被修订改写
        self.assertEqual(history[0].body, "v1 正文")
        self.assertEqual(history[0].header["job_responsibilities"],
                         support.sample_header()["job_responsibilities"])

    def test_history_survives_new_registry_instance(self):
        """追溯跨实例：新注册表实例从同一存储目录读回完整版本链。"""
        self.registry.revise(
            self.worker.worker_id,
            body="v2 正文",
            revision_reason="组织调整",
            revision_by="hr-bot",
            git_sha="89abcdef0123456789abcdef0123456789abcdef",
        )
        recovered = support.make_soul_registry(
            self, self.identity, base_dir=self.soul_dir
        )
        history = recovered.history(self.worker.worker_id)
        self.assertEqual([doc.version for doc in history], [1, 2])

    def test_version_listing_derived_from_directory(self):
        self.registry.revise(
            self.worker.worker_id,
            body="v2 正文",
            revision_reason="r",
            revision_by="b",
            git_sha="89abcdef0123456789abcdef0123456789abcdef",
        )
        self.assertEqual(
            self.registry.store.list_versions(self.worker.worker_id), [1, 2]
        )

    def test_corrupted_version_file_rejected(self):
        path = self.registry.store.path_for(self.worker.worker_id, 1)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("{not-json")
        with self.assertRaises(SoulError) as ctx:
            self.registry.load_current(self.worker.worker_id)
        self.assertEqual(ctx.exception.reason, REASON_SOUL_STORE_ERROR)

    def test_non_object_version_file_rejected(self):
        path = self.registry.store.path_for(self.worker.worker_id, 1)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(["not", "an", "object"], fh)
        with self.assertRaises(SoulError) as ctx:
            self.registry.load_current(self.worker.worker_id)
        self.assertEqual(ctx.exception.reason, REASON_SOUL_STORE_ERROR)

    def test_version_file_ref_mismatch_rejected(self):
        """版本被错误挂载（ref 与 worker_id 不一致）→ 读回即拒绝。"""
        path = self.registry.store.path_for(self.worker.worker_id, 1)
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        data["ref"] = "soul://wkr_ffffffffffffffffffffffffffffffff"
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        with self.assertRaises(SoulError) as ctx:
            self.registry.load_current(self.worker.worker_id)
        self.assertEqual(ctx.exception.reason, REASON_SOUL_REF_MISMATCH)

    def test_chains_isolated_between_workers(self):
        other = self.identity.create(
            attributes=support.sample_attributes(), label="SOUL-另一-Worker"
        )
        self.registry.install(
            other.worker_id,
            header=support.sample_header(who_am_i="另一名 Worker"),
            body="另一份正文",
            revision_by="org-admin",
            git_sha=GIT_SHA,
        )
        first = self.registry.history(self.worker.worker_id)
        second = self.registry.history(other.worker_id)
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertNotEqual(first[0].worker_id, second[0].worker_id)

    def test_store_rejects_bad_worker_id(self):
        store = SoulFileStore(support.make_temp_dir(self))
        with self.assertRaises(SoulError) as ctx:
            store.path_for("not-a-worker-id", 1)
        self.assertEqual(ctx.exception.reason, "invalid_worker_id")

    def test_store_rejects_bad_version(self):
        store = SoulFileStore(support.make_temp_dir(self))
        with self.assertRaises(SoulError) as ctx:
            store.path_for("wkr_0123456789abcdef0123456789abcdef", 0)
        self.assertEqual(ctx.exception.reason, REASON_SOUL_STORE_ERROR)


if __name__ == "__main__":
    unittest.main()
