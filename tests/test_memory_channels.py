"""四类记忆写入通道测试（Issue #24 / 任务 09 工作范围第 2 条）。

个人 ← `WorkRecordLog`；小组/部门 ← 黑板 decision_record / knowledge_share /
result_publication；项目 ← `ArtifactCatalog` 工程产物引用；组织 ← 跨项目经验登记。
只调用既有构件公共 API，不改动其源码（NFR-004）。
"""

import unittest

from support import MEMORY_CLOCK, MEMORY_GIT_SHA, make_memory_manager, make_temp_dir

from evilswe.blackboard import BlackboardCatalog, BlackboardManager, BlackboardStore
from evilswe.memory import (
    REASON_INVALID_ENTRY,
    MemoryError,
)
from evilswe.persistence import ArtifactCatalog, JsonPersistenceStore, WorkRecordLog

WORKER = "wkr_" + "a" * 32


def _persistence(testcase):
    return JsonPersistenceStore(make_temp_dir(testcase))


class PersonalChannelTest(unittest.TestCase):
    def test_work_record_settles_personal_memory(self):
        store = _persistence(self)
        log = WorkRecordLog(store, now_fn=lambda: MEMORY_CLOCK)
        record = log.record(
            "tsk_1", "transition", payload={"to": "running", "note": "先落检查点再执行"}
        )
        manager = make_memory_manager(self)
        entry = manager.settle_from_work_record(
            record,
            WORKER,
            topics=["检查点"],
        )
        self.assertEqual(entry["layer"], "personal")
        self.assertEqual(entry["scope"], {"kind": "worker", "id": WORKER})
        self.assertEqual(entry["source"]["kind"], "work_record")
        self.assertEqual(entry["source"]["ref"], record["record_id"])
        self.assertEqual(entry["source"]["task_id"], "tsk_1")
        self.assertEqual(entry["status"], "valid")
        self.assertEqual(manager.get(entry["entry_id"])["content"], entry["content"])

    def test_explicit_content_overrides_payload_derivation(self):
        store = _persistence(self)
        record = WorkRecordLog(store, now_fn=lambda: MEMORY_CLOCK).record("tsk_1", "note")
        manager = make_memory_manager(self)
        entry = manager.settle_from_work_record(record, WORKER, content="结论：先写测试")
        self.assertEqual(entry["content"], "结论：先写测试")

    def test_record_without_id_rejected(self):
        manager = make_memory_manager(self)
        with self.assertRaises(MemoryError) as ctx:
            manager.settle_from_work_record({}, WORKER)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_ENTRY)

    def test_channel_rejects_scope_override(self):
        # 归属字段由通道决定：kwargs 传递 scope 被视为越权，必须拒绝
        store = _persistence(self)
        record = WorkRecordLog(store, now_fn=lambda: MEMORY_CLOCK).record("tsk_1", "note")
        manager = make_memory_manager(self)
        with self.assertRaises(MemoryError) as ctx:
            manager.settle_from_work_record(
                record, WORKER, scope={"kind": "department", "id": "dept_software"}
            )
        self.assertEqual(ctx.exception.reason, REASON_INVALID_ENTRY)

    def test_channel_rejects_source_override(self):
        store = _persistence(self)
        record = WorkRecordLog(store, now_fn=lambda: MEMORY_CLOCK).record("tsk_1", "note")
        manager = make_memory_manager(self)
        with self.assertRaises(MemoryError) as ctx:
            manager.settle_from_work_record(
                record, WORKER, source={"kind": "artifact", "ref": "art_1"}
            )
        self.assertEqual(ctx.exception.reason, REASON_INVALID_ENTRY)

    def test_channel_accepts_neutral_optional_fields(self):
        # 非归属字段仍可经参数补充（不因收紧覆盖而断掉扩展点）
        store = _persistence(self)
        record = WorkRecordLog(store, now_fn=lambda: MEMORY_CLOCK).record("tsk_1", "note")
        manager = make_memory_manager(self)
        entry = manager.settle_from_work_record(record, WORKER, topics=["检查点"], verified=True)
        self.assertEqual(entry["topics"], ["检查点"])
        self.assertTrue(entry["verified"])


