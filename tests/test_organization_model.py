"""组织模型与配置目录测试（Issue #20 / NFR-004 配置声明）。"""

import unittest

from support import (
    ORGANIZATION_CONFIG_PATH,
    load_json,
    make_temp_dir,
    write_config,
)

from evilswe.organization import (
    KIND_GROUP,
    OrganizationCatalog,
    OrganizationConfigError,
    OrganizationError,
    validate_record,
)


def _record(**overrides):
    payload = {
        "object_id": "dept_model",
        "kind": "department",
        "name": "模型测试部门",
        "responsibilities": ["测试职责"],
        "decision_authority": ["测试决策"],
        "lead_worker_id": None,
        "members": [],
        "member_limit": 8,
        "parent_department": None,
        "expires_at": None,
        "status": "active",
        "version": 1,
        "created_at": "2026-12-19T00:00:00+00:00",
        "updated_at": "2026-12-19T00:00:00+00:00",
        "lead_history": [],
    }
    payload.update(overrides)
    return payload


class OrganizationCatalogTest(unittest.TestCase):
    def test_load_declares_kinds_fields_and_initial_organization(self):
        catalog = OrganizationCatalog.load(ORGANIZATION_CONFIG_PATH)
        self.assertEqual(set(catalog.kinds), {"department", "group"})
        self.assertEqual(catalog.kinds["department"].id_prefix, "dept_")
        self.assertEqual(catalog.kinds["group"].id_prefix, "grp_")
        self.assertEqual(len(catalog.initial_departments), 7)
        self.assertGreaterEqual(len(catalog.sample_groups), 2)
        self.assertIn("responsibilities", catalog.field_names())
        self.assertIn("members", catalog.mutable_fields())
        self.assertEqual(
            catalog.get_field("member_limit").type, "integer"
        )

    def test_invalid_config_missing_kinds_rejected(self):
        data = {
            "schema_version": 1,
            "kinds": {},
            "fields": [{"name": "x", "type": "string", "required": True, "mutable": True, "description": "d"}],
        }
        with self.assertRaises(OrganizationConfigError):
            OrganizationCatalog.from_dict(data, source="inline")

    def test_invalid_config_duplicate_field_rejected(self):
        data = {
            "schema_version": 1,
            "kinds": {"group": {"id_prefix": "grp_", "supports_expiry": True, "supports_parent": True}},
            "fields": [
                {"name": "name", "type": "string", "required": True, "mutable": True, "description": "d"},
                {"name": "name", "type": "string", "required": True, "mutable": True, "description": "d"},
            ],
        }
        with self.assertRaises(OrganizationConfigError):
            OrganizationCatalog.from_dict(data, source="inline")

    def test_config_extension_without_code_change(self):
        """新增部门只需追加配置条目（NFR-004 演示的结构前提）。"""
        data = load_json(ORGANIZATION_CONFIG_PATH)
        data["initial_departments"].append(
            {
                "id": "dept_new",
                "name": "新增部门",
                "responsibilities": ["配置化新增职责"],
                "decision_authority": [],
                "member_limit": 8,
            }
        )
        tmp = make_temp_dir(self)
        path = write_config(tmp, data, name="organization-model.json")
        catalog = OrganizationCatalog.load(path)
        self.assertEqual(len(catalog.initial_departments), 8)
        self.assertEqual(catalog.initial_departments[-1]["id"], "dept_new")


class OrganizationRecordValidationTest(unittest.TestCase):
    def setUp(self):
        self.catalog = OrganizationCatalog.load(ORGANIZATION_CONFIG_PATH)

    def test_valid_record_normalized(self):
        record = validate_record(_record(name="  名称  "), catalog=self.catalog)
        self.assertEqual(record["name"], "名称")
        self.assertEqual(record["version"], 1)

    def test_bad_object_id_rejected(self):
        with self.assertRaises(OrganizationError):
            validate_record(_record(object_id="bad id"), catalog=self.catalog)

    def test_kind_prefix_mismatch_rejected(self):
        with self.assertRaises(OrganizationError):
            validate_record(_record(kind="group"), catalog=self.catalog)

    def test_empty_responsibilities_rejected(self):
        with self.assertRaises(OrganizationError):
            validate_record(_record(responsibilities=[]), catalog=self.catalog)

    def test_lead_must_be_member(self):
        with self.assertRaises(OrganizationError):
            validate_record(
                _record(lead_worker_id="wkr_missing", members=[]), catalog=self.catalog
            )

    def test_member_limit_enforced(self):
        with self.assertRaises(OrganizationError):
            validate_record(
                _record(members=["wkr_a", "wkr_b"], member_limit=1),
                catalog=self.catalog,
            )

    def test_department_cannot_expire(self):
        with self.assertRaises(OrganizationError):
            validate_record(
                _record(expires_at="2026-12-31T00:00:00+00:00"), catalog=self.catalog
            )

    def test_catalog_declared_new_kind_accepted(self):
        """Optional 回归：类型集合/ID 前缀由 catalog 单一真值派生。"""
        data = load_json(ORGANIZATION_CONFIG_PATH)
        data["kinds"]["team"] = {
            "id_prefix": "team_",
            "supports_expiry": False,
            "supports_parent": False,
            "description": "配置化新增的团队类型",
        }
        tmp = make_temp_dir(self)
        path = write_config(tmp, data, name="organization-model.json")
        catalog = OrganizationCatalog.load(path)
        record = validate_record(
            _record(object_id="team_alpha", kind="team"), catalog=catalog
        )
        self.assertEqual(record["kind"], "team")

    def test_group_can_expire(self):
        record = validate_record(
            _record(
                object_id="grp_model",
                kind=KIND_GROUP,
                expires_at="2026-12-31T00:00:00+00:00",
                parent_department="dept_model",
            ),
            catalog=self.catalog,
        )
        self.assertEqual(record["expires_at"], "2026-12-31T00:00:00+00:00")


if __name__ == "__main__":
    unittest.main()