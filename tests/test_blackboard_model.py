"""黑板模型目录与消息信封校验测试（Issue #22 / ADR-0005 方案 A）。"""

import unittest

from support import BLACKBOARD_CONFIG_PATH, load_json, make_temp_dir, write_config

from evilswe.blackboard import (
    MESSAGE_KINDS,
    SPACE_KINDS,
    BlackboardCatalog,
    BlackboardConfigError,
    BlackboardError,
)
from evilswe.blackboard.model import (
    new_message_id,
    space_id_for_object,
    validate_message,
    validate_space,
)


def _envelope(**overrides):
    payload = {
        "message_id": new_message_id(),
        "space_id": "space_dept_software",
        "seq": 1,
        "kind": "discussion",
        "actor": "wrk_" + "a" * 32,
        "at": "2026-12-19T09:00:00+00:00",
        "payload": {"topic": "接口契约", "body": "先定事件信封"},
        "refs": {},
    }
    payload.update(overrides)
    return payload


def _space(**overrides):
    record = {
        "space_id": "space_dept_software",
        "space_kind": "department",
        "source_object_id": "dept_software",
        "name": "软件开发部门",
        "members": ["wrk_" + "a" * 32],
        "decision_authority": ["实现方案选择"],
        "status": "active",
        "version": 1,
        "created_at": "2026-12-19T09:00:00+00:00",
        "updated_at": "2026-12-19T09:00:00+00:00",
    }
    record.update(overrides)
    return record


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.catalog = BlackboardCatalog.load()

    def test_declares_ten_message_kinds(self):
        self.assertEqual(len(self.catalog.message_kinds), 10)
        self.assertEqual(sorted(self.catalog.message_kinds), sorted(MESSAGE_KINDS))
        for kind, spec in self.catalog.message_kinds.items():
            self.assertTrue(spec.required_fields, kind)
            self.assertTrue(spec.description, kind)
            self.assertIsInstance(spec.chat_visible, bool)

    def test_declares_three_space_kinds(self):
        self.assertEqual(sorted(self.catalog.space_kinds), sorted(SPACE_KINDS))
        self.assertTrue(self.catalog.space_kinds["department"].auto_from_organization)
        self.assertTrue(self.catalog.space_kinds["group"].auto_from_organization)
        self.assertFalse(
            self.catalog.space_kinds["cross_department"].auto_from_organization
        )
        self.assertEqual(
            self.catalog.space_kinds["cross_department"].id_prefix,
            "space_negotiation_",
        )

    def test_performance_targets_follow_nfr_baseline(self):
        # nfr-baseline §4：黑板吞吐 ≥50 msg/s、群集呈现延迟 P95 ≤2 s
        self.assertGreaterEqual(self.catalog.throughput_target, 50)
        self.assertLessEqual(self.catalog.presentation_latency_p95_ms, 2000)
        self.assertGreater(self.catalog.latency_sample_window, 0)

    def test_decision_and_user_participation_declarations(self):
        self.assertEqual(
            self.catalog.decision_required_refs, ("doc_version", "git_sha", "at")
        )
        self.assertEqual(
            self.catalog.decision_request_fields,
            ("blocked_reason", "waiting_on", "attempted_paths"),
        )
        self.assertIn("decision_request", self.catalog.user_participation_roles)
        self.assertIn("discussion", self.catalog.user_participation_roles)

    def test_loads_custom_config_path(self):
        payload = load_json(BLACKBOARD_CONFIG_PATH)
        path = write_config(make_temp_dir(self), payload, "blackboard-model.json")
        catalog = BlackboardCatalog.load(path)
        self.assertEqual(sorted(catalog.message_kinds), sorted(MESSAGE_KINDS))

    def test_rejects_config_without_message_kinds(self):
        payload = load_json(BLACKBOARD_CONFIG_PATH)
        payload.pop("message_kinds")
        path = write_config(make_temp_dir(self), payload, "blackboard-model.json")
        with self.assertRaises(BlackboardConfigError) as caught:
            BlackboardCatalog.load(path)
        self.assertEqual(caught.exception.reason, "invalid_config")

    def test_rejects_kind_without_required_fields(self):
        payload = load_json(BLACKBOARD_CONFIG_PATH)
        payload["message_kinds"]["discussion"].pop("required_fields")
        path = write_config(make_temp_dir(self), payload, "blackboard-model.json")
        with self.assertRaises(BlackboardConfigError):
            BlackboardCatalog.load(path)

    def test_rejects_space_kind_without_prefix(self):
        payload = load_json(BLACKBOARD_CONFIG_PATH)
        payload["space_kinds"]["group"].pop("id_prefix")
        path = write_config(make_temp_dir(self), payload, "blackboard-model.json")
        with self.assertRaises(BlackboardConfigError):
            BlackboardCatalog.load(path)

    def test_rejects_unreadable_config(self):
        with self.assertRaises(BlackboardConfigError):
            BlackboardCatalog.load("/nonexistent/blackboard-model.json")