class BlackboardChannelTest(unittest.TestCase):
    def setUp(self):
        root = make_temp_dir(self)
        self.blackboard = BlackboardManager(
            BlackboardStore(root), BlackboardCatalog.load(), clock=lambda: MEMORY_CLOCK
        )
        self.blackboard.create_department_space(
            "dept_software", "软件开发部门", members=[WORKER]
        )
        self.blackboard.create_department_space(
            "grp_platform", "平台组", members=[WORKER], space_kind="group"
        )
        self.manager = make_memory_manager(self)

    def _space(self, space_id):
        return self.blackboard.get_space(space_id)

    def test_decision_record_settles_department_memory_with_binding(self):
        message = self.blackboard.record_decision(
            "space_dept_software",
            WORKER,
            "采用单库多命名空间承载五层记忆",
            doc_version="v1.3",
            git_sha="b" * 40,
        )
        entry = self.manager.settle_from_blackboard_message(
            message, self._space("space_dept_software"), topics=["记忆分层"]
        )
        self.assertEqual(entry["layer"], "department")
        self.assertEqual(entry["scope"], {"kind": "department", "id": "dept_software"})
        self.assertEqual(entry["source"]["kind"], "blackboard_decision")
        self.assertEqual(entry["source"]["ref"], message["message_id"])
        self.assertEqual(entry["binding"]["doc_version"], "v1.3")
        self.assertEqual(entry["binding"]["git_sha"], "b" * 40)
        self.assertIn("单库多命名空间", entry["content"])

    def test_knowledge_share_settles_group_memory(self):
        message = self.blackboard.share_knowledge(
            "space_grp_platform", WORKER, "原子写口径", "tmp + fsync + os.replace"
        )
        entry = self.manager.settle_from_blackboard_message(
            message, self._space("space_grp_platform"), topics=["持久化"]
        )
        self.assertEqual(entry["layer"], "group")
        self.assertEqual(entry["scope"], {"kind": "group", "id": "grp_platform"})
        self.assertEqual(entry["source"]["kind"], "blackboard_knowledge")
        self.assertIn("原子写口径", entry["content"])

    def test_result_publication_settles_group_memory(self):
        message = self.blackboard.publish_result(
            "space_grp_platform", WORKER, "tsk_1", ["art_%s" % ("a" * 32)]
        )
        entry = self.manager.settle_from_blackboard_message(
            message, self._space("space_grp_platform")
        )
        self.assertEqual(entry["layer"], "group")
        self.assertEqual(entry["source"]["kind"], "blackboard_result")

    def test_non_sediment_message_rejected(self):
        message = self.blackboard.post_discussion(
            "space_dept_software", WORKER, "临时讨论", "不沉淀为长期记忆"
        )
        with self.assertRaises(MemoryError) as ctx:
            self.manager.settle_from_blackboard_message(
                message, self._space("space_dept_software")
            )
        self.assertEqual(ctx.exception.reason, REASON_INVALID_ENTRY)

    def test_space_kind_without_scope_subject_rejected(self):
        message = self.blackboard.share_knowledge(
            "space_grp_platform", WORKER, "标题", "正文"
        )
        with self.assertRaises(MemoryError):
            self.manager.settle_from_blackboard_message(message, {"space_kind": "group"})


class ProjectAndOrganizationChannelTest(unittest.TestCase):
    def test_artifact_links_project_memory(self):
        store = _persistence(self)
        artifacts = ArtifactCatalog(store, now_fn=lambda: MEMORY_CLOCK)
        artifact = artifacts.record(
            "tsk_1", "memory-store.py", "code", git_sha="c" * 40, doc_version="v1.1"
        )
        manager = make_memory_manager(self)
        entry = manager.link_project_artifact(artifact, "proj-1", topics=["实现"])
        self.assertEqual(entry["layer"], "project")
        self.assertEqual(entry["scope"], {"kind": "project", "id": "proj-1"})
        self.assertEqual(entry["source"]["kind"], "artifact")
        self.assertEqual(entry["source"]["ref"], artifact["artifact_id"])
        self.assertEqual(entry["binding"]["doc_version"], "v1.1")
        self.assertEqual(entry["binding"]["git_sha"], "c" * 40)

    def test_organization_experience_registration(self):
        manager = make_memory_manager(self)
        entry = manager.register_organization_experience(
            "已验证实践：新增构件复用持久化原子写纪律",
            actor="dept_architecture",
            topics=["复用"],
            verified=True,
            ref="org_registration:reuse-atomic-write",
        )
        self.assertEqual(entry["layer"], "organization")
        self.assertEqual(entry["scope"]["kind"], "organization")
        self.assertEqual(entry["source"]["kind"], "organization_registration")
        self.assertIn("已验证实践", entry["content"])
        self.assertTrue(entry["verified"])

    def test_organization_experience_unverified_by_default(self):
        manager = make_memory_manager(self)
        entry = manager.register_organization_experience(
            "待验证经验：跨项目召回合并策略", actor="dept_software"
        )
        self.assertFalse(entry["verified"])
        self.assertEqual(entry["binding"]["git_sha"], MEMORY_GIT_SHA)

    def test_artifact_without_id_rejected(self):
        manager = make_memory_manager(self)
        with self.assertRaises(MemoryError) as ctx:
            manager.link_project_artifact({"name": "x"}, "proj-1")
        self.assertEqual(ctx.exception.reason, REASON_INVALID_ENTRY)


if __name__ == "__main__":
    unittest.main()