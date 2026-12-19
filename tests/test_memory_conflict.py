"""冲突识别与失效管理测试（Issue #24 / SRS §5.3、任务 09 验收标准 4/5）。

冲突判据：`doc_version` 为主判据（与当前已确认设计比对），主题交集决定比较范围；
同版本或主题不相交即不构成冲突（正反例都覆盖）。失效：标记不删除，默认召回排除。
"""

import json
import os
import tempfile
import unittest

from support import (
    MEMORY_CONFIG_PATH,
    MEMORY_GIT_SHA,
    make_memory_manager,
    memory_context,
    sample_memory_entry,
)


def _config_with_conflict(**conflict):
    """按给定 conflict 段派生模型配置，用于验证判据字段确由配置驱动。"""
    with open(MEMORY_CONFIG_PATH, encoding="utf-8") as fh:
        data = json.load(fh)
    data["conflict"] = conflict
    directory = tempfile.mkdtemp(prefix="evilswe-memory-conflict-")
    path = os.path.join(directory, "memory-model.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    return path


class ConflictDetectionTest(unittest.TestCase):
    def setUp(self):
        self.manager = make_memory_manager(self)
        self.entry = self.manager.add_entry(
            sample_memory_entry(layer="department", content="记忆存于单库多命名空间", topics=["记忆分层"])
        )
        self.recalled = self.manager.recall(memory_context())

    def test_conflict_flagged_against_newer_confirmed_design(self):
        report = self.manager.detect_conflicts(
            self.recalled, {"doc_version": "v2.0", "topics": ["记忆分层"], "git_sha": "d" * 40}
        )
        self.assertEqual(report["count"], 1)
        conflict = report["conflicts"][0]
        self.assertEqual(conflict["entry_id"], self.entry["entry_id"])
        self.assertEqual(conflict["entry_doc_version"], "v1.0")
        self.assertEqual(conflict["current_doc_version"], "v2.0")
        self.assertIn("记忆分层", conflict["topics"])
        self.assertTrue(report["hint"])

    def test_same_doc_version_is_not_conflict(self):
        report = self.manager.detect_conflicts(
            self.recalled, {"doc_version": "v1.0", "topics": ["记忆分层"]}
        )
        self.assertEqual(report["count"], 0)
        self.assertEqual(report["hint"], "")

    def test_disjoint_topics_not_conflict(self):
        report = self.manager.detect_conflicts(
            self.recalled, {"doc_version": "v2.0", "topics": ["部署拓扑"]}
        )
        self.assertEqual(report["count"], 0)

    def test_entry_without_topics_not_compared(self):
        self.manager.add_entry(
            sample_memory_entry(layer="group", content="无主题条目", topics=[])
        )
        recalled = self.manager.recall(memory_context())
        report = self.manager.detect_conflicts(
            recalled, {"doc_version": "v2.0", "topics": ["持久化"]}
        )
        self.assertEqual(report["checked"], len(recalled["entries"]))
        self.assertEqual(report["count"], 0)
        self.assertTrue(report["checked"] > 0)

    def test_multiple_confirmed_designs_supported(self):
        report = self.manager.detect_conflicts(
            self.recalled,
            [
                {"doc_version": "v1.0", "topics": ["记忆分层"]},
                {"doc_version": "v2.1", "topics": ["记忆分层"]},
            ],
        )
        self.assertEqual(report["count"], 1)
        self.assertEqual(report["conflicts"][0]["current_doc_version"], "v2.1")

    def test_invalid_design_target_rejected(self):
        from evilswe.memory import MemoryError

        for design in ({}, {"doc_version": ""}, "v1.0"):
            with self.assertRaises(MemoryError):
                self.manager.detect_conflicts(self.recalled, design)

    def test_flag_conflicts_persists_marker_and_prompt(self):
        report = self.manager.flag_conflicts(
            self.recalled, {"doc_version": "v2.0", "topics": ["记忆分层"]}
        )
        self.assertEqual(report["count"], 1)
        stored = self.manager.get(self.entry["entry_id"])
        self.assertTrue(stored["conflict"]["detected"])
        self.assertEqual(stored["conflict"]["current_doc_version"], "v2.0")
        self.assertIn("核对", stored["conflict"]["hint"])
        self.assertEqual(stored["history"][-1]["action"], "conflict_flag")
        returned = [item for item in self.recalled["entries"] if item["entry_id"] == self.entry["entry_id"]]
        self.assertTrue(returned[0]["conflict"]["detected"])

    def test_flag_conflicts_leaves_other_entries_untouched(self):
        other = self.manager.add_entry(
            sample_memory_entry(layer="group", content="另一条经验", topics=["部署"])
        )
        recalled = self.manager.recall(memory_context())
        self.manager.flag_conflicts(recalled, {"doc_version": "v2.0", "topics": ["记忆分层"]})
        self.assertIsNone(self.manager.get(other["entry_id"])["conflict"])


class ConflictCriteriaConfigTest(unittest.TestCase):
    """冲突主判据/主题字段来自 config（memory-model.json），不在代码内写死。"""

    def test_same_doc_version_with_different_git_sha_is_conflict(self):
        # primary_fields 含 git_sha：文档版本一致但代码基线变化同样构成冲突
        manager = make_memory_manager(self)
        manager.add_entry(
            sample_memory_entry(layer="department", content="基线变更后的经验", topics=["记忆分层"])
        )
        report = manager.detect_conflicts(
            manager.recall(memory_context()),
            {"doc_version": "v1.0", "git_sha": "e" * 40, "topics": ["记忆分层"]},
        )
        self.assertEqual(report["count"], 1)
        self.assertEqual(report["conflicts"][0]["mismatched_fields"], ["git_sha"])

    def test_identical_primary_fields_are_not_conflict(self):
        manager = make_memory_manager(self)
        manager.add_entry(
            sample_memory_entry(layer="department", content="绑定一致的经验", topics=["记忆分层"])
        )
        report = manager.detect_conflicts(
            manager.recall(memory_context()),
            {"doc_version": "v1.0", "git_sha": MEMORY_GIT_SHA, "topics": ["记忆分层"]},
        )
        self.assertEqual(report["count"], 0)

    def test_primary_fields_from_config_drive_comparison(self):
        path = _config_with_conflict(primary_fields=["git_sha"], topic_field="topics")
        manager = make_memory_manager(self, config_path=path)
        manager.add_entry(
            sample_memory_entry(layer="department", content="仅代码基线为主判据", topics=["记忆分层"])
        )
        # doc_version 不同但 git_sha 相同：主判据（仅 git_sha）一致 → 不判冲突
        report = manager.detect_conflicts(
            manager.recall(memory_context()),
            {"doc_version": "v9.9", "git_sha": MEMORY_GIT_SHA, "topics": ["记忆分层"]},
        )
        self.assertEqual(report["count"], 0)

    def test_topic_field_from_config_drive_comparison(self):
        path = _config_with_conflict(primary_fields=["doc_version"], topic_field="topics_alt")
        manager = make_memory_manager(self, config_path=path)
        manager.add_entry(
            sample_memory_entry(layer="department", content="主题字段改名后不再比对", topics=["记忆分层"])
        )
        report = manager.detect_conflicts(
            manager.recall(memory_context()), {"doc_version": "v2.0", "topics": ["记忆分层"]}
        )
        self.assertEqual(report["count"], 0)


class ExpiryManagementTest(unittest.TestCase):
    def setUp(self):
        self.manager = make_memory_manager(self)

    def test_expired_entry_kept_but_excluded(self):
        entry = self.manager.add_entry(
            sample_memory_entry(layer="personal", content="过期的个人经验")
        )
        expired = self.manager.expire(entry["entry_id"], reason="已被新方案取代")
        self.assertEqual(expired["status"], "expired")
        self.assertEqual(expired["history"][-1]["action"], "expire")
        # 不物理删除：条目仍可按 ID 读回
        self.assertIsNotNone(self.manager.get(entry["entry_id"]))
        self.assertEqual(self.manager.list(layer="personal", status="expired")[0]["entry_id"], entry["entry_id"])
        self.assertEqual(self.manager.recall(memory_context())["count"], 0)

    def test_superseded_entry_links_replacement(self):
        old = self.manager.add_entry(
            sample_memory_entry(layer="department", content="旧规范：两位小数")
        )
        new = self.manager.add_entry(
            sample_memory_entry(layer="department", content="新规范：保留四位小数")
        )
        superseded = self.manager.supersede(old["entry_id"], new["entry_id"], reason="口径升级")
        self.assertEqual(superseded["status"], "superseded")
        self.assertEqual(superseded["superseded_by"], new["entry_id"])
        recalled = self.manager.recall(memory_context())
        self.assertEqual([item["entry_id"] for item in recalled["entries"]], [new["entry_id"]])

    def test_supersede_requires_same_layer(self):
        from evilswe.memory import MemoryError

        personal = self.manager.add_entry(sample_memory_entry(layer="personal"))
        department = self.manager.add_entry(sample_memory_entry(layer="department"))
        with self.assertRaises(MemoryError):
            self.manager.supersede(personal["entry_id"], department["entry_id"])

    def test_supersede_requires_existing_replacement(self):
        from evilswe.memory import MemoryError

        entry = self.manager.add_entry(sample_memory_entry(layer="group"))
        with self.assertRaises(MemoryError):
            self.manager.supersede(entry["entry_id"], "m_" + "f" * 32)

    def test_supersede_rejects_self(self):
        from evilswe.memory import MemoryError, REASON_INVALID_ENTRY

        entry = self.manager.add_entry(sample_memory_entry(layer="department"))
        with self.assertRaises(MemoryError) as ctx:
            self.manager.supersede(entry["entry_id"], entry["entry_id"])
        self.assertEqual(ctx.exception.reason, REASON_INVALID_ENTRY)
        self.assertEqual(self.manager.get(entry["entry_id"])["status"], "valid")

    def test_expire_unknown_entry_rejected(self):
        from evilswe.memory import MemoryError

        with self.assertRaises(MemoryError):
            self.manager.expire("m_" + "e" * 32)


if __name__ == "__main__":
    unittest.main()