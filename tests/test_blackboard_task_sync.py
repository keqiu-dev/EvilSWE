"""组织/任务/决策桥接测试（Issue #22 切片4）。"""

import unittest

from support import (
    make_organization_manager,
    make_started_worker,
    make_task_registry,
    make_temp_dir,
)

from evilswe.blackboard import (
    BlackboardCatalog,
    BlackboardError,
    BlackboardManager,
    BlackboardStore,
)
from evilswe.blackboard.integration import (
    DecisionSyncHook,
    OrganizationSpaceSync,
    TaskBoardSync,
)

CLOCK = "2026-12-19T09:00:00+00:00"
TASK_ID = "tsk_" + "1" * 32
WORKER_A = "wrk_" + "a" * 32
WORKER_B = "wrk_" + "b" * 32
WORKER_C = "wrk_" + "c" * 32


def _manager(testcase):
    root = make_temp_dir(testcase)
    catalog = BlackboardCatalog.load()
    store = BlackboardStore(root)
    return BlackboardManager(store, catalog, clock=lambda: CLOCK)


def _registry(testcase):
    registry = make_task_registry(testcase)
    worker_a = make_started_worker(registry.identity_registry, label="Worker A")
    worker_b = make_started_worker(registry.identity_registry, label="Worker B")
    return registry, worker_a, worker_b


class _StubOrganization:
    """只暴露 `snapshot()` 的组织替身：用于构造真实管理器拒绝的组织快照。"""

    def __init__(self, records):
        self.records = records

    def snapshot(self):
        return [dict(record) for record in self.records]


def _org_record(object_id, kind="department", members=None, name=None, lead=None):
    return {
        "object_id": object_id,
        "kind": kind,
        "name": name or object_id,
        "members": list(members or []),
        "lead_worker_id": lead,
        "decision_authority": [],
    }


class OrganizationSpaceSyncIsolationTest(unittest.TestCase):
    """方案 §4.3-5：单个对象异常记入 sync_errors，不中断其他对象的建立/对齐。"""

    def setUp(self):
        self.manager = _manager(self)

    def test_invalid_object_does_not_block_other_objects(self):
        org = _StubOrganization(
            [
                _org_record("dept_good", members=[WORKER_A, WORKER_B]),
                # 成员 ID 重复 → create_department_space 抛 invalid_space
                _org_record("dept_bad", members=[WORKER_A, WORKER_A]),
                _org_record("grp_good", kind="group", members=[WORKER_C]),
            ]
        )
        sync = OrganizationSpaceSync(self.manager, org)
        result = sync.sync()  # 不得抛异常
        self.assertEqual(
            sorted(result["created"]), ["space_dept_good", "space_grp_good"]
        )
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(result["errors"][0]["object_id"], "dept_bad")
        self.assertEqual(result["errors"][0]["reason"], "invalid_space")
        self.assertFalse(self.manager.store.exists("space_dept_bad"))
        self.assertTrue(self.manager.get_space("space_dept_good")["members"])

    def test_member_sync_failure_is_isolated_and_keeps_space_unchanged(self):
        records = [_org_record("dept_good", members=[WORKER_A, WORKER_B])]
        org = _StubOrganization(records)
        OrganizationSpaceSync(self.manager, org).sync()
        before = self.manager.get_space("space_dept_good")
        records.append(_org_record("dept_broken", members=[WORKER_C]))
        org.records = [
            _org_record("dept_good", members=[WORKER_A, WORKER_A]),  # 对齐时非法
            _org_record("dept_broken", members=[WORKER_C]),
        ]
        result = OrganizationSpaceSync(self.manager, org).sync()
        self.assertEqual(result["created"], ["space_dept_broken"])
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(result["errors"][0]["object_id"], "dept_good")
        self.assertEqual(result["archived"], [])
        after = self.manager.get_space("space_dept_good")
        self.assertEqual(after["members"], before["members"])
        self.assertEqual(after["version"], before["version"])

    def test_include_groups_false_keeps_existing_group_spaces_active(self):
        org = _StubOrganization(
            [
                _org_record("dept_good", members=[WORKER_A]),
                _org_record("grp_release", kind="group", members=[WORKER_C]),
            ]
        )
        first = OrganizationSpaceSync(self.manager, org).sync()
        self.assertEqual(sorted(first["created"]), ["space_dept_good", "space_grp_release"])
        # 仅同步部门（include_groups=False）不得把既有小组空间当作「失去组织来源」
        department_only = OrganizationSpaceSync(self.manager, org, include_groups=False)
        result = department_only.sync()
        self.assertEqual(result["archived"], [])
        self.assertEqual(self.manager.get_space("space_grp_release")["status"], "active")
        self.assertEqual(result["created"], [])
        self.assertEqual(result["updated"], [])

    def test_real_organization_department_only_sync_keeps_group_space(self):
        org = make_organization_manager(self)
        dept = org.create_department(
            "软件开发部门",
            ["实现与验证"],
            members=[WORKER_A],
            lead_worker_id=WORKER_A,
        )
        group = org.create_group(
            "发布协同小组", ["发布验证"], members=[WORKER_C], parent_department=dept["object_id"]
        )
        OrganizationSpaceSync(self.manager, org).sync()
        result = OrganizationSpaceSync(self.manager, org, include_groups=False).sync()
        self.assertEqual(result["archived"], [])
        group_space = self.manager.get_space("space_" + group["object_id"])
        self.assertEqual(group_space["status"], "active")


