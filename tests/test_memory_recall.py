"""分层召回与合并测试（Issue #24 / M2 判据 ③：五层合并召回 top-20）。

断言口径：默认只召回 valid；层内按适用范围隔离（个人/小组/部门/项目），
项目记忆跨项目默认拒绝（NFR-008），组织记忆默认只召回已验证条目；
各层候选合并去重后统一排序取 top-20。
"""

import unittest

from support import make_memory_manager, memory_context, sample_memory_entry

WORKER_B = "wkr_" + "b" * 32


def _seed_five_layers(manager):
    entries = []
    for index, layer in enumerate(("personal", "group", "department", "project")):
        entries.append(
            manager.add_entry(
                sample_memory_entry(
                    layer=layer,
                    content="%s 层经验 %d" % (layer, index),
                    topics=["分层"],
                    created_at="2026-12-19T10:0%d:00+00:00" % index,
                )
            )
        )
    entries.append(
        manager.add_entry(
            sample_memory_entry(
                layer="organization",
                content="组织层已验证实践",
                topics=["分层"],
                verified=True,
                created_at="2026-12-19T10:09:00+00:00",
            )
        )
    )
    return entries


class LayeredRecallTest(unittest.TestCase):
    def setUp(self):
        self.manager = make_memory_manager(self)

    def test_five_layers_recalled_in_one_pass(self):
        _seed_five_layers(self.manager)
        result = self.manager.recall(memory_context())
        self.assertEqual(result["count"], 5)
        self.assertEqual(
            result["by_layer"],
            {
                "personal": 1,
                "group": 1,
                "department": 1,
                "project": 1,
                "organization": 1,
            },
        )
        self.assertEqual(
            [entry["layer"] for entry in result["entries"]],
            ["personal", "group", "department", "project", "organization"],
        )

    def test_every_entry_carries_source_scope_status(self):
        _seed_five_layers(self.manager)
        for entry in self.manager.recall(memory_context())["entries"]:
            self.assertTrue(entry["source"]["ref"])
            self.assertTrue(entry["scope"]["id"])
            self.assertIn(entry["status"], ("valid", "expired", "superseded"))

    def test_personal_memory_isolated_by_worker(self):
        _seed_five_layers(self.manager)
        other = self.manager.recall(memory_context(worker_id=WORKER_B))
        self.assertEqual(other["by_layer"]["personal"], 0)
        self.assertEqual(other["by_layer"]["group"], 1)

    def test_group_memory_requires_membership(self):
        _seed_five_layers(self.manager)
        result = self.manager.recall(memory_context(groups=[]))
        self.assertEqual(result["by_layer"]["group"], 0)

    def test_department_memory_requires_department(self):
        _seed_five_layers(self.manager)
        result = self.manager.recall(memory_context(department="dept_hardware"))
        self.assertEqual(result["by_layer"]["department"], 0)

    def test_project_memory_default_denied_across_projects(self):
        entry = self.manager.add_entry(
            sample_memory_entry(layer="project", scope={"kind": "project", "id": "proj-2"})
        )
        result = self.manager.recall(memory_context(project="proj-1"))
        self.assertEqual(result["count"], 0)
        self.assertEqual(result["excluded"]["out_of_scope"], 1)
        own = self.manager.recall(memory_context(project="proj-2"))
        self.assertEqual([item["entry_id"] for item in own["entries"]], [entry["entry_id"]])

    def test_organization_memory_requires_verified(self):
        self.manager.register_organization_experience("待验证经验", actor="dept_x")
        verified = self.manager.register_organization_experience(
            "已验证实践经验", actor="dept_x", verified=True
        )
        result = self.manager.recall(memory_context())
        self.assertEqual([item["entry_id"] for item in result["entries"]], [verified["entry_id"]])
        self.assertEqual(result["excluded"]["unverified_organization"], 1)

    def test_dedupe_merges_same_content_across_layers(self):
        self.manager.add_entry(
            sample_memory_entry(
                layer="personal",
                content="原子写纪律：tmp + fsync + os.replace",
                topics=["原子写"],
                created_at="2026-12-19T10:00:00+00:00",
            )
        )
        self.manager.add_entry(
            sample_memory_entry(
                layer="department",
                content="原子写纪律：tmp  +  fsync + os.replace",
                topics=["原子写"],
                created_at="2026-12-19T11:00:00+00:00",
            )
        )
        result = self.manager.recall(memory_context())
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["candidates"], 2)
        self.assertEqual(result["deduped"], 1)
        self.assertEqual(result["entries"][0]["layer"], "personal")

    def test_top_20_truncation(self):
        for index in range(25):
            self.manager.add_entry(
                sample_memory_entry(
                    layer="department",
                    content="部门经验 %02d" % index,
                    topics=["经验"],
                    created_at="2026-12-19T10:%02d:00+00:00" % index,
                )
            )
        result = self.manager.recall(memory_context())
        self.assertEqual(result["candidates"], 25)
        self.assertEqual(result["count"], 20)
        self.assertEqual(len(result["entries"]), 20)
        self.assertEqual(result["top_k"], 20)
        # 同层内按时间倒序：最新的 20 条入选（10:24 ~ 10:05）
        self.assertIn("部门经验 24", result["entries"][0]["content"])
        self.assertNotIn("部门经验 00", [item["content"] for item in result["entries"]])

    def test_custom_top_k_respected(self):
        for index in range(5):
            self.manager.add_entry(
                sample_memory_entry(layer="group", content="小组经验 %d" % index)
            )
        self.assertEqual(self.manager.recall(memory_context(), top_k=3)["count"], 3)

    def test_invalid_entries_excluded_by_default_but_recallable_for_audit(self):
        entry = self.manager.add_entry(
            sample_memory_entry(layer="personal", content="过期经验")
        )
        self.manager.expire(entry["entry_id"], reason="被新方案取代")
        default = self.manager.recall(memory_context())
        self.assertEqual(default["count"], 0)
        self.assertEqual(default["excluded"]["invalid_status"], 1)
        audit = self.manager.recall(memory_context(), include_invalid=True)
        self.assertEqual([item["entry_id"] for item in audit["entries"]], [entry["entry_id"]])

    def test_empty_context_recalls_only_verified_organization_memory(self):
        _seed_five_layers(self.manager)
        result = self.manager.recall({})
        # 组织记忆默认仅召回已验证条目，且不依赖项目/部门主体（跨项目复用）
        self.assertEqual(result["by_layer"]["organization"], 1)
        for layer in ("personal", "group", "department", "project"):
            self.assertEqual(result["by_layer"][layer], 0)

    def test_invalid_top_k_rejected(self):
        from evilswe.memory import MemoryError

        for top_k in (0, -1, True):
            with self.assertRaises(MemoryError):
                self.manager.recall(memory_context(), top_k=top_k)


if __name__ == "__main__":
    unittest.main()