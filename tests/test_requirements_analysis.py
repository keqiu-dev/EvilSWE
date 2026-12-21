"""需求识别与构件基线测试（Issue #34 / 任务 13 / RE-002）。

断言口径：规则目录单一真值且失败关闭；需求构件自持命名空间 + checksum + 原子写；
一句话输入按子句抽取明确需求（RE-002），trace ID 连续、同子句幂等去重；空输入与
无需求线索一律附原因码拒绝，不静默产出空文档。
"""

import json
import os
import unittest

from support import (
    REQUIREMENTS_CONFIG_PATH,
    make_requirements_env,
    make_temp_dir,
    requirements_config,
    write_config,
)

from evilswe.requirements import (
    CATEGORY_FUNCTIONAL,
    NAMESPACE_REQUIREMENTS_DOCUMENTS,
    NAMESPACE_REQUIREMENTS_DIALOGUE,
    NAMESPACE_REQUIREMENTS_REVISIONS,
    STATUS_CONFIRMED,
    RequirementsCatalog,
    RequirementsError,
    RequirementsManager,
    RequirementsStore,
    REASON_CONFIG_ERROR,
    REASON_EMPTY_INPUT,
    REASON_INVALID_RECORD,
    REASON_NO_EXPLICIT_ITEM,
    REASON_NOT_FOUND,
    seal_record,
)

STATEMENT = "系统需要支持用户注册。用户应当能够登录。"


class CatalogTest(unittest.TestCase):
    def test_loads_required_sections(self):
        catalog = RequirementsCatalog.load(REQUIREMENTS_CONFIG_PATH)
        self.assertTrue(catalog.explicit_cues)
        self.assertTrue(catalog.latent_rules)
        self.assertTrue(catalog.expected_aspects)
        self.assertTrue(catalog.nfr_rules)
        self.assertIn("positive", catalog.conflict_modals)
        self.assertIn("functional", catalog.acceptance_templates)
        self.assertTrue(catalog.quantifier_pattern.pattern)

    def test_missing_section_fails_closed(self):
        data = requirements_config()
        del data["latent_rules"]
        path = write_config(make_temp_dir(self), data, "requirements-analysis.json")
        with self.assertRaises(RequirementsError) as ctx:
            RequirementsCatalog.load(path)
        self.assertEqual(ctx.exception.reason, REASON_CONFIG_ERROR)

    def test_empty_rule_list_fails_closed(self):
        data = requirements_config()
        data["nfr_rules"] = []
        path = write_config(make_temp_dir(self), data, "requirements-analysis.json")
        with self.assertRaises(RequirementsError) as ctx:
            RequirementsCatalog.load(path)
        self.assertEqual(ctx.exception.reason, REASON_CONFIG_ERROR)

    def test_missing_latent_rule_field_fails_closed(self):
        data = requirements_config()
        del data["latent_rules"][0]["basis"]
        path = write_config(make_temp_dir(self), data, "requirements-analysis.json")
        with self.assertRaises(RequirementsError) as ctx:
            RequirementsCatalog.load(path)
        self.assertEqual(ctx.exception.reason, REASON_CONFIG_ERROR)

    def test_missing_config_file_fails_closed(self):
        with self.assertRaises(RequirementsError) as ctx:
            RequirementsCatalog.load(os.path.join(make_temp_dir(self), "absent.json"))
        self.assertEqual(ctx.exception.reason, REASON_CONFIG_ERROR)

    def test_clause_separators_allow_whitespace_only_but_not_empty(self):
        data = requirements_config()
        data["clause_separators"] = ["。", "\n", "  "]
        path = write_config(make_temp_dir(self), data, "requirements-analysis.json")
        self.assertIn("\n", RequirementsCatalog.load(path).clause_separators)
        data["clause_separators"] = ["。", ""]
        path = write_config(make_temp_dir(self), data, "requirements-analysis.json")
        with self.assertRaises(RequirementsError) as ctx:
            RequirementsCatalog.load(path)
        self.assertEqual(ctx.exception.reason, REASON_CONFIG_ERROR)

    def test_whitespace_cue_is_rejected_where_whitespace_not_allowed(self):
        data = requirements_config()
        data["explicit_cues"] = ["需要", "  "]
        path = write_config(make_temp_dir(self), data, "requirements-analysis.json")
        with self.assertRaises(RequirementsError) as ctx:
            RequirementsCatalog.load(path)
        self.assertEqual(ctx.exception.reason, REASON_CONFIG_ERROR)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.base_dir = make_temp_dir(self)
        self.store = RequirementsStore(self.base_dir)

    def test_namespaces_are_self_contained(self):
        record = seal_record({"document_id": "reqdoc_x", "marker": 1})
        self.store.put(NAMESPACE_REQUIREMENTS_DOCUMENTS, "reqdoc_x", record)
        self.assertEqual(
            self.store.list_keys(NAMESPACE_REQUIREMENTS_DOCUMENTS), ["reqdoc_x"]
        )
        self.assertEqual(self.store.list_keys(NAMESPACE_REQUIREMENTS_DIALOGUE), [])
        self.assertEqual(self.store.list_keys(NAMESPACE_REQUIREMENTS_REVISIONS), [])
        self.assertEqual(
            self.store.get(NAMESPACE_REQUIREMENTS_DOCUMENTS, "reqdoc_x")["marker"], 1
        )

    def test_rejects_record_without_checksum(self):
        with self.assertRaises(RequirementsError) as ctx:
            self.store.put(NAMESPACE_REQUIREMENTS_DOCUMENTS, "reqdoc_y", {"a": 1})
        self.assertEqual(ctx.exception.reason, REASON_INVALID_RECORD)

    def test_detects_checksum_tampering(self):
        record = seal_record({"document_id": "reqdoc_z", "marker": 1})
        self.store.put(NAMESPACE_REQUIREMENTS_DOCUMENTS, "reqdoc_z", record)
        state_path = os.path.join(self.base_dir, "evilswe-state.json")
        with open(state_path, encoding="utf-8") as fh:
            document = json.load(fh)
        document["namespaces"][NAMESPACE_REQUIREMENTS_DOCUMENTS]["reqdoc_z"]["marker"] = 2
        with open(state_path, "w", encoding="utf-8") as fh:
            json.dump(document, fh, ensure_ascii=False, indent=2)
        with self.assertRaises(RequirementsError) as ctx:
            self.store.get(NAMESPACE_REQUIREMENTS_DOCUMENTS, "reqdoc_z")
        self.assertEqual(ctx.exception.reason, REASON_INVALID_RECORD)

    def test_delete_removes_record(self):
        record = seal_record({"document_id": "reqdoc_d", "marker": 1})
        self.store.put(NAMESPACE_REQUIREMENTS_DOCUMENTS, "reqdoc_d", record)
        self.assertTrue(self.store.delete(NAMESPACE_REQUIREMENTS_DOCUMENTS, "reqdoc_d"))
        self.assertIsNone(self.store.get(NAMESPACE_REQUIREMENTS_DOCUMENTS, "reqdoc_d"))