class OrganizationSpaceSyncTest(unittest.TestCase):
    def setUp(self):
        self.manager = _manager(self)
        self.org = make_organization_manager(self)
        self.dept = self.org.create_department(
            "软件开发部门",
            ["实现与验证"],
            members=[WORKER_A, WORKER_B],
            lead_worker_id=WORKER_A,
            decision_authority=["实现方案选择"],
        )
        self.sync = OrganizationSpaceSync(self.manager, self.org)

    def test_space_created_with_authorized_members(self):
        result = self.sync.sync()
        space_id = "space_" + self.dept["object_id"]
        self.assertEqual(result["created"], [space_id])
        space = self.manager.get_space(space_id)
        self.assertEqual(space["space_kind"], "department")
        self.assertEqual(space["source_object_id"], self.dept["object_id"])
        self.assertEqual(space["name"], "软件开发部门")
        self.assertEqual(set(space["members"]), {WORKER_A, WORKER_B})
        self.assertEqual(space["decision_authority"], ["实现方案选择"])

    def test_group_object_gets_group_space(self):
        group = self.org.create_group(
            "发布小组", ["发布验证"], members=[WORKER_C], parent_department=self.dept["object_id"]
        )
        self.sync.sync()
        space = self.manager.get_space("space_" + group["object_id"])
        self.assertEqual(space["space_kind"], "group")
        self.assertEqual(space["members"], [WORKER_C])

    def test_resync_is_idempotent(self):
        first = self.sync.sync()
        second = self.sync.sync()
        self.assertEqual(first["created"], second["unchanged"])
        self.assertEqual(second["created"], [])
        self.assertEqual(second["updated"], [])
        self.assertEqual(
            len(self.manager.messages("space_" + self.dept["object_id"])), 0
        )

    def test_member_change_updates_members(self):
        self.sync.sync()
        self.org.adjust(
            self.dept["object_id"], {"members": [WORKER_A, WORKER_B, WORKER_C]}, reason="扩编"
        )
        result = self.sync.sync()
        space_id = "space_" + self.dept["object_id"]
        self.assertEqual(result["updated"], [space_id])
        self.assertEqual(
            set(self.manager.get_space(space_id)["members"]), {WORKER_A, WORKER_B, WORKER_C}
        )
        self.assertGreaterEqual(self.manager.get_space(space_id)["version"], 2)

    def test_revoked_department_space_archived(self):
        self.sync.sync()
        self.org.revoke(self.dept["object_id"], reason="部门撤销")
        result = self.sync.sync()
        space_id = "space_" + self.dept["object_id"]
        self.assertEqual(result["archived"], [space_id])
        self.assertEqual(self.manager.get_space(space_id)["status"], "archived")

    def test_negotiation_space_untouched_by_org_sync(self):
        negotiation = self.manager.open_negotiation_space(
            "order-2026",
            "订单跨部门协商",
            departments=["dept_a", "dept_b"],
            members=[WORKER_A, WORKER_B],
        )
        self.sync.sync()
        gated = self.manager.get_space(negotiation["space_id"])
        self.assertEqual(gated["status"], "active")
        self.assertEqual(gated["departments"], ["dept_a", "dept_b"])


