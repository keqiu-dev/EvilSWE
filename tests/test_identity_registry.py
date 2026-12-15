"""档案查询、属性修改与 Experience 任务索引挂接（NFR-005 / NFR-006 落点）。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.identity.errors import (  # noqa: E402
    REASON_IMMUTABLE_ATTRIBUTE,
    REASON_INVALID_ATTRIBUTE,
    REASON_WORKER_NOT_FOUND,
    IdentityError,
)


class ProfileQueryTest(unittest.TestCase):
    def setUp(self):
        self.registry = support.make_registry(self)
        self.worker = self.registry.create(
            attributes=support.sample_attributes(), label="工程师-B"
        )

    def test_unknown_worker_not_found(self):
        with self.assertRaises(IdentityError) as ctx:
            self.registry.get("wkr_0123456789abcdef0123456789abcdef")
        self.assertEqual(ctx.exception.reason, REASON_WORKER_NOT_FOUND)

    def test_get_attributes_subset(self):
        subset = self.registry.get_attributes(
            self.worker.worker_id, ["department", "level"]
        )
        self.assertEqual(subset, {"department": "software", "level": "P5"})

    def test_get_attributes_unknown_name_rejected(self):
        with self.assertRaises(IdentityError) as ctx:
            self.registry.get_attributes(self.worker.worker_id, ["no_such_attribute"])
        self.assertEqual(ctx.exception.reason, REASON_INVALID_ATTRIBUTE)

    def test_full_profile_read_back(self):
        profile = self.registry.get(self.worker.worker_id)
        self.assertEqual(profile.attributes["department"], "software")
        self.assertEqual(profile.attributes["capability"], ["python", "code-review"])


class AttributeUpdateTest(unittest.TestCase):
    def setUp(self):
        self.registry = support.make_registry(self)
        self.worker = self.registry.create(attributes=support.sample_attributes())

    def test_transfer_department(self):
        result = self.registry.update_attributes(
            self.worker.worker_id, {"department": "architecture"}, actor="hr"
        )
        self.assertEqual(result["before"]["department"], "software")
        self.assertEqual(result["after"]["department"], "architecture")
        self.assertEqual(
            self.registry.get(self.worker.worker_id).attributes["department"],
            "architecture",
        )
        self.assertEqual(result["changes"][0]["attribute"], "department")

    def test_promotion_changes_level(self):
        self.registry.update_attributes(self.worker.worker_id, {"level": "P6"}, actor="hr")
        self.assertEqual(
            self.registry.get(self.worker.worker_id).attributes["level"], "P6"
        )

    def test_multiple_attributes_in_one_update(self):
        result = self.registry.update_attributes(
            self.worker.worker_id,
            {"department": "qa", "level": "P4", "capability": ["testing"]},
        )
        self.assertEqual(
            sorted(c["attribute"] for c in result["changes"]),
            ["capability", "department", "level"],
        )

    def test_immutable_attribute_rejected(self):
        with self.assertRaises(IdentityError) as ctx:
            self.registry.update_attributes(
                self.worker.worker_id, {"identity": {"worker_id": "wkr_x", "label": "x"}}
            )
        self.assertEqual(ctx.exception.reason, REASON_IMMUTABLE_ATTRIBUTE)

    def test_undeclared_attribute_rejected(self):
        with self.assertRaises(IdentityError) as ctx:
            self.registry.update_attributes(self.worker.worker_id, {"salary": 100})
        self.assertEqual(ctx.exception.reason, REASON_INVALID_ATTRIBUTE)

    def test_wrong_type_rejected(self):
        with self.assertRaises(IdentityError) as ctx:
            self.registry.update_attributes(self.worker.worker_id, {"capability": "python"})
        self.assertEqual(ctx.exception.reason, REASON_INVALID_ATTRIBUTE)

    def test_update_records_audit_with_actor(self):
        self.registry.update_attributes(
            self.worker.worker_id, {"level": "P6"}, actor="hr", reason="晋升评审通过"
        )
        profile = self.registry.get(self.worker.worker_id)
        audit = profile.attribute_changes[-1]
        self.assertEqual(audit["actor"], "hr")
        self.assertEqual(audit["reason"], "晋升评审通过")
        self.assertEqual(audit["changes"][0]["after"], "P6")


class ExperienceIndexTest(unittest.TestCase):
    """验收标准 5：经历记录可追溯。"""

    def setUp(self):
        self.registry = support.make_registry(self)
        self.worker = self.registry.create(attributes=support.sample_attributes())

    def test_append_task_index_entry(self):
        entry = self.registry.append_experience(
            self.worker.worker_id, task_id="T-0001", status="in_progress"
        )
        self.assertEqual(entry["task_id"], "T-0001")
        self.assertEqual(entry["status"], "in_progress")
        self.assertIn("bound_at", entry)
        index = self.registry.get(self.worker.worker_id).attributes["experience"][
            "task_index"
        ]
        self.assertEqual([e["task_id"] for e in index], ["T-0001"])

    def test_task_status_carries_over(self):
        self.registry.append_experience(
            self.worker.worker_id, task_id="T-0002", status="in_progress"
        )
        self.registry.set_task_status(self.worker.worker_id, "T-0002", "done")
        index = self.registry.get(self.worker.worker_id).attributes["experience"][
            "task_index"
        ]
        self.assertEqual(index[0]["status"], "done")

    def test_artifact_refs_bind_git_sha_and_doc_version(self):
        self.registry.append_experience(
            self.worker.worker_id,
            task_id="T-0003",
            status="done",
            artifact_refs=[{"git_sha": "a" * 40, "doc_version": "v1.0"}],
        )
        index = self.registry.get(self.worker.worker_id).attributes["experience"][
            "task_index"
        ]
        self.assertEqual(index[0]["artifact_refs"][0]["doc_version"], "v1.0")

    def test_duplicate_task_id_rejected(self):
        self.registry.append_experience(
            self.worker.worker_id, task_id="T-0004", status="in_progress"
        )
        with self.assertRaises(IdentityError) as ctx:
            self.registry.append_experience(
                self.worker.worker_id, task_id="T-0004", status="in_progress"
            )
        self.assertEqual(ctx.exception.reason, REASON_INVALID_ATTRIBUTE)

    def test_unknown_task_status_rejected(self):
        self.registry.append_experience(
            self.worker.worker_id, task_id="T-0005", status="in_progress"
        )
        with self.assertRaises(IdentityError) as ctx:
            self.registry.set_task_status(self.worker.worker_id, "T-0005", "whatever")
        self.assertEqual(ctx.exception.reason, REASON_INVALID_ATTRIBUTE)


if __name__ == "__main__":
    unittest.main()