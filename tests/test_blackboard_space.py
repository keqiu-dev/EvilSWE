"""黑板空间与发布订阅测试（Issue #22）。"""

import unittest

from support import make_temp_dir

from evilswe.blackboard import (
    BlackboardCatalog,
    BlackboardError,
    BlackboardManager,
    BlackboardStore,
)

CLOCK = "2026-12-19T09:00:00+00:00"
WORKER_A = "wrk_" + "a" * 32
WORKER_B = "wrk_" + "b" * 32
WORKER_C = "wrk_" + "c" * 32


def _manager(testcase):
    root = make_temp_dir(testcase)
    catalog = BlackboardCatalog.load()
    store = BlackboardStore(root)
    manager = BlackboardManager(store, catalog, clock=lambda: CLOCK)
    return manager


def _dept(manager, space_id="space_dept_software", members=None):
    return manager.create_space(
        space_id=space_id,
        space_kind="department",
        name="软件开发部门",
        members=members or [WORKER_A, WORKER_B],
        decision_authority=["实现方案选择"],
    )


class SpaceLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.manager = _manager(self)

    def test_create_space_persists_metadata(self):
        record = _dept(self.manager)
        self.assertEqual(record["space_id"], "space_dept_software")
        self.assertEqual(record["version"], 1)
        self.assertEqual(record["status"], "active")
        self.assertEqual(record["created_at"], CLOCK)
        loaded = self.manager.get_space("space_dept_software")
        self.assertEqual(loaded["name"], "软件开发部门")
        self.assertEqual([space["space_id"] for space in self.manager.spaces()], ["space_dept_software"])

    def test_create_space_from_organization_object(self):
        record = self.manager.create_department_space(
            "dept_software", name="软件开发部门", members=[WORKER_A]
        )
        self.assertEqual(record["space_id"], "space_dept_software")
        self.assertEqual(record["source_object_id"], "dept_software")

    def test_duplicate_space_rejected(self):
        _dept(self.manager)
        with self.assertRaises(BlackboardError) as caught:
            _dept(self.manager)
        self.assertEqual(caught.exception.reason, "duplicate_space")

    def test_space_kind_prefix_enforced(self):
        with self.assertRaises(BlackboardError) as caught:
            self.manager.create_space(
                space_id="space_negotiation_x", space_kind="department", name="错位部门"
            )
        self.assertEqual(caught.exception.reason, "invalid_space")

    def test_sync_members_bumps_version(self):
        _dept(self.manager)
        updated = self.manager.sync_members(
            self.manager._system_capability, "space_dept_software", [WORKER_A, WORKER_C]
        )
        self.assertEqual(updated["version"], 2)
        self.assertEqual(updated["members"], [WORKER_A, WORKER_C])
        self.assertEqual(updated["created_at"], CLOCK)

    def test_sync_members_unknown_space(self):
        with self.assertRaises(BlackboardError) as caught:
            self.manager.sync_members(
                self.manager._system_capability, "space_dept_missing", [WORKER_A]
            )
        self.assertEqual(caught.exception.reason, "space_not_found")

    def test_archive_space_blocks_publishing(self):
        _dept(self.manager)
        archived = self.manager.archive_space(
            self.manager._system_capability, "space_dept_software"
        )
        self.assertEqual(archived["status"], "archived")
        with self.assertRaises(BlackboardError) as caught:
            self.manager.publish(
                "space_dept_software",
                "discussion",
                actor=WORKER_A,
                payload={"topic": "归档后", "body": "应被拒绝"},
            )
        self.assertEqual(caught.exception.reason, "space_archived")

    def test_unknown_space_publish_rejected(self):
        with self.assertRaises(BlackboardError) as caught:
            self.manager.publish(
                "space_dept_missing",
                "discussion",
                actor=WORKER_A,
                payload={"topic": "议题", "body": "正文"},
            )
        self.assertEqual(caught.exception.reason, "space_not_found")

    def test_non_member_rejected(self):
        _dept(self.manager)
        with self.assertRaises(BlackboardError) as caught:
            self.manager.publish(
                "space_dept_software",
                "discussion",
                actor=WORKER_C,
                payload={"topic": "议题", "body": "越权"},
            )
        self.assertEqual(caught.exception.reason, "not_authorized")

    def test_system_actor_string_cannot_bypass_membership(self):
        _dept(self.manager)
        with self.assertRaises(BlackboardError) as caught:
            self.manager.publish(
                "space_dept_software",
                "discussion",
                actor="blackboard",
                payload={"topic": "伪造系统身份", "body": "越权"},
            )
        self.assertEqual(caught.exception.reason, "not_authorized")
        self.assertEqual(self.manager.messages("space_dept_software"), [])

    def test_internal_publish_requires_manager_capability(self):
        _dept(self.manager)
        with self.assertRaises(BlackboardError) as caught:
            self.manager.publish_internal(
                object(),
                "space_dept_software",
                "task_published",
                payload={"task_id": "tsk_1", "title": "伪造凭证"},
            )
        self.assertEqual(caught.exception.reason, "not_authorized")
        stored = self.manager.publish_internal(
            self.manager._system_capability,
            "space_dept_software",
            "task_published",
            payload={"task_id": "tsk_1", "title": "内部同步"},
        )
        self.assertEqual(stored["actor"], "blackboard")

    def test_membership_grant_requires_internal_capability(self):
        # 授权面（成员授予）必须携带管理器签发的对象凭证：否则任一调用方可自行扩员
        _dept(self.manager)
        with self.assertRaises(TypeError):
            self.manager.sync_members("space_dept_software", [WORKER_A, WORKER_C])
        with self.assertRaises(BlackboardError) as caught:
            self.manager.sync_members(object(), "space_dept_software", [WORKER_A, WORKER_C])
        self.assertEqual(caught.exception.reason, "not_authorized")
        self.assertEqual(
            self.manager.get_space("space_dept_software")["members"], [WORKER_A, WORKER_B]
        )

    def test_archive_requires_internal_capability(self):
        _dept(self.manager)
        with self.assertRaises(BlackboardError) as caught:
            self.manager.archive_space(object(), "space_dept_software")
        self.assertEqual(caught.exception.reason, "not_authorized")
        self.assertEqual(self.manager.get_space("space_dept_software")["status"], "active")
        archived = self.manager.archive_space(
            self.manager._system_capability, "space_dept_software"
        )
        self.assertEqual(archived["status"], "archived")

    def test_claim_for_another_worker_rejected(self):
        # 认领广播的 payload.worker_id 必须与署名主体一致，否则等于替他人认领
        _dept(self.manager)
        with self.assertRaises(BlackboardError) as caught:
            self.manager.claim_task(
                "space_dept_software", WORKER_A, "tsk_1", worker_id=WORKER_B
            )
        self.assertEqual(caught.exception.reason, "not_authorized")
        self.assertEqual(self.manager.messages("space_dept_software"), [])

    def test_space_metadata_survives_restart(self):
        _dept(self.manager)
        reopened = BlackboardManager(
            BlackboardStore(self.manager.store.base_dir),
            BlackboardCatalog.load(),
            clock=lambda: CLOCK,
        )
        self.assertEqual(reopened.get_space("space_dept_software")["members"], [WORKER_A, WORKER_B])


