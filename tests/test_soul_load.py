"""SOUL 字段目录配置化（NFR-004）与启动/恢复加载路径（验收项 1）。

目录组：八要素字段齐备、类型/必填可读、非法配置拒绝、新增字段只改配置。
加载组：安装首版、启动加载当前版本、身份指针挂接与回落、身份 API 返回引用。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.soul.catalog import (  # noqa: E402
    BASELINE_SOUL_FIELDS,
    SoulFieldCatalog,
)
from evilswe.soul.errors import (  # noqa: E402
    REASON_INVALID_SOUL_FIELD,
    REASON_SOUL_CATALOG_INVALID,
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


if __name__ == "__main__":
    unittest.main()
