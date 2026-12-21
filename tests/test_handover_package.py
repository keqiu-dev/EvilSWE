"""交接包结构、版本绑定与 checksum 测试（Issue #30 / SRS HR-008 / NFR-006）。

断言口径：交接包恰含七类内容项且齐备；绑定 git_sha + doc_version；checksum 覆盖
内容与绑定；缺必需段落即标记 incomplete（不静默通过）；配置非法 fail-closed。
"""

import json
import unittest
from unittest import mock

import support
from support import (
    HANDOVER_DOC_VERSION,
    HANDOVER_GIT_SHA,
    HandoverClock,
    make_handover_env,
    seed_handover_env,
)

from evilswe.identity.errors import IdentityError, REASON_WORKER_NOT_FOUND

from evilswe.handover import (
    HandoverCatalog,
    HandoverConfigError,
    HandoverError,
    HandoverManager,
    HandoverStore,
    SECTION_NAMES,
    SECTION_CONTEXT_SUMMARY,
    SECTION_DESIGN_DECISIONS,
    SECTION_IN_PROGRESS_TASKS,
    SECTION_INTERFACE_CONTRACTS,
    SECTION_PERMISSIONS_TODO,
    SECTION_PERSONAL_MEMORY,
    SECTION_USER_FEEDBACK,
    STATUS_INCOMPLETE,
    STATUS_PACKED,
    TRIGGER_EXITED,
    package_checksum,
    validate_package,
    validate_record,
)