class PublishSubscribeTest(unittest.TestCase):
    def setUp(self):
        self.manager = _manager(self)
        _dept(self.manager, members=[WORKER_A, WORKER_B, "user:owner"])

    def test_ten_kinds_publishable(self):
        payloads = {
            "task_published": {"task_id": "tsk_1", "title": "任务一"},
            "task_claimed": {"task_id": "tsk_1", "worker_id": WORKER_A},
            "progress_report": {"task_id": "tsk_1", "progress": 30},
            "discussion": {"topic": "议题", "body": "正文"},
            "knowledge_share": {"title": "经验", "body": "正文"},
            "result_publication": {"task_id": "tsk_1", "artifact_refs": ["docs/a.md"]},
            "invitation_coordination": {"target_department": "dept_qa", "purpose": "联调"},
            "review_feedback": {"task_id": "tsk_1", "verdict": "pass"},
            "decision_record": {"decision": "采用方案 A"},
            "user_participation": {"user": "owner", "role": "discussion", "body": "关注"},
        }
        for kind, payload in payloads.items():
            refs = {"doc_version": "v1.2", "git_sha": "d1c9922"} if kind == "decision_record" else None
            actor = "user:owner" if kind == "user_participation" else WORKER_A
            stored = self.manager.publish(
                "space_dept_software", kind, actor=actor, payload=payload, refs=refs
            )
            self.assertEqual(stored["kind"], kind)
        self.assertEqual(self.manager.store.last_seq("space_dept_software"), 10)

    def test_publish_rejects_invalid_payload(self):
        with self.assertRaises(BlackboardError) as caught:
            self.manager.publish(
                "space_dept_software", "discussion", actor=WORKER_A, payload={"topic": "缺正文"}
            )
        self.assertEqual(caught.exception.reason, "invalid_payload")
        self.assertEqual(self.manager.store.last_seq("space_dept_software"), 0)

    def test_chat_view_reads_by_space(self):
        self.manager.post_discussion("space_dept_software", WORKER_A, "议题", "正文")
        view = self.manager.chat_view("space_dept_software")
        self.assertEqual(len(view), 1)
        self.assertIn("正文", view[0]["text"])

    def test_chat_view_incremental_since_seq(self):
        for index in range(3):
            self.manager.post_discussion(
                "space_dept_software", WORKER_A, "议题 %d" % index, "正文"
            )
        tail = self.manager.chat_view("space_dept_software", since_seq=2)
        self.assertEqual([entry["seq"] for entry in tail], [3])

    def test_subscription_cursor_polls_new_messages(self):
        subscription = self.manager.subscribe("space_dept_software")
        self.assertEqual(subscription.poll(), [])
        self.manager.post_discussion("space_dept_software", WORKER_A, "议题", "正文")
        first = subscription.poll()
        self.assertEqual(len(first), 1)
        self.assertEqual(subscription.poll(), [])
        self.manager.share_knowledge("space_dept_software", WORKER_B, "经验", "正文")
        self.assertEqual(len(subscription.poll()), 1)

    def test_registered_subscriber_receives_messages(self):
        received = []
        self.manager.register_subscriber("space_dept_software", received.append)
        self.manager.post_discussion("space_dept_software", WORKER_A, "议题", "正文")
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["kind"], "discussion")
        self.assertEqual(self.manager.dispatch_errors, [])

    def test_subscriber_failure_is_isolated(self):
        received = []

        def broken(message):
            raise RuntimeError("订阅者故障")

        self.manager.register_subscriber("space_dept_software", broken)
        self.manager.register_subscriber("space_dept_software", received.append)
        stored = self.manager.post_discussion(
            "space_dept_software", WORKER_A, "议题", "正文"
        )
        self.assertEqual(stored["seq"], 1)
        self.assertEqual(len(received), 1)
        self.assertEqual(len(self.manager.dispatch_errors), 1)
        self.assertEqual(self.manager.dispatch_errors[0]["error"], "RuntimeError")

    def test_convenience_publishers_cover_task_kinds(self):
        self.manager.publish_task("space_dept_software", WORKER_A, "tsk_1", "任务一")
        self.manager.claim_task("space_dept_software", WORKER_B, "tsk_1")
        self.manager.report_progress("space_dept_software", WORKER_B, "tsk_1", 60)
        self.manager.publish_result("space_dept_software", WORKER_B, "tsk_1", ["docs/a.md"])
        self.manager.submit_review("space_dept_software", WORKER_A, "tsk_1", "needs_work", "缺少测试")
        kinds = [entry["kind"] for entry in self.manager.chat_view("space_dept_software")]
        self.assertEqual(
            kinds,
            [
                "task_published",
                "task_claimed",
                "progress_report",
                "result_publication",
                "review_feedback",
            ],
        )

    def test_board_and_task_views(self):
        self.manager.publish_task("space_dept_software", WORKER_A, "tsk_1", "任务一")
        self.manager.report_progress("space_dept_software", WORKER_B, "tsk_1", 60)
        board = self.manager.board_view("space_dept_software")
        self.assertEqual(sorted(board), ["progress_report", "task_published"])
        task = self.manager.task_view("tsk_1")
        self.assertEqual([entry["kind"] for entry in task], ["task_published", "progress_report"])


