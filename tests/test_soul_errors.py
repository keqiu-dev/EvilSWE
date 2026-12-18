"""SOUL 构件公共导出与错误路径回归用例（PR #11 审查意见）。"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.soul.errors import (  # noqa: E402
    REASON_ANONYMOUS_OVERWRITE,
    REASON_INVALID_SOUL_DOCUMENT,
    REASON_SOUL_CATALOG_INVALID,
    REASON_SOUL_STORE_ERROR,
    SoulError,
    SoulStoreError,
)


class PublicExportTest(unittest.TestCase):
    """公共导出：__all__ 中每个名字都必须可解析（审查意见 ①）。"""

    def test_public_error_classes_importable_from_package(self):
        from evilswe.soul import SoulCatalogError, SoulStoreError as ExportedStoreError
        from evilswe.soul.errors import SoulCatalogError as CatalogError
        from evilswe.soul.errors import SoulStoreError as StoreError

        self.assertIs(SoulCatalogError, CatalogError)
        self.assertIs(ExportedStoreError, StoreError)

    def test_all_names_resolvable(self):
        import evilswe.soul as soul

        for name in soul.__all__:
            self.assertTrue(hasattr(soul, name), "__all__ 导出不可解析：%s" % name)

    def test_reason_codes_constant_exported(self):
        import evilswe.soul as soul

        self.assertIn(REASON_SOUL_STORE_ERROR, soul.REASON_CODES)


class SoulStoreErrorPathTest(unittest.TestCase):
    """存储错误路径与并发防覆盖（审查意见 ② 及并发原子性建议）。"""

    def setUp(self):
        self.identity = support.make_registry(self)
        self.worker = self.identity.create(
            attributes=support.sample_attributes(), label="SOUL-错误路径-Worker"
        )
        self.registry = support.make_soul_registry(self, self.identity)
        self.registry.install(
            self.worker.worker_id,
            header=support.sample_header(),
            body="初版正文：错误路径测试。",
            revision_by="org-admin",
            git_sha="0123456789abcdef0123456789abcdef01234567",
        )

    def test_save_version_non_dict_raises_soul_store_error(self):
        with self.assertRaises(SoulStoreError) as ctx:
            self.registry.store.save_version(["not", "a", "dict"])
        self.assertEqual(ctx.exception.reason, REASON_SOUL_STORE_ERROR)

    def test_save_version_duplicate_rejected_even_if_preexists_check_raced(self):
        """并发竞态：预检误判为不存在时，原子 no-clobber 仍拒绝覆盖历史版本。"""
        current = self.registry.load_current(self.worker.worker_id)
        forged = current.to_dict()
        forged["body"] = "竞态篡改内容"
        target = self.registry.store.path_for(self.worker.worker_id, 1)
        original_exists = os.path.exists

        def raced_exists(path):
            if os.path.abspath(path) == os.path.abspath(target):
                return False
            return original_exists(path)

        with mock.patch("evilswe.soul.store.os.path.exists", side_effect=raced_exists):
            with self.assertRaises(SoulError) as ctx:
                self.registry.store.save_version(forged)
        self.assertEqual(ctx.exception.reason, REASON_ANONYMOUS_OVERWRITE)
        history = self.registry.history(self.worker.worker_id)
        self.assertEqual(history[0].body, "初版正文：错误路径测试。")


class SchemaAndCatalogValidationTest(unittest.TestCase):
    """schema_version 与基线字段必填性校验（审查意见 Optional 建议）。"""

    def setUp(self):
        self.identity = support.make_registry(self)
        self.worker = self.identity.create(
            attributes=support.sample_attributes(), label="SOUL-校验-Worker"
        )
        self.registry = support.make_soul_registry(self, self.identity)
        self.registry.install(
            self.worker.worker_id,
            header=support.sample_header(),
            body="初版正文：校验测试。",
            revision_by="org-admin",
            git_sha="0123456789abcdef0123456789abcdef01234567",
        )

    def test_baseline_field_required_false_rejected(self):
        config = support.baseline_soul_fields_config()
        config["fields"][0]["required"] = False
        path = support.write_config(self.dirpath(), config, name="soul-fields.json")
        with self.assertRaises(SoulError) as ctx:
            from evilswe.soul.catalog import SoulFieldCatalog

            SoulFieldCatalog.load(path)
        self.assertEqual(ctx.exception.reason, REASON_SOUL_CATALOG_INVALID)

    def test_catalog_schema_version_mismatch_rejected(self):
        config = support.baseline_soul_fields_config()
        config["schema_version"] = 99
        path = support.write_config(self.dirpath(), config, name="soul-fields.json")
        with self.assertRaises(SoulError) as ctx:
            from evilswe.soul.catalog import SoulFieldCatalog

            SoulFieldCatalog.load(path)
        self.assertEqual(ctx.exception.reason, REASON_SOUL_CATALOG_INVALID)

    def test_document_unknown_schema_version_rejected(self):
        from evilswe.soul.model import SoulDocument

        data = self.registry.load_current(self.worker.worker_id).to_dict()
        data["schema_version"] = 99
        with self.assertRaises(SoulError) as ctx:
            SoulDocument.from_dict(data, self.registry.catalog)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_SOUL_DOCUMENT)

    def test_document_non_integer_schema_version_rejected(self):
        from evilswe.soul.model import SoulDocument

        data = self.registry.load_current(self.worker.worker_id).to_dict()
        data["schema_version"] = "1"
        with self.assertRaises(SoulError) as ctx:
            SoulDocument.from_dict(data, self.registry.catalog)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_SOUL_DOCUMENT)

    def dirpath(self):
        return support.make_temp_dir(self)


if __name__ == "__main__":
    unittest.main()