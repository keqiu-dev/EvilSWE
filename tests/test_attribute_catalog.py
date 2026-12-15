"""属性目录配置化（NFR-004）：十项基线属性、类型校验、非法配置拒绝、仅改配置新增属性。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.identity.catalog import BASELINE_ATTRIBUTES, AttributeCatalog  # noqa: E402
from evilswe.identity.errors import (  # noqa: E402
    REASON_CATALOG_INVALID,
    IdentityError,
)


class BaselineCatalogTest(unittest.TestCase):
    """配置里必须声明 SRS §4.2 的十项基线属性。"""

    def test_baseline_names_match_srs_4_2(self):
        self.assertEqual(
            BASELINE_ATTRIBUTES,
            (
                "identity",
                "soul",
                "department",
                "role",
                "level",
                "capability",
                "memory",
                "permission",
                "model",
                "experience",
            ),
        )

    def test_default_config_declares_all_baseline_attributes(self):
        catalog = AttributeCatalog.load(support.CONFIG_PATH)
        self.assertEqual(tuple(catalog.names), BASELINE_ATTRIBUTES)

    def test_optional_attributes_and_defaults_exposed(self):
        catalog = AttributeCatalog.load(support.CONFIG_PATH)
        spec = catalog.get("department")
        self.assertIsNotNone(spec)
        self.assertEqual(spec.type, "string")
        self.assertTrue(spec.required)
        self.assertTrue(spec.mutable)
        self.assertEqual(spec.description, "所属部门")
        # identity 是唯一不可变的基线属性
        self.assertFalse(catalog.get("identity").mutable)
        self.assertEqual(
            [n for n in catalog.names if not catalog.get(n).mutable], ["identity"]
        )

    def test_defaults_for_missing_values(self):
        catalog = AttributeCatalog.load(support.CONFIG_PATH)
        self.assertEqual(catalog.get("capability").default, [])
        self.assertEqual(catalog.get("experience").default, {"task_index": []})


class InvalidCatalogTest(unittest.TestCase):
    """非法配置必须显式失败，不以默认值静默兜底。"""

    def setUp(self):
        self.tmpdir = support.make_temp_dir(self)

    def _load(self, mutate):
        data = support.baseline_config()
        mutate(data)
        path = support.write_config(self.tmpdir, data)
        return AttributeCatalog.load(path)

    def assert_catalog_invalid(self, mutate):
        with self.assertRaises(IdentityError) as ctx:
            self._load(mutate)
        self.assertEqual(ctx.exception.reason, REASON_CATALOG_INVALID)

    def test_missing_type_rejected(self):
        def mutate(data):
            del data["attributes"][2]["type"]

        self.assert_catalog_invalid(mutate)

    def test_unknown_type_rejected(self):
        def mutate(data):
            data["attributes"][2]["type"] = "uuid"

        self.assert_catalog_invalid(mutate)

    def test_duplicate_name_rejected(self):
        def mutate(data):
            data["attributes"].append(dict(data["attributes"][2]))

        self.assert_catalog_invalid(mutate)

    def test_removing_baseline_attribute_rejected(self):
        def mutate(data):
            data["attributes"] = [a for a in data["attributes"] if a["name"] != "model"]

        self.assert_catalog_invalid(mutate)

    def test_default_mismatching_declared_type_rejected(self):
        """默认值必须与声明类型一致，否则会静默写入错型档案。"""

        def mutate(data):
            for entry in data["attributes"]:
                if entry["name"] == "level":
                    entry["type"] = "integer"
                    entry["default"] = "P5"

        self.assert_catalog_invalid(mutate)

    def test_default_matching_declared_type_accepted(self):
        data = support.baseline_config()
        for entry in data["attributes"]:
            if entry["name"] == "role":
                entry["default"] = "engineer"
        path = support.write_config(self.tmpdir, data)
        catalog = AttributeCatalog.load(path)
        self.assertEqual(catalog.get("role").default, "engineer")


class ConfigOnlyExtensionTest(unittest.TestCase):
    """NFR-004：新增属性只改配置，不改内核代码。"""

    def setUp(self):
        self.tmpdir = support.make_temp_dir(self)

    def test_new_attribute_declared_in_config_is_usable(self):
        data = support.baseline_config()
        data["attributes"].append(
            {
                "name": "project_affinity",
                "type": "list",
                "required": False,
                "mutable": True,
                "default": [],
                "description": "跨项目经验亲和度（任务 02+ 扩展位）",
            }
        )
        path = support.write_config(self.tmpdir, data)
        registry = support.make_registry(self, config_path=path)

        worker = registry.create(attributes=support.sample_attributes())
        self.assertEqual(worker.attributes["project_affinity"], [])

        registry.update_attributes(worker.worker_id, {"project_affinity": ["proj-a"]})
        reloaded = support.make_registry(
            self, config_path=path, base_dir=registry.store.base_dir
        ).get(worker.worker_id)
        self.assertEqual(reloaded.attributes["project_affinity"], ["proj-a"])

    def test_new_attribute_type_still_validated(self):
        data = support.baseline_config()
        data["attributes"].append(
            {
                "name": "mentor_of",
                "type": "list",
                "required": False,
                "mutable": True,
                "default": [],
                "description": "带教关系",
            }
        )
        path = support.write_config(self.tmpdir, data)
        registry = support.make_registry(self, config_path=path)
        worker = registry.create(attributes=support.sample_attributes())

        with self.assertRaises(IdentityError) as ctx:
            registry.update_attributes(worker.worker_id, {"mentor_of": "wkr_1"})
        self.assertEqual(ctx.exception.reason, "invalid_attribute")


if __name__ == "__main__":
    unittest.main()