class TaskToBoardTest(unittest.TestCase):
    def setUp(self):
        self.manager = _manager(self)
        self.registry, self.worker_a, self.worker_b = _registry(self)
        self.manager.create_space(
            space_id="space_dept_software",
            space_kind="department",
            name="软件开发部门",
            members=[self.worker_a, self.worker_b],
        )
        self.sync = TaskBoardSync(self.manager, space_id="space_dept_software")
        self.sync.attach(self.registry)

    def _kinds(self):
        return [item["kind"] for item in self.manager.chat_view("space_dept_software")]

    def test_task_lifecycle_mirrored_to_board(self):
        self.registry.create(project="proj-1", initiator="initiator-1", title="订单导出任务", task_id=TASK_ID, actor=self.worker_a)
        self.registry.publish(TASK_ID, actor=self.worker_a)
        self.registry.claim(TASK_ID, self.worker_a)
        self.registry.complete(
            TASK_ID, worker_id=self.worker_a, artifact_refs=["artifact://report.csv"]
        )
        kinds = self._kinds()
        self.assertEqual(kinds[0], "task_published")
        self.assertIn("task_claimed", kinds)
        self.assertEqual(kinds[-1], "result_publication")
        self.assertEqual(self.sync.stats["task_to_board"], 3)
        board = self.manager.board_view("space_dept_software")
        self.assertEqual(len(board["task_published"]), 1)
        publication = board["result_publication"][-1]
        self.assertEqual(publication["payload"]["artifact_refs"], ["artifact://report.csv"])

    def test_duplicate_event_not_republished(self):
        self.registry.create(project="proj-1", initiator="initiator-1", title="去重任务", task_id=TASK_ID, actor=self.worker_a)
        task = self.registry.get(TASK_ID).to_dict()
        before = len(self.manager.messages("space_dept_software"))
        self.sync.event_hook(
            "created", task, {"actor": self.worker_a, "reason": "created", "at": task["created_at"]}
        )
        self.assertEqual(len(self.manager.messages("space_dept_software")), before)
        self.assertEqual(self.sync.stats["duplicates"], 1)

    def test_unmapped_transition_keeps_board_quiet(self):
        # created→pending_claim（发布）不在映射表内，只留审计不广播
        self.registry.create(project="proj-1", initiator="initiator-1", title="发布任务", task_id=TASK_ID, actor=self.worker_a)
        self.registry.publish(TASK_ID, actor=self.worker_a)
        self.assertEqual(self._kinds(), ["task_published"])

    def test_chained_hook_failure_isolated(self):
        def broken_hook(event_type, task_dict, payload):
            raise RuntimeError("检查点写入失败")

        registry, worker_a, _ = _registry(self)
        sync = TaskBoardSync(self.manager, space_id="space_dept_software")
        sync.attach(registry, chain=[broken_hook])
        registry.create(project="proj-1", initiator="initiator-1", title="链上故障任务", task_id=TASK_ID, actor=worker_a)
        self.assertEqual(self._kinds(), ["task_published"])
        self.assertEqual(sync.event_errors[0]["error"], "RuntimeError")
        self.assertEqual(sync.event_errors[0]["hook"], "broken_hook")

    def test_missing_space_recorded_not_raised(self):
        self.manager.archive_space(
            self.manager._system_capability, "space_dept_software"
        )
        self.registry.create(project="proj-1", initiator="initiator-1", title="归档空间任务", task_id=TASK_ID, actor=self.worker_a)
        self.assertEqual(len(self.sync.sync_errors), 1)
        self.assertEqual(self.sync.sync_errors[0]["reason"], "space_archived")
        self.assertEqual(self.sync.stats["task_to_board"], 0)


