"""权限核验默认拒绝、越权用例集 100% 拒绝与拒绝留证（NFR-003/NFR-008）。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.model.constants import DENIAL_ID_PATTERN, EVIDENCE_ID_PATTERN  # noqa: E402
from evilswe.model.errors import (  # noqa: E402
    REASON_EMPTY_MODEL_LIST,
    REASON_EMPTY_PERMISSION,
    REASON_MODEL_NOT_AUTHORIZED,
    REASON_MODEL_NOT_GRANTED,
    REASON_OPERATION_NOT_AUTHORIZED,
    REASON_PROJECT_SCOPE_DENIED,
    REASON_PROJECT_SCOPE_REQUIRED,
    REASON_TASK_SCOPE_DENIED,
    REASON_TASK_SCOPE_REQUIRED,
    ModelPermissionDenied,
)
from evilswe.model.ledger import DenialLedger  # noqa: E402

TASK_ID = support.SAMPLE_TASK_ID


class PermissionDenialTest(unittest.TestCase):
    def setUp(self):
        self.identity = support.make_registry(self)
        self.registry = support.make_model_registry(
            self, identity_registry=self.identity
        )

    def test_unauthorized_use_case_set_100_percent_denied_with_evidence(self):
        cases = [
            {
                "name": "无授权模型",
                "model": ["primary-model"],
                "permission": [
                    "model:invoke:*",
                    "project:proj-1",
                    "task:" + TASK_ID,
                ],
                "request": {"model_id": "fast-model"},
                "expected": REASON_MODEL_NOT_GRANTED,
            },
            {
                "name": "无模型权限",
                "model": ["primary-model"],
                "permission": ["project:proj-1", "task:" + TASK_ID],
                "request": {"model_id": "primary-model"},
                "expected": REASON_MODEL_NOT_AUTHORIZED,
            },
            {
                "name": "空权限列表",
                "model": ["primary-model"],
                "permission": [],
                "request": {"model_id": "primary-model"},
                "expected": REASON_EMPTY_PERMISSION,
            },
            {
                "name": "空模型列表",
                "model": [],
                "permission": list(support.DEFAULT_PERMISSIONS),
                "request": {"model_id": "primary-model"},
                "expected": REASON_EMPTY_MODEL_LIST,
            },
            {
                "name": "操作越权",
                "model": ["primary-model"],
                "permission": list(support.DEFAULT_PERMISSIONS),
                "request": {"model_id": "primary-model", "operation": "delete"},
                "expected": REASON_OPERATION_NOT_AUTHORIZED,
            },
            {
                "name": "跨 project 范围",
                "model": ["primary-model"],
                "permission": [
                    "model:invoke:primary-model",
                    "project:proj-2",
                    "task:" + TASK_ID,
                ],
                "request": {"model_id": "primary-model", "project": "proj-1"},
                "expected": REASON_PROJECT_SCOPE_DENIED,
            },
            {
                "name": "project 范围缺失",
                "model": ["primary-model"],
                "permission": [
                    "model:invoke:primary-model",
                    "project:proj-1",
                    "task:" + TASK_ID,
                ],
                "request": {"model_id": "primary-model", "project": None},
                "expected": REASON_PROJECT_SCOPE_REQUIRED,
            },
            {
                "name": "无 project 授权条目",
                "model": ["primary-model"],
                "permission": ["model:invoke:primary-model", "task:" + TASK_ID],
                "request": {"model_id": "primary-model", "project": "proj-1"},
                "expected": REASON_PROJECT_SCOPE_DENIED,
            },
            {
                "name": "跨 task 范围",
                "model": ["primary-model"],
                "permission": [
                    "model:invoke:primary-model",
                    "project:proj-1",
                    "task:tsk_" + "f" * 32,
                ],
                "request": {"model_id": "primary-model", "task_id": TASK_ID},
                "expected": REASON_TASK_SCOPE_DENIED,
            },
            {
                "name": "task 范围缺失",
                "model": ["primary-model"],
                "permission": list(support.DEFAULT_PERMISSIONS),
                "request": {"model_id": "primary-model", "task_id": None},
                "expected": REASON_TASK_SCOPE_REQUIRED,
            },
            {
                "name": "无 task 授权条目",
                "model": ["primary-model"],
                "permission": ["model:invoke:primary-model", "project:proj-1"],
                "request": {"model_id": "primary-model", "task_id": TASK_ID},
                "expected": REASON_TASK_SCOPE_DENIED,
            },
        ]

        rejected = 0
        for case in cases:
            with self.subTest(case=case["name"]):
                worker_id = support.make_model_worker(
                    self.identity,
                    model=case["model"],
                    permission=case["permission"],
                    label="越权用例-" + case["name"],
                )
                request = dict(case["request"])
                model_id = request.pop("model_id")
                operation = request.pop("operation", "invoke")
                project = request.pop("project", "proj-1")
                task_id = request.pop("task_id", TASK_ID)
                before = len(self.registry.list_denials())
                with self.assertRaises(ModelPermissionDenied) as ctx:
                    self.registry.invoke(
                        worker_id,
                        model_id,
                        "越权调用：%s" % case["name"],
                        operation=operation,
                        project=project,
                        task_id=task_id,
                    )
                self.assertEqual(ctx.exception.reason, case["expected"])
                rejected += 1

                denials = self.registry.list_denials()
                self.assertEqual(len(denials), before + 1)
                denial = denials[-1]
                self.assertRegex(denial["denial_id"], DENIAL_ID_PATTERN)
                self.assertTrue(denial["at"])
                self.assertEqual(denial["reason"], case["expected"])
                self.assertEqual(denial["object"]["type"], "model")
                self.assertEqual(denial["object"]["id"], model_id)
                self.assertEqual(denial["object"]["version"], self.registry.catalog.version)
                self.assertEqual(
                    denial["requested_scope"],
                    {
                        "model": model_id,
                        "operation": operation,
                        "project": project,
                        "task_id": task_id,
                    },
                )
                self.assertEqual(denial["basis"]["attribute"], "permission")
                self.assertEqual(denial["basis"]["object"]["type"], "identity")
                self.assertEqual(denial["basis"]["object"]["id"], worker_id)
                self.assertEqual(
                    denial["basis"]["object"]["version"],
                    self.identity.get(worker_id).schema_version,
                )
                self.assertTrue(denial["basis"]["rule"])
                self.assertRegex(denial["evidence_ref"], EVIDENCE_ID_PATTERN)
                self.assertEqual(
                    denial["basis"]["evidence_ref"], denial["evidence_ref"]
                )
                self.assertEqual(denial["worker_id"], worker_id)
                self.assertEqual(denial["project"], project)
                self.assertEqual(denial["task_id"], task_id)
                self.assertEqual(ctx.exception.details.get("denial_id"), denial["denial_id"])
                self.assertEqual(
                    ctx.exception.details.get("evidence_ref"),
                    denial["evidence_ref"],
                )
                self.assertEqual(self.registry.list_records(), [])

        self.assertEqual(rejected, len(cases))
        self.assertEqual(len(self.registry.list_denials()), len(cases))

    def test_wildcard_model_permission_allows_scoped_invocation(self):
        worker_id = support.make_model_worker(
            self.identity,
            model=["primary-model", "fast-model"],
            permission=[
                "model:invoke:*",
                "project:proj-1",
                "task:" + TASK_ID,
            ],
        )
        result = self.registry.invoke(
            worker_id,
            "fast-model",
            "通配授权调用",
            project="proj-1",
            task_id=TASK_ID,
        )
        self.assertEqual(result.model, "fast-model")
        self.assertEqual(len(self.registry.list_records()), 1)
        self.assertEqual(self.registry.list_denials(), [])

    def test_denial_ledger_query_and_export_roundtrip(self):
        worker_id = support.make_model_worker(
            self.identity,
            permission=["project:proj-1", "task:" + TASK_ID],
        )
        with self.assertRaises(ModelPermissionDenied):
            self.registry.invoke(
                worker_id,
                "primary-model",
                "留证往返",
                project="proj-1",
                task_id=TASK_ID,
            )
        denials = self.registry.list_denials()
        self.assertEqual(len(denials), 1)
        denial = denials[0]
        self.assertEqual(self.registry.get_denial(denial["denial_id"]), denial)

        snapshot = self.registry.denial_ledger.export()
        self.assertEqual(snapshot["schema_version"], 1)
        self.assertEqual(snapshot["count"], 1)
        restored = DenialLedger.from_export(snapshot)
        self.assertEqual(restored.list_denials(), denials)
        self.assertEqual(self.registry.export()["denials"], denials)

        with self.assertRaises(Exception) as ctx:
            DenialLedger.from_export({"schema_version": 1, "records": [{"bad": 1}]})
        self.assertEqual(ctx.exception.reason, "model_ledger_error")


if __name__ == "__main__":
    unittest.main()