"""黑板正式决策与同步钩子测试（Issue #22 / NFR-006）。"""

import unittest

from support import make_temp_dir

from evilswe.blackboard import BlackboardCatalog, BlackboardError, BlackboardManager, BlackboardStore

CLOCK = "2026-12-19T09:00:00+00:00"
WORKER_A = "wrk_" + "a" * 32
WORKER_B = "wrk_" + "b" * 32


def _manager(testcase):
    root = make_temp_dir(testcase)
    manager = BlackboardManager(
        BlackboardStore(root), BlackboardCatalog.load(), clock=lambda: CLOCK
    )
    manager.create_space(
        space_id="space_dept_software",
        space_kind="department",
        name="软件开发部门",
        members=[WORKER_A, WORKER_B],
        decision_authority=["实现方案选择"],
    )
    return manager


class DecisionRecordTest(unittest.TestCase):
    def setUp(self):
        self.manager = _manager(self)

    def test_record_decision_binds_version_sha_and_timestamp(self):
        stored = self.manager.record_decision(
            "space_dept_software",
            actor=WORKER_A,
            decision="采用 ADR-0005 方案 A（只追加日志）",
            doc_version="docs/adr/ADR-0005@v1.1",
            git_sha="d1c9922",
        )
        self.assertEqual(stored["kind"], "decision_record")
        self.assertEqual(stored["refs"]["doc_version"], "docs/adr/ADR-0005@v1.1")
        self.assertEqual(stored["refs"]["git_sha"], "d1c9922")
        self.assertEqual(stored["refs"]["at"], CLOCK)
        self.assertEqual(stored["at"], CLOCK)

    def test_decision_requires_version_binding(self):
        with self.assertRaises(BlackboardError) as caught:
            self.manager.record_decision(
                "space_dept_software",
                actor=WORKER_A,
                decision="未绑定版本的决策",
                doc_version="",
                git_sha="d1c9922",
            )
        self.assertEqual(caught.exception.reason, "invalid_payload")
        self.assertEqual(self.manager.store.last_seq("space_dept_software"), 0)

    def test_decision_export_carries_version_binding(self):
        self.manager.record_decision(
            "space_dept_software",
            actor=WORKER_A,
            decision="采用方案 A",
            doc_version="ADR-0005@v1.1",
            git_sha="d1c9922",
        )
        export = self.manager.export_decisions()
        self.assertEqual(export["count"], 1)
        decision = export["decisions"][0]
        self.assertEqual(decision["space_id"], "space_dept_software")
        self.assertEqual(decision["doc_version"], "ADR-0005@v1.1")
        self.assertEqual(decision["git_sha"], "d1c9922")
        self.assertEqual(decision["at"], CLOCK)
        self.assertEqual(decision["seq"], 1)
        self.assertEqual(decision["actor"], WORKER_A)
        self.assertIn("方案 A", decision["decision"])

    def test_decision_export_empty(self):
        export = self.manager.export_decisions()
        self.assertEqual(export["count"], 0)
        self.assertEqual(export["decisions"], [])
        self.assertEqual(export["generated_at"], CLOCK)

    def test_decision_hook_receives_record(self):
        captured = []

        def hook(message, space):
            captured.append((message["payload"]["decision"], space["space_id"]))

        self.manager.register_decision_hook(hook)
        self.manager.record_decision(
            "space_dept_software",
            actor=WORKER_A,
            decision="同步到任务表",
            doc_version="ADR-0005@v1.1",
            git_sha="d1c9922",
        )
        self.assertEqual(captured, [("同步到任务表", "space_dept_software")])
        self.assertEqual(self.manager.decision_hook_errors, [])

    def test_decision_hook_failure_isolated(self):
        captured = []

        def broken(message, space):
            raise ValueError("同步目标不可达")

        self.manager.register_decision_hook(broken)
        self.manager.register_decision_hook(
            lambda message, space: captured.append(message["message_id"])
        )
        stored = self.manager.record_decision(
            "space_dept_software",
            actor=WORKER_A,
            decision="钩子故障不应阻断决策",
            doc_version="ADR-0005@v1.1",
            git_sha="d1c9922",
        )
        self.assertEqual(stored["seq"], 1)
        self.assertEqual(len(captured), 1)
        self.assertEqual(len(self.manager.decision_hook_errors), 1)
        self.assertEqual(self.manager.decision_hook_errors[0]["error"], "ValueError")

    def test_decision_hook_unregistered_stops_receiving(self):
        captured = []
        hook = lambda message, space: captured.append(message["message_id"])
        self.manager.register_decision_hook(hook)
        self.manager.unregister_decision_hook(hook)
        self.manager.record_decision(
            "space_dept_software",
            actor=WORKER_A,
            decision="无人接收的决策",
            doc_version="ADR-0005@v1.1",
            git_sha="d1c9922",
        )
        self.assertEqual(captured, [])

    def test_decisions_across_spaces_are_separable(self):
        self.manager.create_space(
            space_id="space_negotiation_order",
            space_kind="cross_department",
            name="订单协同",
            members=[WORKER_A, WORKER_B],
        )
        self.manager.record_decision(
            "space_dept_software",
            actor=WORKER_A,
            decision="部门内决策",
            doc_version="v1",
            git_sha="sha1",
        )
        self.manager.record_decision(
            "space_negotiation_order",
            actor=WORKER_B,
            decision="跨部门决策",
            doc_version="v2",
            git_sha="sha2",
        )
        everything = self.manager.export_decisions()
        self.assertEqual(everything["count"], 2)
        single = self.manager.export_decisions(space_ids=["space_negotiation_order"])
        self.assertEqual(single["count"], 1)
        self.assertEqual(single["decisions"][0]["decision"], "跨部门决策")

    def test_decision_chat_text_exposes_binding(self):
        self.manager.record_decision(
            "space_dept_software",
            actor=WORKER_A,
            decision="采用方案 A",
            doc_version="ADR-0005@v1.1",
            git_sha="d1c9922",
        )
        text = self.manager.chat_view("space_dept_software")[0]["text"]
        self.assertIn("ADR-0005@v1.1", text)
        self.assertIn("d1c9922", text)


if __name__ == "__main__":
    unittest.main()