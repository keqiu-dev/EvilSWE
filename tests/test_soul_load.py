"""SOUL 字段目录配置化（NFR-004）与启动/恢复加载路径（验收项 1）。

目录组：八要素字段齐备、类型/必填可读、非法配置拒绝、新增字段只改配置。
加载组：安装首版、启动加载当前版本、身份指针挂接与回落、身份 API 返回引用。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.identity.errors import (  # noqa: E402
    REASON_INVALID_ATTRIBUTE,
    IdentityError,
)
from evilswe.soul.catalog import (  # noqa: E402
    BASELINE_SOUL_FIELDS,
    SoulFieldCatalog,
)
from evilswe.soul.errors import (  # noqa: E402
    REASON_DUPLICATE_SOUL,
    REASON_INVALID_SOUL_FIELD,
    REASON_SOUL_CATALOG_INVALID,
    REASON_SOUL_NOT_FOUND,
    REASON_SOUL_VERSION_NOT_FOUND,
    SoulError,
)


class SoulFieldCatalogTest(unittest.TestCase):
    """字段目录配置化（NFR-004 扩展点）。"""

    def setUp(self):
        self.catalog = SoulFieldCatalog.load(support.SOUL_FIELDS_CONFIG_PATH)

    def test_baseline_eight_fields_complete(self):
        """§4.3 八要素字段全部声明且必填（与 ADR-0003 七类对齐并增补工作职责）。"""
        names = self.catalog.names
        for field in BASELINE_SOUL_FIELDS:
            self.assertIn(field, names)
        self.assertEqual(len(BASELINE_SOUL_FIELDS), 8)
        for spec in self.catalog.fields:
            if spec.name in BASELINE_SOUL_FIELDS:
                self.assertTrue(spec.required, "%s 应为必填" % spec.name)

    def test_field_spec_readable(self):
        spec = self.catalog.get("who_am_i")
        self.assertIsNotNone(spec)
        self.assertEqual(spec.type, "string")
        self.assertTrue(spec.required)
        self.assertTrue(spec.description.strip())

    def test_unsupported_type_rejected(self):
        config = support.baseline_soul_fields_config()
        config["fields"][0]["type"] = "yaml"
        path = support.write_config(
            self.dirpath(), config, name="soul-fields.json"
        )
        with self.assertRaises(SoulError) as ctx:
            SoulFieldCatalog.load(path)
        self.assertEqual(ctx.exception.reason, REASON_SOUL_CATALOG_INVALID)

    def test_duplicate_name_rejected(self):
        config = support.baseline_soul_fields_config()
        config["fields"].append(dict(config["fields"][0]))
        path = support.write_config(self.dirpath(), config, name="soul-fields.json")
        with self.assertRaises(SoulError) as ctx:
            SoulFieldCatalog.load(path)
        self.assertEqual(ctx.exception.reason, REASON_SOUL_CATALOG_INVALID)

    def test_missing_description_rejected(self):
        config = support.baseline_soul_fields_config()
        del config["fields"][2]["description"]
        path = support.write_config(self.dirpath(), config, name="soul-fields.json")
        with self.assertRaises(SoulError) as ctx:
            SoulFieldCatalog.load(path)
        self.assertEqual(ctx.exception.reason, REASON_SOUL_CATALOG_INVALID)

    def test_baseline_field_removed_rejected(self):
        config = support.baseline_soul_fields_config()
        config["fields"] = [
            f for f in config["fields"] if f["name"] != "job_responsibilities"
        ]
        path = support.write_config(self.dirpath(), config, name="soul-fields.json")
        with self.assertRaises(SoulError) as ctx:
            SoulFieldCatalog.load(path)
        self.assertIn("job_responsibilities", ctx.exception.message)

    def test_new_field_config_only(self):
        """NFR-004：新增字段仅向配置追加声明即可生效，无需改微核代码。"""
        config = support.baseline_soul_fields_config()
        config["fields"].append(
            {
                "name": "working_hours",
                "type": "string",
                "required": False,
                "description": "预期工作时段（组织配置扩展）",
            }
        )
        path = support.write_config(self.dirpath(), config, name="soul-fields.json")
        catalog = SoulFieldCatalog.load(path)
        spec = catalog.get("working_hours")
        self.assertIsNotNone(spec)
        self.assertFalse(spec.required)
        # 既有基线字段不受新增影响
        for field in BASELINE_SOUL_FIELDS:
            self.assertIsNotNone(catalog.get(field))

    def test_undeclared_field_value_rejected(self):
        with self.assertRaises(SoulError) as ctx:
            self.catalog.validate("no_such_field", "任意值")
        self.assertEqual(ctx.exception.reason, REASON_INVALID_SOUL_FIELD)

    def test_field_type_mismatch_rejected(self):
        with self.assertRaises(SoulError) as ctx:
            self.catalog.validate("who_am_i", 123)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_SOUL_FIELD)

    def dirpath(self):
        path = support.make_temp_dir(self)
        return path


class SoulInstallLoadTest(unittest.TestCase):
    """安装首版 + 启动/恢复加载 + 身份指针挂接（验收项 1）。"""

    def setUp(self):
        self.identity = support.make_registry(self)
        self.worker = self.identity.create(
            attributes=support.sample_attributes(), label="SOUL-加载-Worker"
        )
        self.soul_dir = support.make_temp_dir(self)
        self.registry = support.make_soul_registry(
            self, self.identity, base_dir=self.soul_dir
        )

    def install_default(self, **kwargs):
        return self.registry.install(
            self.worker.worker_id,
            header=support.sample_header(),
            body="岗位职责叙述：维护 SOUL 构件的表达与版本演进。",
            revision_by="org-admin",
            git_sha="0123456789abcdef0123456789abcdef01234567",
            **kwargs
        )

    def test_install_creates_version_one_and_binds_ref(self):
        doc = self.install_default()
        self.assertEqual(doc.version, 1)
        self.assertEqual(doc.ref, "soul://%s" % self.worker.worker_id)
        self.assertEqual(doc.git_sha, "0123456789abcdef0123456789abcdef01234567")
        self.assertEqual(doc.revision_by, "org-admin")

    def test_load_current_returns_full_eight_field_header(self):
        self.install_default()
        doc = self.registry.load_current(self.worker.worker_id)
        for field in BASELINE_SOUL_FIELDS:
            self.assertIn(field, doc.header)
            self.assertEqual(doc.header[field], support.sample_header()[field])
        self.assertTrue(doc.body.strip())

    def test_install_binds_identity_pointer(self):
        self.install_default()
        soul = self.identity.get_attributes(self.worker.worker_id, ["soul"])["soul"]
        self.assertEqual(soul["ref"], "soul://%s" % self.worker.worker_id)
        self.assertEqual(soul["version"], 1)

    def test_identity_registry_returns_soul_reference(self):
        """任务 01 接口契约：身份读取 API 返回当前 SOUL 版本引用。"""
        self.install_default()
        reference = self.identity.get_soul_reference(self.worker.worker_id)
        self.assertEqual(reference["ref"], "soul://%s" % self.worker.worker_id)
        self.assertEqual(reference["version"], 1)

    def test_load_current_new_registry_instance_recovers(self):
        """恢复路径：新 SoulRegistry 实例（同一存储目录）仍按指针加载当前版本。"""
        self.install_default()
        recovered = support.make_soul_registry(
            self, self.identity, base_dir=self.soul_dir
        )
        doc = recovered.load_current(self.worker.worker_id)
        self.assertEqual(doc.version, 1)
        self.assertEqual(doc.header["who_am_i"], support.sample_header()["who_am_i"])

    def test_load_current_without_pointer_falls_back_to_chain_tail(self):
        """指针缺失（装配外的链）时回落链尾最新版（FR-4.3）。"""
        self.install_default()
        orphan = support.make_soul_registry(
            self, identity_registry=None, base_dir=self.soul_dir
        )
        doc = orphan.load_current(self.worker.worker_id)
        self.assertEqual(doc.version, 1)

    def test_load_current_pointer_ahead_rejected(self):
        """指针超前（指向不存在的版本）报错不猜测（FR-4.3）。"""
        self.install_default()
        self.identity.update_attributes(
            self.worker.worker_id,
            {"soul": {"ref": "soul://%s" % self.worker.worker_id, "version": 99}},
            actor="broken-sync",
        )
        with self.assertRaises(SoulError) as ctx:
            self.registry.load_current(self.worker.worker_id)
        self.assertEqual(ctx.exception.reason, REASON_SOUL_VERSION_NOT_FOUND)

    def test_duplicate_install_rejected(self):
        self.install_default()
        with self.assertRaises(SoulError) as ctx:
            self.install_default()
        self.assertEqual(ctx.exception.reason, REASON_DUPLICATE_SOUL)

    def test_load_unknown_worker_rejected(self):
        with self.assertRaises(SoulError) as ctx:
            self.registry.load_current("wkr_0123456789abcdef0123456789abcdef")
        self.assertEqual(ctx.exception.reason, REASON_SOUL_NOT_FOUND)

    def test_install_missing_required_header_field_rejected(self):
        header = support.sample_header()
        del header["completion_criteria"]
        with self.assertRaises(SoulError) as ctx:
            self.registry.install(
                self.worker.worker_id,
                header=header,
                body="正文",
                revision_by="org-admin",
                git_sha="0123456789abcdef0123456789abcdef01234567",
            )
        self.assertEqual(ctx.exception.reason, REASON_INVALID_SOUL_FIELD)

    def test_install_undeclared_header_field_rejected(self):
        header = support.sample_header(extra_unknown="未知字段")
        with self.assertRaises(SoulError) as ctx:
            self.registry.install(
                self.worker.worker_id,
                header=header,
                body="正文",
                revision_by="org-admin",
                git_sha="0123456789abcdef0123456789abcdef01234567",
            )
        self.assertEqual(ctx.exception.reason, REASON_INVALID_SOUL_FIELD)

    def test_install_empty_body_rejected(self):
        with self.assertRaises(SoulError) as ctx:
            self.registry.install(
                self.worker.worker_id,
                header=support.sample_header(),
                body="   ",
                revision_by="org-admin",
                git_sha="0123456789abcdef0123456789abcdef01234567",
            )
        self.assertEqual(ctx.exception.reason, REASON_INVALID_SOUL_FIELD)

    def test_identity_soul_attribute_structure_validated_on_create(self):
        """身份档案 soul 指针结构自洽：create 路径拒绝坏指针。"""
        with self.assertRaises(IdentityError) as ctx:
            self.identity.create(
                attributes=support.sample_attributes(
                    soul={"ref": "soul://x", "version": "one"}
                ),
                label="坏指针-Worker",
            )
        self.assertEqual(ctx.exception.reason, REASON_INVALID_ATTRIBUTE)

    def test_identity_soul_attribute_structure_validated_on_update(self):
        self.install_default()
        with self.assertRaises(IdentityError) as ctx:
            self.identity.update_attributes(
                self.worker.worker_id,
                {"soul": {"ref": "", "version": 1}},
                actor="broken-sync",
            )
        self.assertEqual(ctx.exception.reason, REASON_INVALID_ATTRIBUTE)

    def test_identity_soul_attribute_structure_validated_on_readback(self):
        self.install_default()
        soul = self.identity.get_attributes(self.worker.worker_id, ["soul"])["soul"]
        self.assertTrue(soul["ref"].startswith("soul://"))
        self.assertIsInstance(soul["version"], int)


if __name__ == "__main__":
    unittest.main()