class TaskHookHygieneTest(unittest.TestCase):
    """事件钩子的去重记账与重复挂载（复审 Info 项）。"""

    def setUp(self):
        self.manager = _manager(self)

    def test_failed_event_publish_is_not_marked_duplicate(self):
        # 发布失败（空间不存在/已归档）被隔离后不得记入 seen_events，
        # 否则同一事件重投会被判重永久丢弃
        registry, _worker_a, _worker_b = _registry(self)
        sync = TaskBoardSync(self.manager, space_id="space_dept_software", task_registry=registry)
        task = {"task_id": TASK_ID, "title": "去重记账", "updated_at": CLOCK}
        self.assertIsNone(sync.event_hook("created", task, {}))
        self.assertEqual(sync.stats["task_to_board"], 0)
        self.assertEqual(sync.sync_errors[0]["reason"], "space_not_found")
        _dept(self.manager)
        stored = sync.event_hook("created", dict(task), {})
        self.assertIsNotNone(stored)
        self.assertEqual(stored["kind"], "task_published")
        self.assertEqual(sync.stats["task_to_board"], 1)
        # 真正落盘之后同一事件重投才判重
        self.assertIsNone(sync.event_hook("created", dict(task), {}))
        self.assertEqual(sync.stats["duplicates"], 1)

    def test_attach_twice_does_not_duplicate_existing_hooks(self):
        # 重复 attach 会把既有钩子链再包一次，链上钩子被重复调用
        registry, _worker_a, _worker_b = _registry(self)
        calls = []

        def existing(event_type, task_dict, payload):
            calls.append(event_type)

        registry.event_hook = existing
        sync = TaskBoardSync(self.manager, space_id="space_dept_software", task_registry=registry)
        first = sync.attach(registry)
        second = sync.attach(registry)
        self.assertIs(first, second)
        second("created", {"task_id": TASK_ID, "title": "幂等挂载"}, {})
        self.assertEqual(calls, ["created"])


def _dept(manager, space_id="space_dept_software", members=None):
    return manager.create_space(
        space_id=space_id,
        space_kind="department",
        name="软件开发部门",
        members=members or [WORKER_A, WORKER_B],
    )


class BoardToTaskTest(unittest.TestCase):
    def setUp(self):
        self.manager = _manager(self)
        self.registry, self.worker_a, self.worker_b = _registry(self)
        self.manager.create_space(
            space_id="space_dept_software",
            space_kind="department",
            name="软件开发部门",
            members=[self.worker_a],
        )
        self.sync = TaskBoardSync(self.manager, space_id="space_dept_software")
        self.sync.attach(self.registry)
        self.sync.subscribe("space_dept_software")
        self.registry.create(project="proj-1", initiator="initiator-1", title="双向同步任务", task_id=TASK_ID, actor=self.worker_a)
        self.registry.publish(TASK_ID, actor=self.worker_a)

    def test_claim_message_drives_task_table(self):
        self.manager.claim_task("space_dept_software", self.worker_a, TASK_ID)
        task = self.registry.get(TASK_ID)
        self.assertEqual(task.status, "running")
        self.assertEqual(task.assignee, self.worker_a)
        self.assertEqual(self.sync.stats["board_to_task"], 1)

    def test_system_actor_message_not_written_back(self):
        # 任务→黑板自身发布的消息不回写任务表，避免回环
        before = len(self.registry.history(TASK_ID))
        self.manager.claim_task("space_dept_software", self.worker_a, TASK_ID)
        after = len(self.registry.history(TASK_ID))
        self.assertEqual(after, before + 1)
        self.assertEqual(self.sync.sync_errors, [])

    def test_claim_write_back_does_not_echo_duplicate_claim(self):
        before_kinds = [m["kind"] for m in self.manager.messages("space_dept_software")]
        before_task_to_board = self.sync.stats["task_to_board"]
        before_history = len(self.registry.history(TASK_ID))
        self.manager.claim_task("space_dept_software", self.worker_a, TASK_ID)
        after_kinds = [m["kind"] for m in self.manager.messages("space_dept_software")]
        self.assertEqual(after_kinds.count("task_claimed"), 1)
        self.assertEqual(len(after_kinds), len(before_kinds) + 1)
        self.assertEqual(self.sync.stats["task_to_board"], before_task_to_board)
        self.assertEqual(self.sync.stats["board_to_task"], 1)
        self.assertEqual(len(self.registry.history(TASK_ID)), before_history + 1)

    def test_claim_naming_another_worker_is_not_written_back(self):
        # 回写不得直接采信 payload.worker_id：署名成员 A 的消息不能替 B 认领
        before = self.registry.get(TASK_ID)
        self.manager.publish(
            "space_dept_software",
            "task_claimed",
            actor=self.worker_a,
            payload={"task_id": TASK_ID, "worker_id": self.worker_b},
        )
        after = self.registry.get(TASK_ID)
        self.assertEqual(after.status, before.status)
        self.assertEqual(after.assignee, before.assignee)
        self.assertEqual(self.sync.stats["board_to_task"], 0)
        self.assertTrue(self.sync.sync_errors)
        self.assertEqual(self.sync.sync_errors[0]["reason"], "not_authorized")
        self.assertEqual(
            [item["kind"] for item in self.manager.chat_view("space_dept_software")][-1],
            "task_claimed",
        )

    def test_duplicate_message_ignored(self):
        message = self.manager.claim_task("space_dept_software", self.worker_a, TASK_ID)
        count = self.sync.stats["board_to_task"]
        self.sync.on_message(message)
        self.assertEqual(self.sync.stats["board_to_task"], count)
        self.assertEqual(self.sync.stats["duplicates"], 1)

    def test_write_back_failure_isolated(self):
        # 黑板消息指向任务表中不存在的任务：写回失败被隔离，黑板事实不受影响
        missing = "tsk_" + "2" * 32
        self.manager.claim_task("space_dept_software", self.worker_a, missing)
        self.assertTrue(self.sync.sync_errors)
        self.assertEqual(self.sync.sync_errors[0]["direction"], "board_to_task")
        self.assertEqual(self.sync.sync_errors[0]["task_id"], missing)
        self.assertEqual(
            [item["kind"] for item in self.manager.chat_view("space_dept_software")][-1],
            "task_claimed",
        )