class HandoverPackageTest(unittest.TestCase):
    def setUp(self):
        self.env = make_handover_env(self)
        self.seed = seed_handover_env(self.env)
        self.manager = self.env["handover"]

    def _trigger(self):
        return self.manager.trigger(
            self.seed["old_worker"],
            TRIGGER_EXITED,
            actor="hr",
            reason="成员退出",
        )

    def test_package_contains_seven_sections_and_binding(self):
        record = self._trigger()
        record = self.manager.pack(record["handover_id"])
        package = record["package"]
        self.assertEqual(record["status"], STATUS_PACKED)
        self.assertTrue(package["complete"])
        self.assertEqual(sorted(package["sections"]), sorted(SECTION_NAMES))
        self.assertEqual(package["missing_sections"], [])
        self.assertEqual(
            package["binding"],
            {"git_sha": HANDOVER_GIT_SHA, "doc_version": HANDOVER_DOC_VERSION},
        )
        self.assertEqual(len(package["checksum"]), 64)
        for name in SECTION_NAMES:
            self.assertTrue(package["sections"][name], "段落为空：%s" % name)

    def test_package_sections_carry_expected_content(self):
        record = self.manager.pack(self._trigger()["handover_id"])
        sections = record["package"]["sections"]
        decision = sections[SECTION_DESIGN_DECISIONS][0]
        self.assertTrue(decision["decision"])
        self.assertTrue(decision["basis"], "设计决定缺少判断依据")
        self.assertEqual(decision["doc_version"], HANDOVER_DOC_VERSION)
        self.assertEqual(decision["git_sha"], HANDOVER_GIT_SHA)
        self.assertEqual(
            sections[SECTION_USER_FEEDBACK][0]["user"], "alice"
        )
        contract = sections[SECTION_INTERFACE_CONTRACTS][0]
        self.assertEqual(contract["kind"], "contract")
        self.assertEqual(contract["doc_version"], HANDOVER_DOC_VERSION)
        task = sections[SECTION_IN_PROGRESS_TASKS][0]
        self.assertEqual(task["task_id"], self.seed["task_id"])
        self.assertEqual(
            task["checkpoint"]["completed_steps"], ["step-1"]
        )
        memory_kinds = {item["kind"] for item in sections[SECTION_PERSONAL_MEMORY]}
        self.assertEqual(
            memory_kinds, {"personal", "organization_reference"}
        )
        self.assertTrue(sections[SECTION_CONTEXT_SUMMARY][0]["text"])
        permissions = sections[SECTION_PERMISSIONS_TODO]
        self.assertTrue(
            any(item["kind"] == "identity_permission" for item in permissions)
        )
        self.assertTrue(
            any(item["kind"] == "organization_role" for item in permissions)
        )

    def test_pack_records_zero_loss_report(self):
        record = self.manager.pack(self._trigger()["handover_id"])
        self.assertTrue(record["zero_loss"]["passed"])
        self.assertEqual(record["zero_loss"]["missing_count"], 0)

    def test_missing_required_section_marks_incomplete(self):
        store = HandoverStore(self.env["base_dir"] + "/empty-handover")
        empty_manager = HandoverManager(
            store=store,
            catalog=HandoverCatalog.load(support.HANDOVER_CONFIG_PATH),
            identity_registry=self.env["identity"],
            now_fn=HandoverClock(),
            git_sha=lambda: HANDOVER_GIT_SHA,
            default_doc_version=HANDOVER_DOC_VERSION,
        )
        record = empty_manager.trigger(
            self.seed["old_worker"], TRIGGER_EXITED, actor="hr"
        )
        record = empty_manager.pack(record["handover_id"])
        self.assertEqual(record["status"], STATUS_INCOMPLETE)
        self.assertFalse(record["package"]["complete"])
        # 离岗成员权限已声明，故 permissions_todo 有内容；其余六类无采集源即缺失
        expected_missing = sorted(set(SECTION_NAMES) - {SECTION_PERMISSIONS_TODO})
        self.assertEqual(
            sorted(record["package"]["missing_sections"]), expected_missing
        )
        self.assertTrue(record["package"]["sections"][SECTION_PERMISSIONS_TODO])
        self.assertIn("handover_incomplete_package", [a["code"] for a in record["alerts"]])

    def test_checksum_rejects_tampered_package(self):
        record = self.manager.pack(self._trigger()["handover_id"])
        store = self.manager.store
        document = store.load_document()
        package = document["handovers"][record["handover_id"]]["package"]
        package["sections"][SECTION_DESIGN_DECISIONS][0]["decision"] = "被篡改的决定"
        with open(store.state_path, "w", encoding="utf-8") as fh:
            json.dump(document, fh, ensure_ascii=False)
        with self.assertRaises(HandoverError) as ctx:
            store.load(record["handover_id"])
        self.assertEqual(ctx.exception.reason, "handover_checksum_mismatch")

    def test_package_requires_valid_version_binding(self):
        sections = {name: [] for name in SECTION_NAMES}
        binding = {"git_sha": "not-a-sha", "doc_version": HANDOVER_DOC_VERSION}
        packed_at = self.env["clock"]()
        package = {
            "packed_at": packed_at,
            "sections": sections,
            "binding": binding,
            "missing_sections": list(SECTION_NAMES),
            "complete": False,
        }
        package["checksum"] = package_checksum(
            sections, binding, list(SECTION_NAMES), packed_at
        )
        with self.assertRaises(HandoverError) as ctx:
            validate_package(package)
        self.assertEqual(ctx.exception.reason, "handover_unbound")

    def test_invalid_trigger_type_fail_closed(self):
        with self.assertRaises(HandoverError) as ctx:
            self.manager.trigger(
                self.seed["old_worker"], "resigned_by_email", actor="hr"
            )
        self.assertEqual(ctx.exception.reason, "handover_invalid_trigger")

    def test_config_missing_section_fail_closed(self):
        with open(support.HANDOVER_CONFIG_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        data["sections"] = data["sections"][:-1]
        with self.assertRaises(HandoverConfigError):
            HandoverCatalog.from_dict(data)

    def test_interface_contracts_scoped_to_in_progress_tasks(self):
        self.env["artifacts"].record(
            "task_unrelated_99",
            "docs/other-task-contract.md",
            "contract",
            HANDOVER_GIT_SHA,
            HANDOVER_DOC_VERSION,
            path="docs/other-task-contract.md",
        )
        record = self.manager.pack(self._trigger()["handover_id"])
        contracts = record["package"]["sections"][SECTION_INTERFACE_CONTRACTS]
        self.assertTrue(contracts, "进行中任务的契约不应被过滤掉")
        self.assertEqual({item["task_id"] for item in contracts}, {self.seed["task_id"]})
        self.assertEqual(record["status"], STATUS_PACKED)

    def test_no_in_progress_tasks_does_not_ingest_foreign_contracts(self):
        store = HandoverStore(self.env["base_dir"] + "/no-task-handover")
        manager = HandoverManager(
            store=store,
            catalog=HandoverCatalog.load(support.HANDOVER_CONFIG_PATH),
            identity_registry=self.env["identity"],
            artifacts=self.env["artifacts"],
            now_fn=HandoverClock(),
            git_sha=lambda: HANDOVER_GIT_SHA,
            default_doc_version=HANDOVER_DOC_VERSION,
        )
        record = manager.trigger(self.seed["old_worker"], TRIGGER_EXITED, actor="hr")
        record = manager.pack(record["handover_id"])
        # 无进行中任务时契约来源为空集：不得把任意任务的契约收进交接包
        self.assertEqual(record["package"]["sections"][SECTION_INTERFACE_CONTRACTS], [])
        self.assertIn(
            SECTION_INTERFACE_CONTRACTS, record["package"]["missing_sections"]
        )

    def test_unreadable_checkpoint_logs_warning(self):
        class BrokenCheckpoint:
            def load_latest(self, task_id):
                raise RuntimeError("checkpoint store offline")

        manager = HandoverManager(
            store=HandoverStore(self.env["base_dir"] + "/broken-checkpoint"),
            catalog=HandoverCatalog.load(support.HANDOVER_CONFIG_PATH),
            identity_registry=self.env["identity"],
            task_registry=self.env["task_registry"],
            checkpoint_manager=BrokenCheckpoint(),
            now_fn=HandoverClock(),
            git_sha=lambda: HANDOVER_GIT_SHA,
            default_doc_version=HANDOVER_DOC_VERSION,
        )
        triggered = manager.trigger(self.seed["old_worker"], TRIGGER_EXITED, actor="hr")
        with self.assertLogs("evilswe.handover", level="WARNING") as captured:
            packed = manager.pack(triggered["handover_id"])
        self.assertTrue(
            any("handover_checkpoint_unreadable" in line for line in captured.output)
        )
        tasks = packed["package"]["sections"][SECTION_IN_PROGRESS_TASKS]
        self.assertIsInstance(tasks[0]["checkpoint"], dict)
        self.assertTrue(tasks[0]["checkpoint"].get("unreadable"))
        self.assertEqual(tasks[0]["checkpoint"].get("cause"), "RuntimeError")

    def test_checksum_covers_packed_at(self):
        record = self.manager.pack(self._trigger()["handover_id"])
        store = self.manager.store
        document = store.load_document()
        package = document["handovers"][record["handover_id"]]["package"]
        # packed_at 未纳入 checksum 时，改打包时间不触发任何校验 → 半写/漂移漏检
        package["packed_at"] = "2030-01-01T00:00:00+00:00"
        with open(store.state_path, "w", encoding="utf-8") as fh:
            json.dump(document, fh, ensure_ascii=False)
        with self.assertRaises(HandoverError) as ctx:
            store.load(record["handover_id"])
        self.assertEqual(ctx.exception.reason, "handover_checksum_mismatch")

    def test_package_checksum_separates_packed_at(self):
        sections = {name: [] for name in SECTION_NAMES}
        binding = {"git_sha": HANDOVER_GIT_SHA, "doc_version": HANDOVER_DOC_VERSION}
        missing = list(SECTION_NAMES)
        first = package_checksum(
            sections, binding, missing, "2024-01-01T00:00:00+00:00"
        )
        second = package_checksum(
            sections, binding, missing, "2024-01-01T00:00:01+00:00"
        )
        self.assertNotEqual(first, second)

    def test_package_requires_valid_packed_at(self):
        sections = {name: [] for name in SECTION_NAMES}
        binding = {"git_sha": HANDOVER_GIT_SHA, "doc_version": HANDOVER_DOC_VERSION}
        missing = list(SECTION_NAMES)
        for packed_at in (None, "", "2024-01-01T00:00:00"):
            package = {
                "packed_at": packed_at,
                "sections": sections,
                "binding": binding,
                "missing_sections": missing,
                "complete": False,
                "checksum": package_checksum(sections, binding, missing, packed_at),
            }
            with self.assertRaises(HandoverError) as ctx:
                validate_package(package)
            self.assertEqual(ctx.exception.reason, "handover_invalid_package")

    def test_permissions_todo_skips_revoked_organization_roles(self):
        # 已撤销部门/小组的成员表仍在：打包若不分状态采集，会把已撤销岗位写进
        # permissions_todo，接手方按它恢复已撤销的岗位归属。
        self.env["organization"].revoke("dept_software", actor="hr", reason="部门撤销")
        record = self.manager.pack(self._trigger()["handover_id"])
        permissions = record["package"]["sections"][SECTION_PERMISSIONS_TODO]
        self.assertEqual(
            [item for item in permissions if item["kind"] == "organization_role"], []
        )
        self.assertTrue(
            any(item["kind"] == "identity_permission" for item in permissions)
        )

    def test_validate_record_rejects_status_without_evidence(self):
        record = self.manager.pack(self._trigger()["handover_id"])
        catalog = HandoverCatalog.load(support.HANDOVER_CONFIG_PATH)
        broken = dict(record, status="confirmed", transfer=None, acceptance=None)
        with self.assertRaises(HandoverError) as ctx:
            validate_record(broken, catalog)
        self.assertEqual(ctx.exception.reason, "handover_invalid_package")
        # 证据齐备的合法记录仍通过
        complete = dict(
            record,
            status="transferred",
            transfer={"at": self.env["clock"](), "actor": "hr"},
            acceptance=None,
        )
        self.assertEqual(validate_record(complete, catalog)["status"], "transferred")

    def test_validate_record_rejects_empty_evidence_objects(self):
        record = self.manager.pack(self._trigger()["handover_id"])
        catalog = HandoverCatalog.load(support.HANDOVER_CONFIG_PATH)
        cases = (
            dict(record, status="transferred", transfer={}, acceptance=None),
            dict(
                record,
                status="confirmed",
                transfer={"at": self.env["clock"](), "actor": "hr"},
                acceptance={},
            ),
        )
        for broken in cases:
            with self.assertRaises(HandoverError) as ctx:
                validate_record(broken, catalog)
            self.assertEqual(ctx.exception.reason, "handover_invalid_package")

    def test_pack_fails_closed_when_permissions_unreadable(self):
        triggered = self._trigger()
        real = self.env["identity"].get_attributes

        def fake(worker_id, names=None):
            if names == ["permission"]:
                raise IdentityError(REASON_WORKER_NOT_FOUND, "权限不可读")
            return real(worker_id, names)

        with mock.patch.object(self.env["identity"], "get_attributes", side_effect=fake):
            with self.assertRaises(HandoverError) as ctx:
                self.manager.pack(triggered["handover_id"])
        self.assertEqual(ctx.exception.reason, "handover_identity_unavailable")
        self.assertEqual(
            self.manager.get(triggered["handover_id"])["status"], "triggered"
        )


if __name__ == "__main__":
    unittest.main()