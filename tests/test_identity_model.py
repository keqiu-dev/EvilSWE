"""身份模型：十项属性、唯一标识生成、不可变性与序列化往返。"""

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.identity.catalog import BASELINE_ATTRIBUTES  # noqa: E402
from evilswe.identity.errors import REASON_IMMUTABLE_ATTRIBUTE, IdentityError  # noqa: E402
from evilswe.identity.model import WORKER_ID_PATTERN, WorkerIdentity  # noqa: E402


class WorkerIdentityTest(unittest.TestCase):
    def setUp(self):
        self.registry = support.make_registry(self)

    def test_worker_id_is_unique_and_well_formed(self):
        a = self.registry.create(attributes=support.sample_attributes())
        b = self.registry.create(attributes=support.sample_attributes(role="reviewer"))
        self.assertNotEqual(a.worker_id, b.worker_id)
        self.assertRegex(a.worker_id, WORKER_ID_PATTERN)
        self.assertTrue(re.fullmatch(r"wkr_[0-9a-f]{32}", a.worker_id))

    def test_ten_attributes_present_after_create(self):
        worker = self.registry.create(attributes=support.sample_attributes())
        for name in BASELINE_ATTRIBUTES:
            self.assertIn(name, worker.attributes)
        self.assertEqual(set(worker.attributes) - set(BASELINE_ATTRIBUTES), set())

    def test_identity_attribute_binds_unique_id(self):
        worker = self.registry.create(
            attributes=support.sample_attributes(), label="架构师-A"
        )
        self.assertEqual(worker.attributes["identity"]["worker_id"], worker.worker_id)
        self.assertEqual(worker.attributes["identity"]["label"], "架构师-A")

    def test_initial_status_is_created_and_audited(self):
        worker = self.registry.create(attributes=support.sample_attributes())
        self.assertEqual(worker.status, "created")
        self.assertEqual(worker.schema_version, 1)
        self.assertEqual(len(worker.transitions), 1)
        self.assertEqual(worker.transitions[0]["to"], "created")
        self.assertIsNone(worker.transitions[0]["from"])

    def test_identity_attribute_is_immutable(self):
        worker = self.registry.create(attributes=support.sample_attributes())
        with self.assertRaises(IdentityError) as ctx:
            self.registry.update_attributes(
                worker.worker_id, {"identity": {"worker_id": "wkr_other", "label": "x"}}
            )
        self.assertEqual(ctx.exception.reason, REASON_IMMUTABLE_ATTRIBUTE)
        self.assertEqual(
            self.registry.get(worker.worker_id).attributes["identity"]["worker_id"],
            worker.worker_id,
        )

    def test_serialization_roundtrip_preserves_all_attributes(self):
        worker = self.registry.create(attributes=support.sample_attributes())
        data = worker.to_dict()
        restored = WorkerIdentity.from_dict(data, self.registry.catalog)
        self.assertEqual(restored.to_dict(), data)
        self.assertEqual(restored.worker_id, worker.worker_id)
        self.assertEqual(restored.attributes, worker.attributes)

    def test_explicit_duplicate_worker_id_rejected(self):
        worker = self.registry.create(attributes=support.sample_attributes())
        with self.assertRaises(IdentityError) as ctx:
            self.registry.create(
                attributes=support.sample_attributes(), worker_id=worker.worker_id
            )
        self.assertEqual(ctx.exception.reason, "duplicate_worker")


if __name__ == "__main__":
    unittest.main()