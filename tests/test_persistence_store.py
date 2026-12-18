"""持久化单库多命名空间：落盘往返、原子写、产物绑定与游离产物扫描。"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.persistence.artifacts import ArtifactCatalog  # noqa: E402
from evilswe.persistence.constants import (  # noqa: E402
    ARTIFACT_BINDING_FIELDS,
    CHECKPOINT_INTERVAL_SECONDS,
    NAMESPACES,
    SCHEMA_VERSION,
)
from evilswe.persistence.errors import (  # noqa: E402
    REASON_ARTIFACT_UNBOUND,
    REASON_INVALID_PERSISTENCE_RECORD,
    REASON_STORE_ERROR,
    PersistenceError,
)
from evilswe.persistence.store import JsonPersistenceStore  # noqa: E402
from evilswe.persistence.task_store import PersistentTaskStore  # noqa: E402
from evilswe.persistence.work_records import WorkRecordLog  # noqa: E402
from evilswe.task.model import Task  # noqa: E402

SHA_A = "a" * 40
SHA_B = "b" * 40


class PersistenceStoreTest(unittest.TestCase):
    def setUp(self):
        self.base_dir = support.make_temp_dir(self)
        self.store = JsonPersistenceStore(self.base_dir)
        self.task = Task.create(
            title="持久化任务", project="proj-1", initiator="pm-1",
            task_id="tsk_" + "1" * 32,
        )

    def test_empty_document_has_schema_and_namespaces(self):
        doc = self.store.load_document()
        self.assertEqual(doc["schema_version"], SCHEMA_VERSION)
        self.assertEqual(set(doc["namespaces"]), set(NAMESPACES))
        for name in NAMESPACES:
            self.assertEqual(doc["namespaces"][name], {})

    def test_task_artifact_work_record_roundtrip_across_instances(self):
        task_store = PersistentTaskStore(self.store)
        task_store.save(self.task.to_dict())
        artifacts = ArtifactCatalog(self.store)
        artifact = artifacts.record(
            task_id=self.task.task_id,
            name="src/evilswe/persistence/store.py",
            kind="code",
            git_sha=SHA_A,
            doc_version="v1.0",
        )
        records = WorkRecordLog(self.store)
        work = records.record(
            self.task.task_id,
            "note",
            payload={"text": "落库检查", "artifact_id": artifact["artifact_id"]},
        )

        restarted_store = JsonPersistenceStore(self.base_dir)
        restarted_tasks = PersistentTaskStore(restarted_store)
        self.assertTrue(restarted_tasks.exists(self.task.task_id))
        self.assertEqual(
            restarted_tasks.load(self.task.task_id), self.task.to_dict()
        )
        self.assertEqual(restarted_tasks.list_task_ids(), [self.task.task_id])
        export = restarted_tasks.export()
        self.assertEqual(export["count"], 1)
        self.assertEqual(export["schema_version"], SCHEMA_VERSION)
        self.assertEqual(export["tasks"][0]["task_id"], self.task.task_id)

        catalog = ArtifactCatalog(restarted_store)
        stored = catalog.get(artifact["artifact_id"])
        self.assertEqual(stored["git_sha"], SHA_A)
        self.assertEqual(stored["doc_version"], "v1.0")
        self.assertEqual(
            [item["artifact_id"] for item in catalog.list(self.task.task_id)],
            [artifact["artifact_id"]],
        )
        log = WorkRecordLog(restarted_store)
        loaded = log.list(self.task.task_id)
        self.assertEqual([item["record_id"] for item in loaded], [work["record_id"]])
        self.assertEqual(loaded[0]["payload"]["artifact_id"], artifact["artifact_id"])

    def test_artifact_binding_fields_and_orphan_scan_zero(self):
        self.assertEqual(
            tuple(ARTIFACT_BINDING_FIELDS), ("git_sha", "doc_version")
        )
        catalog = ArtifactCatalog(self.store)
        bound = catalog.record(
            task_id=self.task.task_id,
            name="docs/issue-16/spec.md",
            kind="doc",
            git_sha=SHA_B,
            doc_version="v1.0",
        )
        report = catalog.scan()
        self.assertEqual(report["total"], 1)
        self.assertEqual(report["bound"], 1)
        self.assertEqual(report["orphan_count"], 0)
        self.assertEqual(report["orphan_ids"], [])
        self.assertTrue(catalog.is_bound(bound))

    def test_unbound_artifact_record_rejected(self):
        catalog = ArtifactCatalog(self.store)
        cases = [
            {"git_sha": "", "doc_version": "v1.0"},
            {"git_sha": SHA_A, "doc_version": ""},
            {"git_sha": "short", "doc_version": "v1.0"},
            {"git_sha": SHA_A, "doc_version": None},
            {"git_sha": None, "doc_version": "v1.0"},
        ]
        for case in cases:
            with self.assertRaises(PersistenceError) as ctx:
                catalog.record(
                    task_id=self.task.task_id,
                    name="游离",
                    kind="code",
                    **case,
                )
            self.assertEqual(
                ctx.exception.reason, REASON_ARTIFACT_UNBOUND, case
            )
        self.assertEqual(catalog.list_ids(), [])
        self.assertEqual(catalog.scan()["total"], 0)

    def test_orphan_scan_detects_unbound_record(self):
        catalog = ArtifactCatalog(self.store)
        self.store.put(
            "artifacts",
            "art_" + "9" * 32,
            {
                "schema_version": SCHEMA_VERSION,
                "artifact_id": "art_" + "9" * 32,
                "task_id": self.task.task_id,
                "name": "游离产物",
                "kind": "code",
                "git_sha": "",
                "doc_version": "",
            },
        )
        report = catalog.scan()
        self.assertEqual(report["total"], 1)
        self.assertEqual(report["bound"], 0)
        self.assertEqual(report["orphan_count"], 1)
        self.assertEqual(report["orphan_ids"], ["art_" + "9" * 32])

    def test_atomic_write_failure_keeps_previous_document(self):
        self.store.put("tasks", self.task.task_id, self.task.to_dict())
        before = self.store.load_document()
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(PersistenceError) as ctx:
                self.store.put(
                    "tasks", self.task.task_id, dict(
                        self.task.to_dict(), status="completed"
                    )
                )
            self.assertEqual(ctx.exception.reason, REASON_STORE_ERROR)
        self.assertEqual(self.store.load_document(), before)
        leftovers = [n for n in os.listdir(self.base_dir) if ".tmp" in n]
        self.assertEqual(leftovers, [])

    def test_serialization_failure_rolls_back_and_cleans_temp(self):
        self.store.put("tasks", self.task.task_id, self.task.to_dict())
        before = self.store.load_document()
        with self.assertRaises(PersistenceError) as ctx:
            self.store.put(
                "tasks", self.task.task_id, {"bad": object()}
            )
        self.assertEqual(ctx.exception.reason, REASON_STORE_ERROR)
        self.assertEqual(self.store.load_document(), before)
        leftovers = [n for n in os.listdir(self.base_dir) if ".tmp" in n]
        self.assertEqual(leftovers, [])

    def test_corrupt_state_file_rejected(self):
        with open(self.store.state_path, "w", encoding="utf-8") as fh:
            fh.write('{"schema_version": 1, "namespaces": {')
        with self.assertRaises(PersistenceError) as ctx:
            self.store.load_document()
        self.assertEqual(ctx.exception.reason, REASON_STORE_ERROR)

    def test_invalid_namespace_and_record_keys_rejected(self):
        with self.assertRaises(PersistenceError) as ctx:
            self.store.put("unknown_namespace", "k", {})
        self.assertEqual(ctx.exception.reason, REASON_INVALID_PERSISTENCE_RECORD)
        with self.assertRaises(PersistenceError) as ctx:
            self.store.put("tasks", "", {})
        self.assertEqual(ctx.exception.reason, REASON_INVALID_PERSISTENCE_RECORD)

    def test_default_checkpoint_interval_satisfies_nfr001(self):
        self.assertLessEqual(CHECKPOINT_INTERVAL_SECONDS, 60)
        self.assertGreater(CHECKPOINT_INTERVAL_SECONDS, 0)


if __name__ == "__main__":
    unittest.main()