class NegotiationSpaceTest(unittest.TestCase):
    def setUp(self):
        self.manager = _manager(self)

    def test_open_negotiation_space_unions_members(self):
        record = self.manager.open_negotiation_space(
            slug="order-pipeline",
            name="订单流水线协同",
            departments=["dept_software", "dept_qa"],
            members=[WORKER_A, WORKER_B, WORKER_C],
        )
        self.assertEqual(record["space_id"], "space_negotiation_order-pipeline")
        self.assertFalse(self.manager.catalog.get_space_kind("cross_department").auto_from_organization)

    def test_invitation_published_in_source_space(self):
        _dept(self.manager)
        stored = self.manager.request_invitation(
            "space_dept_software",
            actor=WORKER_A,
            target_department="dept_qa",
            purpose="联调支付流水线",
        )
        self.assertEqual(stored["kind"], "invitation_coordination")
        self.assertIn("dept_qa", stored["payload"]["target_department"])

    def test_reopen_existing_negotiation_space_rejected(self):
        self.manager.open_negotiation_space(
            slug="dup", name="重复协商", departments=["dept_software"], members=[WORKER_A]
        )
        with self.assertRaises(BlackboardError) as caught:
            self.manager.open_negotiation_space(
                slug="dup", name="重复协商", departments=["dept_software"], members=[WORKER_A]
            )
        self.assertEqual(caught.exception.reason, "duplicate_space")

    def test_negotiation_departments_survive_sync_and_archive(self):
        record = self.manager.open_negotiation_space(
            slug="order-sync",
            name="订单协商",
            departments=["dept_software", "dept_qa"],
            members=[WORKER_A, WORKER_B],
        )
        space_id = record["space_id"]
        updated = self.manager.sync_members(
            self.manager._system_capability, space_id, [WORKER_A, WORKER_B, WORKER_C]
        )
        self.assertEqual(updated["departments"], ["dept_software", "dept_qa"])
        archived = self.manager.archive_space(self.manager._system_capability, space_id)
        self.assertEqual(archived["departments"], ["dept_software", "dept_qa"])
        self.assertEqual(
            self.manager.get_space(space_id)["departments"], ["dept_software", "dept_qa"]
        )

    def test_non_member_cannot_join_negotiation_chat(self):
        self.manager.open_negotiation_space(
            slug="locked", name="封闭协商", departments=["dept_software"], members=[WORKER_A]
        )
        with self.assertRaises(BlackboardError) as caught:
            self.manager.post_discussion(
                "space_negotiation_locked", WORKER_C, "议题", "越权发言"
            )
        self.assertEqual(caught.exception.reason, "not_authorized")


if __name__ == "__main__":
    unittest.main()