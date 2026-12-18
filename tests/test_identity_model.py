"""身份模型：十项属性、唯一标识生成、不可变性与序列化往返。"""

import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.identity.catalog import BASELINE_ATTRIBUTES  # noqa: E402
from evilswe.identity.errors import (  # noqa: E402
    REASON_INCOMPLETE_PROFILE,
    REASON_IMMUTABLE_ATTRIBUTE,
    IdentityError,
)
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


class LegacyProfileCompatibilityTest(unittest.TestCase):
    """FR-2.2：配置追加非必填属性后，既有档案仍可读，缺失项取目录默认值。"""

    def setUp(self):
        self.tmpdir = support.make_temp_dir(self)
        self.base_dir = os.path.join(self.tmpdir, "store")

        extended = support.baseline_config()
        extended["attributes"].append(
            {
                "name": "project_affinity",
                "type": "list",
                "required": False,
                "mutable": True,
                "default": ["general"],
                "description": "跨项目经验亲和度（配置化新增属性）",
            }
        )
        self.old_config = support.write_config(
            self.tmpdir, support.baseline_config(), name="old-attributes.json"
        )
        self.new_config = support.write_config(
            self.tmpdir, extended, name="new-attributes.json"
        )

        # 旧配置下建档：档案里没有 project_affinity
        legacy = support.make_registry(
            self, config_path=self.old_config, base_dir=self.base_dir
        )
        self.worker_id = legacy.create(attributes=support.sample_attributes()).worker_id

    def new_registry(self):
        return support.make_registry(
            self, config_path=self.new_config, base_dir=self.base_dir
        )

    def test_missing_optional_attribute_reads_back_catalog_default(self):
        profile = self.new_registry().get(self.worker_id)
        self.assertEqual(profile.attributes["project_affinity"], ["general"])
        self.assertEqual(set(profile.attributes) - set(BASELINE_ATTRIBUTES), {"project_affinity"})

    def test_filled_default_is_persisted_and_stable_across_reads(self):
        registry = self.new_registry()
        registry.update_attributes(self.worker_id, {"level": "P6"})
        restarted = self.new_registry().get(self.worker_id)
        self.assertEqual(restarted.attributes["project_affinity"], ["general"])
        self.assertEqual(restarted.attributes["level"], "P6")

    def test_missing_required_attribute_is_not_silently_filled(self):
        """必填属性缺失必须由启动守卫拒绝（incomplete_profile），不得被默认值补齐。"""
        registry = self.new_registry()
        data = registry.store.load(self.worker_id)
        self.assertIsNotNone(data)
        del data["attributes"]["capability"]  # 必填且 default 为 []
        registry.store.save(data)

        with self.assertRaises(IdentityError) as ctx:
            registry.transition(self.worker_id, "started")
        self.assertEqual(ctx.exception.reason, REASON_INCOMPLETE_PROFILE)


class ExtensionCarrierTest(unittest.TestCase):
    """FR-1.3：`extension` 承载未在目录声明的额外键，且不替代十项基线属性。"""

    def setUp(self):
        self.base_dir = support.make_temp_dir(self)
        self.registry = support.make_registry(self, base_dir=self.base_dir)

    def _create(self, extension):
        return self.registry.create(
            attributes=support.sample_attributes(extension=extension)
        )

    def test_extension_accepted_and_read_back_across_instances(self):
        worker = self._create({"secret_sauce": "v1", "tags": ["a", "b"]})
        self.assertEqual(
            worker.attributes["extension"], {"secret_sauce": "v1", "tags": ["a", "b"]}
        )
        reloaded = support.make_registry(self, base_dir=self.base_dir).get(worker.worker_id)
        self.assertEqual(
            reloaded.attributes["extension"],
            {"secret_sauce": "v1", "tags": ["a", "b"]},
        )

    def test_extension_must_be_object(self):
        with self.assertRaises(IdentityError) as ctx:
            self._create(["not-a-dict"])
        self.assertEqual(ctx.exception.reason, "invalid_attribute")

    def test_extension_does_not_replace_baseline_attributes(self):
        worker = self._create({"identity": "wkr_overridden"})
        self.assertEqual(worker.attributes["identity"]["worker_id"], worker.worker_id)
        self.assertEqual(worker.attributes["extension"], {"identity": "wkr_overridden"})
        for name in BASELINE_ATTRIBUTES:
            self.assertIn(name, worker.attributes)

    def test_extension_is_mutable_and_audited(self):
        worker = self._create({"tier": 1})
        result = self.registry.update_attributes(
            worker.worker_id,
            {"extension": {"tier": 2}},
            actor="hr",
            reason="扩展位变更",
        )
        self.assertEqual(result["after"]["extension"], {"tier": 2})
        self.assertEqual(
            self.registry.get(worker.worker_id).attributes["extension"], {"tier": 2}
        )

    def test_extension_readable_via_attribute_subset(self):
        worker = self._create({"tier": 1})
        self.assertEqual(
            self.registry.get_attributes(worker.worker_id, ["extension"]),
            {"extension": {"tier": 1}},
        )

    def test_undeclared_top_level_attribute_still_rejected(self):
        """扩展键必须走 extension 桶，顶层未声明键仍按 invalid_attribute 拒绝。"""
        with self.assertRaises(IdentityError) as ctx:
            self.registry.create(
                attributes=support.sample_attributes(secret_sauce="v1")
            )
        self.assertEqual(ctx.exception.reason, "invalid_attribute")

    def test_extension_non_object_in_archive_rejected_on_read(self):
        worker = self._create({"tier": 1})
        data = self.registry.store.load(worker.worker_id)
        self.assertIsNotNone(data)
        data["attributes"]["extension"] = "broken"
        self.registry.store.save(data)

        with self.assertRaises(IdentityError) as ctx:
            self.registry.get(worker.worker_id)
        self.assertEqual(ctx.exception.reason, "invalid_attribute")


if __name__ == "__main__":
    unittest.main()