class DecisionSyncHookTest(unittest.TestCase):
    def setUp(self):
        self.manager = _manager(self)
        self.manager.create_space(
            space_id="space_dept_software",
            space_kind="department",
            name="软件开发部门",
            members=[WORKER_A],
            decision_authority=["发布窗口"],
        )

    def test_hook_receives_version_binding(self):
        hook = DecisionSyncHook()
        self.manager.register_decision_hook(hook)
        self.manager.record_decision(
            "space_dept_software",
            WORKER_A,
            decision="采用方案 A",
            doc_version="v3",
            git_sha="abc1234",
        )
        self.assertEqual(len(hook), 1)
        entry = hook.synced[0]
        self.assertEqual(entry["decision"], "采用方案 A")
        self.assertEqual(entry["doc_version"], "v3")
        self.assertEqual(entry["git_sha"], "abc1234")
        self.assertEqual(entry["at"], CLOCK)

    def test_hook_failure_recorded_and_decision_kept(self):
        def broken_target(message, space):
            raise RuntimeError("外部文档服务不可用")

        broken = DecisionSyncHook(target=broken_target)
        self.manager.register_decision_hook(broken)
        stored = self.manager.record_decision(
            "space_dept_software",
            WORKER_A,
            decision="采用方案 B",
            doc_version="v4",
            git_sha="def5678",
        )
        self.assertEqual(len(self.manager.decision_hook_errors), 1)
        self.assertEqual(self.manager.decision_hook_errors[0]["error"], "RuntimeError")
        exported = self.manager.export_decisions(["space_dept_software"])
        self.assertEqual(exported["count"], 1)
        self.assertEqual(exported["decisions"][0]["message_id"], stored["message_id"])

    def test_unregister_hook_stops_sync(self):
        hook = DecisionSyncHook()
        self.manager.register_decision_hook(hook)
        self.manager.unregister_decision_hook(hook)
        self.manager.record_decision(
            "space_dept_software",
            WORKER_A,
            decision="采用方案 C",
            doc_version="v5",
            git_sha="0123abc",
        )
        self.assertEqual(len(hook), 0)

    def test_cross_department_decision_export(self):
        negotiation = self.manager.open_negotiation_space(
            "order-2026", "订单跨部门协商", departments=["dept_a"], members=[WORKER_A]
        )
        self.manager.record_decision(
            negotiation["space_id"],
            WORKER_A,
            decision="跨部门统一排期",
            doc_version="v6",
            git_sha="fedcba9",
        )
        exported = self.manager.export_decisions()
        self.assertEqual(exported["count"], 1)
        self.assertEqual(
            exported["decisions"][0]["space_id"], negotiation["space_id"]
        )
        self.assertEqual(exported["generated_at"], CLOCK)


class BridgeErrorSurfaceTest(unittest.TestCase):
    def test_unresolvable_object_id_surfaces_reason(self):
        manager = _manager(self)
        org = make_organization_manager(self)
        sync = OrganizationSpaceSync(manager, org)
        with self.assertRaises(BlackboardError):
            sync.space_id_for({"object_id": "Bad Id"})


if __name__ == "__main__":
    unittest.main()