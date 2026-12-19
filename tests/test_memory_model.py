"""五层记忆条目模型与配置目录测试（Issue #24 / NFR-004、NFR-006）。

断言口径：条目必须含来源/适用范围/有效状态三字段，层级↔范围类型一致，
绑定（git_sha + doc_version）复用 NFR-006 校验；配置为唯一真值。
"""

import copy
import re
import unittest

from support import MEMORY_CONFIG_PATH, load_json, make_temp_dir, sample_memory_entry, write_config

from evilswe.memory import (
    LAYERS,
    MEMORY_NAMESPACES,
    MemoryCatalog,
    MemoryConfigError,
    MemoryError,
    REASON_INVALID_SOURCE,
    REASON_INVALID_STATUS,
    REASON_UNBOUND_ENTRY,
    REASON_UNKNOWN_LAYER,
    validate_entry,
)
from evilswe.memory.constants import ENTRY_ID_PATTERN
from evilswe.memory.model import new_entry_id


class EntryModelTest(unittest.TestCase):
    def setUp(self):
        self.catalog = MemoryCatalog.load()

    def test_five_layers_declared(self):
        self.assertEqual(tuple(LAYERS), tuple(self.catalog.layers))
        self.assertEqual(
            {spec.namespace for spec in self.catalog.layers.values()},
            set(MEMORY_NAMESPACES),
        )

    def test_entry_has_source_scope_status_fields(self):
        entry = validate_entry(sample_memory_entry(), self.catalog)
        self.assertTrue(entry["source"]["kind"])
        self.assertTrue(entry["source"]["ref"])
        self.assertEqual(entry["scope"]["kind"], "worker")
        self.assertTrue(entry["scope"]["id"])
        self.assertIn(entry["status"], self.catalog.statuses)
        self.assertEqual(entry["status"], "valid")

    def test_generated_entry_id_matches_pattern(self):
        entry = validate_entry(sample_memory_entry(), self.catalog)
        other = validate_entry(sample_memory_entry(), self.catalog)
        for candidate in (entry["entry_id"], other["entry_id"], new_entry_id()):
            self.assertTrue(re.match(ENTRY_ID_PATTERN, candidate))
        self.assertNotEqual(entry["entry_id"], other["entry_id"])

    def test_every_layer_accepts_its_scope_kind(self):
        for layer in LAYERS:
            entry = validate_entry(sample_memory_entry(layer=layer), self.catalog)
            self.assertEqual(entry["layer"], layer)
            self.assertEqual(entry["scope"]["kind"], self.catalog.scope_kind_for(layer))

    def test_scope_kind_must_match_layer(self):
        with self.assertRaises(MemoryError) as ctx:
            validate_entry(
                sample_memory_entry(layer="personal", scope={"kind": "group", "id": "grp_x"}),
                self.catalog,
            )
        self.assertEqual(ctx.exception.reason, "memory_invalid_entry")

    def test_unknown_layer_rejected(self):
        with self.assertRaises(MemoryError) as ctx:
            validate_entry(sample_memory_entry(layer="global"), self.catalog)
        self.assertEqual(ctx.exception.reason, REASON_UNKNOWN_LAYER)

    def test_unbound_entry_rejected(self):
        for binding in (
            {"git_sha": "not-a-sha", "doc_version": "v1.0"},
            {"git_sha": "0" * 40, "doc_version": ""},
            {},
        ):
            with self.assertRaises(MemoryError) as ctx:
                validate_entry(sample_memory_entry(binding=binding), self.catalog)
            self.assertEqual(ctx.exception.reason, REASON_UNBOUND_ENTRY)

    def test_invalid_status_rejected(self):
        with self.assertRaises(MemoryError) as ctx:
            validate_entry(sample_memory_entry(status="deleted"), self.catalog)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_STATUS)

    def test_unknown_source_kind_rejected(self):
        with self.assertRaises(MemoryError) as ctx:
            validate_entry(
                sample_memory_entry(source={"kind": "chat", "ref": "x"}), self.catalog
            )
        self.assertEqual(ctx.exception.reason, REASON_INVALID_SOURCE)

    def test_source_without_ref_rejected(self):
        with self.assertRaises(MemoryError) as ctx:
            validate_entry(
                sample_memory_entry(source={"kind": "work_record"}), self.catalog
            )
        self.assertEqual(ctx.exception.reason, REASON_INVALID_SOURCE)

    def test_empty_content_rejected(self):
        with self.assertRaises(MemoryError):
            validate_entry(sample_memory_entry(content="   "), self.catalog)

    def test_naive_timestamp_rejected(self):
        with self.assertRaises(MemoryError):
            validate_entry(
                sample_memory_entry(created_at="2026-12-19T10:00:00"), self.catalog
            )

    def test_validate_entry_does_not_mutate_input(self):
        payload = sample_memory_entry()
        snapshot = copy.deepcopy(payload)
        validate_entry(payload, self.catalog)
        self.assertEqual(payload, snapshot)


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.raw = load_json(MEMORY_CONFIG_PATH)

    def _mutated(self, mutate):
        data = copy.deepcopy(self.raw)
        mutate(data)
        return data

    def test_baseline_config_valid(self):
        catalog = MemoryCatalog.from_dict(self.raw)
        self.assertEqual(catalog.top_k, 20)
        self.assertLessEqual(catalog.p95_budget_ms, 1500)
        for kind in ("decision_record", "knowledge_share", "result_publication"):
            self.assertIn(kind, catalog.blackboard_message_layers)

    def test_missing_layer_rejected(self):
        data = self._mutated(lambda d: d["layers"].pop("project"))
        with self.assertRaises(MemoryConfigError):
            MemoryCatalog.from_dict(data)

    def test_duplicate_namespace_rejected(self):
        def mutate(data):
            data["layers"]["project"]["namespace"] = data["layers"]["group"]["namespace"]

        with self.assertRaises(MemoryConfigError):
            MemoryCatalog.from_dict(self._mutated(mutate))

    def test_unknown_namespace_rejected(self):
        def mutate(data):
            data["layers"]["project"]["namespace"] = "memory_extra"

        with self.assertRaises(MemoryConfigError):
            MemoryCatalog.from_dict(self._mutated(mutate))

    def test_wrong_statuses_rejected(self):
        def mutate(data):
            data["statuses"] = ["valid", "expired"]

        with self.assertRaises(MemoryConfigError):
            MemoryCatalog.from_dict(self._mutated(mutate))

    def test_blackboard_mapping_to_unknown_layer_rejected(self):
        def mutate(data):
            data["blackboard_message_layers"]["decision_record"] = ["global"]

        with self.assertRaises(MemoryConfigError):
            MemoryCatalog.from_dict(self._mutated(mutate))

    def test_missing_source_kind_rejected(self):
        def mutate(data):
            data["source_kinds"] = ["work_record"]

        with self.assertRaises(MemoryConfigError):
            MemoryCatalog.from_dict(self._mutated(mutate))

    def test_unreadable_config_rejected(self):
        with self.assertRaises(MemoryConfigError):
            MemoryCatalog.load("/nonexistent/memory-model.json")

    def test_config_file_declares_five_namespaces(self):
        root = make_temp_dir(self)
        path = write_config(root, self.raw, name="memory-model.json")
        catalog = MemoryCatalog.load(path)
        self.assertEqual(len(catalog.layers), 5)


if __name__ == "__main__":
    unittest.main()