class ExplicitRequirementTest(unittest.TestCase):
    def setUp(self):
        self.env = make_requirements_env(self)
        self.manager = self.env["manager"]

    def test_one_sentence_yields_document(self):
        document = self.manager.analyze(STATEMENT)
        self.assertEqual(document["schema_version"], 1)
        self.assertTrue(document["document_id"].startswith("reqdoc_"))
        self.assertTrue(document["items"])
        self.assertEqual(document["source"], STATEMENT)
        self.assertTrue(document["checksum"])

    def test_extracts_confirmed_functional_items_with_trace_ids(self):
        document = self.manager.analyze(STATEMENT)
        functional = [
            item for item in document["items"] if item["category"] == CATEGORY_FUNCTIONAL
        ]
        self.assertGreaterEqual(len(functional), 2)
        for item in functional:
            self.assertEqual(item["status"], STATUS_CONFIRMED)
            self.assertRegex(item["trace_id"], r"^REQ-\d{3}$")
        trace_ids = [item["trace_id"] for item in document["items"]]
        self.assertEqual(trace_ids, ["REQ-%03d" % (i + 1) for i in range(len(trace_ids))])
        self.assertEqual(functional[0]["source_clause"], "系统需要支持用户注册")

    def test_duplicate_clause_is_not_double_registered(self):
        document = self.manager.analyze("系统需要支持用户注册。系统需要支持用户注册。")
        self.assertEqual(len(document["items"]), 1)

    def test_empty_input_rejected(self):
        for statement in ("", "   ", "。；！"):
            with self.assertRaises(RequirementsError) as ctx:
                self.manager.analyze(statement)
            self.assertEqual(ctx.exception.reason, REASON_EMPTY_INPUT)

    def test_statement_without_cues_rejected(self):
        with self.assertRaises(RequirementsError) as ctx:
            self.manager.analyze("嗯。好的。")
        self.assertEqual(ctx.exception.reason, REASON_NO_EXPLICIT_ITEM)

    def test_document_is_persisted_and_reloadable(self):
        document = self.manager.analyze(STATEMENT)
        reloaded = self.manager.get_document(document["document_id"])
        self.assertEqual(reloaded["document_id"], document["document_id"])
        self.assertEqual(reloaded["version"], document["version"])
        self.assertIn(document["document_id"], self.manager.list_documents())

    def test_unknown_document_rejected(self):
        with self.assertRaises(RequirementsError) as ctx:
            self.manager.get_document("reqdoc_" + "0" * 32)
        self.assertEqual(ctx.exception.reason, REASON_NOT_FOUND)


class ManagerConstructionTest(unittest.TestCase):
    def test_manager_without_catalog_path_uses_default_config(self):
        store = RequirementsStore(make_temp_dir(self))
        manager = RequirementsManager(store)
        document = manager.analyze(STATEMENT)
        self.assertTrue(document["items"])


if __name__ == "__main__":
    unittest.main()