class MessageValidationTest(unittest.TestCase):
    def setUp(self):
        self.catalog = BlackboardCatalog.load()

    def test_valid_discussion_normalized(self):
        message = validate_message(_envelope(), self.catalog)
        self.assertEqual(message["kind"], "discussion")
        self.assertEqual(message["payload"]["topic"], "接口契约")
        self.assertEqual(message["refs"], {})
        self.assertRegex(message["message_id"], r"^msg_[0-9a-f]{32}$")

    def test_blank_message_id_generated(self):
        envelope = _envelope()
        envelope.pop("message_id")
        message = validate_message(envelope, self.catalog)
        self.assertRegex(message["message_id"], r"^msg_[0-9a-f]{32}$")

    def test_rejects_malformed_message_id(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_message(_envelope(message_id="msg_bad"), self.catalog)
        self.assertEqual(caught.exception.reason, "invalid_message")

    def test_rejects_unknown_kind(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_message(_envelope(kind="chit_chat"), self.catalog)
        self.assertEqual(caught.exception.reason, "unknown_kind")

    def test_rejects_missing_payload_field(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_message(
                _envelope(payload={"topic": "只有主题"}), self.catalog
            )
        self.assertEqual(caught.exception.reason, "invalid_payload")
        self.assertEqual(caught.exception.details.get("field"), "body")

    def test_rejects_blank_payload_value(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_message(
                _envelope(payload={"topic": "接口契约", "body": "   "}), self.catalog
            )
        self.assertEqual(caught.exception.reason, "invalid_payload")

    def test_rejects_empty_actor(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_message(_envelope(actor=""), self.catalog)
        self.assertEqual(caught.exception.reason, "invalid_actor")

    def test_rejects_non_object_payload(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_message(_envelope(payload=["not", "object"]), self.catalog)
        self.assertEqual(caught.exception.reason, "invalid_payload")

    def test_rejects_invalid_space_id(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_message(_envelope(space_id="dept_software"), self.catalog)
        self.assertEqual(caught.exception.reason, "invalid_space")

    def test_rejects_invalid_seq(self):
        for seq in (0, -1, "1", True):
            with self.assertRaises(BlackboardError) as caught:
                validate_message(_envelope(seq=seq), self.catalog)
            self.assertEqual(caught.exception.reason, "invalid_message")

    def test_rejects_unparsable_timestamp(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_message(_envelope(at="yesterday"), self.catalog)
        self.assertEqual(caught.exception.reason, "invalid_message")

    def test_progress_report_range_enforced(self):
        ok = validate_message(
            _envelope(
                kind="progress_report",
                payload={"task_id": "tsk_" + "0" * 32, "progress": 40},
            ),
            self.catalog,
        )
        self.assertEqual(ok["payload"]["progress"], 40)
        for bad in (-1, 101, "40"):
            with self.assertRaises(BlackboardError) as caught:
                validate_message(
                    _envelope(
                        kind="progress_report",
                        payload={"task_id": "tsk_" + "0" * 32, "progress": bad},
                    ),
                    self.catalog,
                )
            self.assertEqual(caught.exception.reason, "invalid_payload")

    def test_review_feedback_verdict_closed_set(self):
        for verdict in ("pass", "reject", "needs_work"):
            validate_message(
                _envelope(
                    kind="review_feedback",
                    payload={"task_id": "tsk_" + "0" * 32, "verdict": verdict},
                ),
                self.catalog,
            )
        with self.assertRaises(BlackboardError) as caught:
            validate_message(
                _envelope(
                    kind="review_feedback",
                    payload={"task_id": "tsk_" + "0" * 32, "verdict": "maybe"},
                ),
                self.catalog,
            )
        self.assertEqual(caught.exception.reason, "invalid_payload")

    def test_decision_record_binds_doc_version_and_git_sha(self):
        message = validate_message(
            _envelope(
                kind="decision_record",
                payload={"decision": "采用方案 A"},
                refs={
                    "doc_version": "v1.2",
                    "git_sha": "d1c9922",
                    "at": "2026-12-19T09:00:00+00:00",
                },
            ),
            self.catalog,
        )
        self.assertEqual(message["refs"]["doc_version"], "v1.2")
        for refs in (
            {"git_sha": "d1c9922"},
            {"doc_version": "v1.2"},
            {"doc_version": "", "git_sha": "d1c9922"},
        ):
            with self.assertRaises(BlackboardError) as caught:
                validate_message(
                    _envelope(
                        kind="decision_record",
                        payload={"decision": "采用方案 A"},
                        refs=refs,
                    ),
                    self.catalog,
                )
            self.assertEqual(caught.exception.reason, "invalid_payload")

    def test_user_decision_request_requires_three_elements(self):
        full = {
            "user": "owner",
            "role": "decision_request",
            "body": "是否同意跨部门协作？",
            "blocked_reason": "awaiting_owner_decision",
            "waiting_on": "dept_qa",
            "attempted_paths": ["部门内评审", "既有 ADR-0005 方案"],
        }
        message = validate_message(
            _envelope(kind="user_participation", actor="user:owner", payload=full),
            self.catalog,
        )
        self.assertEqual(message["payload"]["role"], "decision_request")
        for field in ("blocked_reason", "waiting_on", "attempted_paths"):
            payload = dict(full)
            payload.pop(field)
            with self.assertRaises(BlackboardError) as caught:
                validate_message(
                    _envelope(
                        kind="user_participation", actor="user:owner", payload=payload
                    ),
                    self.catalog,
                )
            self.assertEqual(caught.exception.reason, "invalid_payload")
            self.assertEqual(caught.exception.details.get("field"), field)

    def test_user_decision_request_rejects_empty_attempted_paths(self):
        payload = {
            "user": "owner",
            "role": "decision_request",
            "body": "是否同意？",
            "blocked_reason": "awaiting_owner_decision",
            "waiting_on": "dept_qa",
            "attempted_paths": [],
        }
        with self.assertRaises(BlackboardError) as caught:
            validate_message(
                _envelope(kind="user_participation", actor="user:owner", payload=payload),
                self.catalog,
            )
        self.assertEqual(caught.exception.reason, "invalid_payload")

    def test_user_discussion_does_not_need_three_elements(self):
        message = validate_message(
            _envelope(
                kind="user_participation",
                actor="user:owner",
                payload={"user": "owner", "role": "discussion", "body": "关注跨部门协同"},
            ),
            self.catalog,
        )
        self.assertEqual(message["payload"]["role"], "discussion")

    def test_user_participation_rejects_unknown_role(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_message(
                _envelope(
                    kind="user_participation",
                    actor="user:owner",
                    payload={"user": "owner", "role": "admin", "body": "越权"},
                ),
                self.catalog,
            )
        self.assertEqual(caught.exception.reason, "invalid_payload")


class SpaceValidationTest(unittest.TestCase):
    def setUp(self):
        self.catalog = BlackboardCatalog.load()

    def test_valid_department_space(self):
        record = validate_space(_space(), self.catalog)
        self.assertEqual(record["space_id"], "space_dept_software")
        self.assertEqual(record["members"], ["wrk_" + "a" * 32])

    def test_rejects_malformed_space_id(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_space(_space(space_id="dept_software"), self.catalog)
        self.assertEqual(caught.exception.reason, "invalid_space")

    def test_rejects_unknown_space_kind(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_space(_space(space_kind="squad"), self.catalog)
        self.assertEqual(caught.exception.reason, "invalid_space")

    def test_rejects_blank_name(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_space(_space(name="  "), self.catalog)
        self.assertEqual(caught.exception.reason, "invalid_space")

    def test_rejects_duplicate_members(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_space(
                _space(members=["wrk_" + "a" * 32, "wrk_" + "a" * 32]), self.catalog
            )
        self.assertEqual(caught.exception.reason, "invalid_space")

    def test_archived_status_allowed(self):
        record = validate_space(_space(status="archived", version=2), self.catalog)
        self.assertEqual(record["status"], "archived")

    def test_rejects_unknown_status(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_space(_space(status="deleted"), self.catalog)
        self.assertEqual(caught.exception.reason, "invalid_space")

    def test_space_id_derived_from_organization_object(self):
        self.assertEqual(space_id_for_object("dept_software"), "space_dept_software")
        self.assertEqual(space_id_for_object("grp_platform"), "space_grp_platform")
        with self.assertRaises(BlackboardError):
            space_id_for_object("Software")

    def test_rejects_bad_source_object_id(self):
        with self.assertRaises(BlackboardError) as caught:
            validate_space(_space(source_object_id="Software Dept"), self.catalog)
        self.assertEqual(caught.exception.reason, "invalid_space")


if __name__ == "__main__":
    unittest.main()