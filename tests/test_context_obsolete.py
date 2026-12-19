"""过期信息识别测试（Issue #26 / SRS §5.4 ④：识别过期或已被取代的信息）。

断言口径：失效/被取代记忆不进入默认上下文；绑定版本落后于当前基线
（旧 doc_version 或非当前 git_sha）的文档条目标记 obsolete 并默认排除。
"""

import json
import os
import unittest

import support
from support import (
    CONTEXT_DOC_VERSION,
    CONTEXT_GIT_SHA,
    CONTEXT_TASK_ID,
    make_context_manager,
    memory_context,
    seed_context_fixture,
)

from evilswe.context import BLOCK_DOCUMENTS, BLOCK_MEMORIES


class ContextObsoleteTest(unittest.TestCase):
    def setUp(self):
        self.manager = make_context_manager(self)
        self.fixture = seed_context_fixture(self.manager)

    def _assemble(self):
        return self.manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )

    def _manager_with_obsolete_config(self, **overrides):
        with open(support.CONTEXT_CONFIG_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        data["obsolete"].update(overrides)
        path = os.path.join(
            support.make_temp_dir(self), "context-model.json"
        )
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        manager = make_context_manager(self, config_path=path)
        seed_context_fixture(manager)
        return manager

    def test_invalid_memory_excluded_by_default(self):
        context = self._assemble()
        contents = [
            entry["content"] for entry in context["blocks"][BLOCK_MEMORIES]
        ]
        self.assertNotIn("过期经验：上下文只重放事件不快照", contents)
        invalid_ids = [
            item["entry_id"] for item in context["obsolete"]["invalid_memories"]
        ]
        self.assertIn(self.fixture["invalid"]["entry_id"], invalid_ids)

    def test_superseded_memory_excluded_and_listed(self):
        old = self.manager.memory.add_entry(
            support.sample_memory_entry(
                layer="department",
                content="旧口径：上下文只重放事件不保存快照",
                topics=["上下文"],
                created_at="2026-12-19T11:40:00+00:00",
            )
        )
        new = self.manager.memory.add_entry(
            support.sample_memory_entry(
                layer="department",
                content="新口径：重放组装后落快照服务跨会话",
                topics=["上下文"],
                created_at="2026-12-19T11:41:00+00:00",
            )
        )
        self.manager.memory.supersede(old["entry_id"], new["entry_id"], reason="口径升级")
        context = self._assemble()
        contents = [entry["content"] for entry in context["blocks"][BLOCK_MEMORIES]]
        self.assertNotIn("旧口径：上下文只重放事件不保存快照", contents)
        obsolete_ids = {
            item["entry_id"] for item in context["obsolete"]["invalid_memories"]
        }
        self.assertIn(old["entry_id"], obsolete_ids)
        self.assertIn(self.fixture["invalid"]["entry_id"], obsolete_ids)

    def test_stale_document_excluded_and_listed(self):
        stale = self.manager.artifacts.record(
            CONTEXT_TASK_ID,
            "docs/old-spec.md",
            "spec",
            git_sha="d" * 40,
            doc_version="v0.9",
        )
        context = self._assemble()
        doc_ids = [
            entry["artifact_id"] for entry in context["blocks"][BLOCK_DOCUMENTS]
        ]
        self.assertNotIn(stale["artifact_id"], doc_ids)
        stale_listed = {
            item["artifact_id"] for item in context["obsolete"]["stale_documents"]
        }
        self.assertIn(stale["artifact_id"], stale_listed)
        for item in context["obsolete"]["stale_documents"]:
            if item["artifact_id"] == stale["artifact_id"]:
                self.assertEqual(item["doc_version"], "v0.9")
                self.assertEqual(item["git_sha"], "d" * 40)

    def test_current_binding_documents_kept(self):
        context = self._assemble()
        kinds = sorted(
            entry["kind"] for entry in context["blocks"][BLOCK_DOCUMENTS]
        )
        self.assertEqual(kinds, ["plan", "spec"])
        for entry in context["blocks"][BLOCK_DOCUMENTS]:
            self.assertEqual(entry["doc_version"], CONTEXT_DOC_VERSION)
            self.assertEqual(entry["git_sha"], CONTEXT_GIT_SHA)

    def test_obsolete_stats_counted(self):
        self.manager.artifacts.record(
            CONTEXT_TASK_ID,
            "docs/old-plan.md",
            "plan",
            git_sha=CONTEXT_GIT_SHA,
            doc_version="v0.9",
        )
        context = self._assemble()
        stats = context["stats"]["obsolete"]
        self.assertEqual(stats["invalid_memories"], 1)
        self.assertEqual(stats["stale_documents"], 1)

    def test_invalid_memory_included_when_exclude_switch_false(self):
        manager = self._manager_with_obsolete_config(
            exclude_invalid_memory=False
        )
        context = manager.assemble(
            CONTEXT_TASK_ID, recall_context=memory_context()
        )
        contents = [
            entry["content"] for entry in context["blocks"][BLOCK_MEMORIES]
        ]
        self.assertIn("过期经验：上下文只重放事件不快照", contents)
        self.assertEqual(context["obsolete"]["invalid_memories"], [])
        self.assertEqual(
            context["stats"]["obsolete"]["invalid_memories"], 0
        )

    def test_invalid_memory_audit_not_limited_to_top_k_window(self):
        for index in range(25):
            self.manager.memory.add_entry(
                support.sample_memory_entry(
                    layer="department",
                    content="较新有效记忆 %02d：挤占 top-20 召回窗口" % index,
                    topics=["上下文"],
                    created_at="2026-12-19T11:50:%02d+00:00" % index,
                )
            )
        context = self._assemble()
        contents = [
            entry["content"] for entry in context["blocks"][BLOCK_MEMORIES]
        ]
        self.assertNotIn("过期经验：上下文只重放事件不快照", contents)
        obsolete_ids = {
            item["entry_id"]
            for item in context["obsolete"]["invalid_memories"]
        }
        self.assertIn(self.fixture["invalid"]["entry_id"], obsolete_ids)
        self.assertEqual(
            context["stats"]["obsolete"]["invalid_memories"],
            len(context["obsolete"]["invalid_memories"]),
        )

    def test_non_document_kinds_not_in_documents_block(self):
        code = self.manager.artifacts.record(
            CONTEXT_TASK_ID,
            "src/main.py",
            "code",
            git_sha=CONTEXT_GIT_SHA,
            doc_version=CONTEXT_DOC_VERSION,
        )
        context = self._assemble()
        ids = [
            entry["artifact_id"] for entry in context["blocks"][BLOCK_DOCUMENTS]
        ]
        self.assertNotIn(code["artifact_id"], ids)


if __name__ == "__main__":
    unittest.main()
