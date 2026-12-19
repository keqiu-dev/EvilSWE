"""用户参与与决策请求测试（Issue #22 / NFR-009）。"""

import unittest

from support import make_temp_dir

from evilswe.blackboard import BlackboardCatalog, BlackboardError, BlackboardManager, BlackboardStore

CLOCK = "2026-12-19T09:00:00+00:00"
WORKER_A = "wrk_" + "a" * 32


def _manager(testcase, members=None):
    root = make_temp_dir(testcase)
    manager = BlackboardManager(
        BlackboardStore(root), BlackboardCatalog.load(), clock=lambda: CLOCK
    )
    manager.create_space(
        space_id="space_dept_software",
        space_kind="department",
        name="软件开发部门",
        members=members or [WORKER_A],
        decision_authority=["实现方案选择"],
    )
    return manager


class UserParticipationTest(unittest.TestCase):
    def setUp(self):
        self.manager = _manager(self, members=[WORKER_A, "user:owner"])

    def test_user_discussion_roundtrip(self):
        stored = self.manager.add_user_discussion(
            "space_dept_software", user="owner", body="关注跨部门协同"
        )
        self.assertEqual(stored["kind"], "user_participation")
        self.assertEqual(stored["actor"], "user:owner")
        view = self.manager.chat_view("space_dept_software")
        self.assertIn("用户讨论", view[0]["text"])
        self.assertIn("关注跨部门协同", view[0]["text"])

    def test_user_decision_request_keeps_three_elements(self):
        stored = self.manager.request_user_decision(
            "space_dept_software",
            user="owner",
            body="是否同意跨部门联调？",
            blocked_reason="awaiting_owner_decision",
            waiting_on="dept_qa",
            attempted_paths=["部门内评审", "ADR-0005 方案"],
        )
        payload = stored["payload"]
        self.assertEqual(payload["role"], "decision_request")
        self.assertEqual(payload["blocked_reason"], "awaiting_owner_decision")
        self.assertEqual(payload["waiting_on"], "dept_qa")
        self.assertEqual(payload["attempted_paths"], ["部门内评审", "ADR-0005 方案"])
        text = self.manager.chat_view("space_dept_software")[0]["text"]
        self.assertIn("awaiting_owner_decision", text)
        self.assertIn("dept_qa", text)
        self.assertIn("ADR-0005 方案", text)

    def test_decision_request_requires_blocked_reason(self):
        with self.assertRaises(BlackboardError) as caught:
            self.manager.request_user_decision(
                "space_dept_software",
                user="owner",
                body="是否同意？",
                blocked_reason="",
                waiting_on="dept_qa",
                attempted_paths=["部门内评审"],
            )
        self.assertEqual(caught.exception.reason, "invalid_payload")
        self.assertEqual(caught.exception.details.get("field"), "blocked_reason")
        self.assertEqual(self.manager.store.last_seq("space_dept_software"), 0)

    def test_decision_request_requires_waiting_on(self):
        with self.assertRaises(BlackboardError) as caught:
            self.manager.request_user_decision(
                "space_dept_software",
                user="owner",
                body="是否同意？",
                blocked_reason="awaiting_owner_decision",
                waiting_on="",
                attempted_paths=["部门内评审"],
            )
        self.assertEqual(caught.exception.details.get("field"), "waiting_on")

    def test_decision_request_requires_attempted_paths(self):
        with self.assertRaises(BlackboardError) as caught:
            self.manager.request_user_decision(
                "space_dept_software",
                user="owner",
                body="是否同意？",
                blocked_reason="awaiting_owner_decision",
                waiting_on="dept_qa",
                attempted_paths=[],
            )
        self.assertEqual(caught.exception.details.get("field"), "attempted_paths")

    def test_user_outside_space_rejected(self):
        with self.assertRaises(BlackboardError) as caught:
            self.manager.add_user_discussion(
                "space_dept_software", user="stranger", body="越权发言"
            )
        self.assertEqual(caught.exception.reason, "not_authorized")

    def test_user_participation_actor_must_match_subject(self):
        # 署名主体必须与 payload.user 一致：任一成员不得以他人名义发布用户消息
        with self.assertRaises(BlackboardError) as caught:
            self.manager.add_user_discussion(
                "space_dept_software", user="owner", body="署名他人", actor=WORKER_A
            )
        self.assertEqual(caught.exception.reason, "not_authorized")
        with self.assertRaises(BlackboardError) as caught:
            self.manager.request_user_decision(
                "space_dept_software",
                user="owner",
                body="署名他人的决策请求",
                blocked_reason="awaiting_owner_decision",
                waiting_on="dept_qa",
                attempted_paths=["部门内评审"],
                actor=WORKER_A,
            )
        self.assertEqual(caught.exception.reason, "not_authorized")
        self.assertEqual(self.manager.messages("space_dept_software"), [])
        stored = self.manager.add_user_discussion(
            "space_dept_software", user="owner", body="本人署名", actor="user:owner"
        )
        self.assertEqual(stored["actor"], "user:owner")

    def test_user_participation_requires_user_subject(self):
        with self.assertRaises(BlackboardError) as caught:
            self.manager.add_user_discussion("space_dept_software", user="  ", body="空主体")
        self.assertEqual(caught.exception.reason, "invalid_actor")

    def test_user_messages_are_distinguishable_in_board(self):
        self.manager.add_user_discussion("space_dept_software", user="owner", body="讨论")
        self.manager.request_user_decision(
            "space_dept_software",
            user="owner",
            body="请决策",
            blocked_reason="awaiting_owner_decision",
            waiting_on="dept_qa",
            attempted_paths=["部门内评审"],
        )
        board = self.manager.board_view("space_dept_software")
        roles = [entry["payload"]["role"] for entry in board["user_participation"]]
        self.assertEqual(roles, ["discussion", "decision_request"])
        summary = self.manager.user_participation_summary("space_dept_software")
        self.assertEqual(summary["discussion"], 1)
        self.assertEqual(summary["decision_request"], 1)
        self.assertEqual(summary["pending_decision_requests"][0]["waiting_on"], "dept_qa")


if __name__ == "__main__":
    unittest.main()