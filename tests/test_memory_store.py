"""记忆存储测试（Issue #24 / ADR-0004 方案 A：单库多命名空间）。

断言口径：五层命名空间彼此隔离、归属（层级↔命名空间）在存储层强制、
与持久化构件共用同一库文件且既有命名空间不受影响、写入原子且无半写残留。
"""

import json
import os
import unittest

from support import make_temp_dir, sample_memory_entry

from evilswe.memory import (
    LAYERS,
    MEMORY_NAMESPACES,
    MemoryCatalog,
    MemoryError,
    MemoryManager,
    MemoryStore,
    REASON_INVALID_NAMESPACE,
    REASON_NAMESPACE_MISMATCH,
)
from evilswe.persistence import JsonPersistenceStore, STATE_FILE_NAME


def _read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _store(testcase, base_dir=None):
    catalog = MemoryCatalog.load()
    base_dir = base_dir or make_temp_dir(testcase)
    return MemoryStore(base_dir, catalog=catalog), catalog, base_dir


class NamespaceIsolationTest(unittest.TestCase):
    def setUp(self):
        self.store, self.catalog, self.base_dir = _store(self)

    def test_store_holds_exactly_five_memory_namespaces(self):
        self.assertEqual(
            set(self.catalog.layers[name].namespace for name in LAYERS),
            set(MEMORY_NAMESPACES),
        )

    def test_unknown_namespace_rejected(self):
        for namespace in ("tasks", "memory_global", "work_records"):
            with self.assertRaises(MemoryError) as ctx:
                self.store.put(namespace, "m_" + "0" * 32, {"layer": "personal"})
            self.assertEqual(ctx.exception.reason, REASON_INVALID_NAMESPACE)

    def test_layer_namespace_mismatch_rejected(self):
        # 个人记忆写入项目命名空间 = 越层写入，存储层拒绝（NFR-008）
        entry = sample_memory_entry(layer="personal")
        with self.assertRaises(MemoryError) as ctx:
            self.store.put("memory_project", entry["source"]["ref"], entry)
        self.assertEqual(ctx.exception.reason, REASON_NAMESPACE_MISMATCH)

    def test_store_without_explicit_catalog_still_enforces_ownership(self):
        # 审查意见 Required：catalog=None 不得跳过归属校验（越层写入 fail-open）
        store = MemoryStore(make_temp_dir(self))
        self.assertIsNotNone(store.catalog, "未注入目录时必须回落到默认模型目录")
        entry = sample_memory_entry(layer="personal")
        with self.assertRaises(MemoryError) as ctx:
            store.put("memory_project", entry["source"]["ref"], entry)
        self.assertEqual(ctx.exception.reason, REASON_NAMESPACE_MISMATCH)

    def test_each_layer_isolated(self):
        manager = MemoryManager(self.store, self.catalog)
        entries = [manager.add_entry(sample_memory_entry(layer=layer)) for layer in LAYERS]
        for entry in entries:
            namespace = self.catalog.namespace_for(entry["layer"])
            self.assertEqual(self.store.count(namespace), 1)
            self.assertEqual(self.store.list_keys(namespace), [entry["entry_id"]])
        self.assertEqual(self.store.count(), 5)

    def test_cross_instance_read_back(self):
        manager = MemoryManager(self.store, self.catalog)
        entry = manager.add_entry(sample_memory_entry(layer="department"))
        reopened, catalog, _ = _store(self, base_dir=self.base_dir)
        self.assertEqual(reopened.get("memory_department", entry["entry_id"]), entry)
        self.assertEqual(catalog.namespace_for("department"), "memory_department")


class SharedLibraryTest(unittest.TestCase):
    def test_persistence_can_read_memory_library(self):
        store, catalog, base_dir = _store(self)
        manager = MemoryManager(store, catalog)
        manager.add_entry(sample_memory_entry(layer="personal"))
        document = JsonPersistenceStore(base_dir).load_document()
        self.assertEqual(
            set(JsonPersistenceStore(base_dir).list_keys("tasks")),
            set(),
        )
        self.assertIn("memory_personal", document["namespaces"])
        for namespace in MEMORY_NAMESPACES:
            self.assertIn(namespace, document["namespaces"])

    def test_memory_reads_library_written_by_persistence(self):
        base_dir = make_temp_dir(self)
        persistence = JsonPersistenceStore(base_dir)
        persistence.put("work_records", "wr_1", {"record_id": "wr_1", "task_id": "tsk_1"})
        store, catalog, _ = _store(self, base_dir=base_dir)
        manager = MemoryManager(store, catalog)
        entry = manager.add_entry(sample_memory_entry(layer="personal"))
        # 记忆写入后既有命名空间内容完好，且持久化构件仍可读库
        self.assertEqual(persistence.get("work_records", "wr_1")["record_id"], "wr_1")
        document = JsonPersistenceStore(base_dir).load_document()
        self.assertEqual(document["namespaces"]["memory_personal"][entry["entry_id"]], entry)

    def test_existing_namespaces_preserved_after_memory_write(self):
        base_dir = make_temp_dir(self)
        persistence = JsonPersistenceStore(base_dir)
        persistence.put("artifacts", "art_1", {"artifact_id": "art_1", "name": "产物"})
        store, catalog, _ = _store(self, base_dir=base_dir)
        MemoryManager(store, catalog).add_entry(sample_memory_entry(layer="group"))
        self.assertEqual(persistence.get("artifacts", "art_1")["name"], "产物")
        self.assertEqual(persistence.list_keys("artifacts"), ["art_1"])


class AtomicWriteTest(unittest.TestCase):
    def test_no_temp_file_left_behind(self):
        store, catalog, base_dir = _store(self)
        MemoryManager(store, catalog).add_entry(sample_memory_entry())
        leftovers = [
            name
            for name in os.listdir(base_dir)
            if name.startswith(STATE_FILE_NAME) and name != STATE_FILE_NAME
        ]
        self.assertEqual(leftovers, [])

    def test_library_stays_parseable_after_write(self):
        store, catalog, base_dir = _store(self)
        MemoryManager(store, catalog).add_entry(sample_memory_entry(layer="project"))
        with open(os.path.join(base_dir, STATE_FILE_NAME), encoding="utf-8") as fh:
            document = json.load(fh)
        self.assertEqual(document["schema_version"], 1)
        self.assertEqual(len(document["namespaces"]["memory_project"]), 1)

    def test_failed_write_keeps_previous_library(self):
        store, catalog, base_dir = _store(self)
        manager = MemoryManager(store, catalog)
        first = manager.add_entry(sample_memory_entry(layer="personal"))
        original = _read_text(os.path.join(base_dir, STATE_FILE_NAME))

        class Broken:
            def __init__(self, value):
                self.value = value

        with self.assertRaises(MemoryError):
            store._write_atomic({"schema_version": 1, "namespaces": {"memory_personal": {"x": Broken(1)}}})
        current = _read_text(os.path.join(base_dir, STATE_FILE_NAME))
        self.assertEqual(current, original)
        self.assertIsNotNone(store.get("memory_personal", first["entry_id"]))


if __name__ == "__main__":
    unittest.main()