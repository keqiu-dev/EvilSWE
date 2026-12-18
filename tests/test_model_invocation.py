"""模型调用链路、NFR-007 记账、目录配置与错误路径验收。"""

import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.model.catalog import ModelCatalog  # noqa: E402
from evilswe.model.constants import (  # noqa: E402
    CALL_ID_PATTERN,
    EVIDENCE_ID_PATTERN,
    NFR_007_FIELDS,
)
from evilswe.model.errors import (  # noqa: E402
    REASON_EMPTY_MODEL_LIST,
    REASON_EMPTY_PERMISSION,
    REASON_INVALID_INVOCATION,
    REASON_INVALID_PERMISSION,
    REASON_MODEL_CATALOG_INVALID,
    REASON_MODEL_NOT_FOUND,
    REASON_PROVIDER_ERROR,
    REASON_PROVIDER_TIMEOUT,
    REASON_WORKER_NOT_FOUND,
    ModelCatalogError,
    ModelError,
    ModelPermissionDenied,
)
from evilswe.model.ledger import CallLedger  # noqa: E402


class RaisingProvider:
    def __init__(self):
        self.seen_secret = None

    def invoke(self, request, credential, timeout=None):
        self.seen_secret = credential.reveal()
        raise RuntimeError("provider boom with %s" % self.seen_secret)


class TimeoutProvider:
    def __init__(self):
        self.seen_secret = None

    def invoke(self, request, credential, timeout=None):
        self.seen_secret = credential.reveal()
        raise TimeoutError("timed out using %s" % self.seen_secret)


class CustomProvider:
    def invoke(self, request, credential, timeout=None):
        return {
            "result": "custom[%s]: %s" % (request.model_id, request.prompt),
            "input_tokens": 7,
            "output_tokens": 11,
        }


class ModelInvocationTest(unittest.TestCase):
    def setUp(self):
        self.identity = support.make_registry(self)
        self.registry = support.make_model_registry(
            self, identity_registry=self.identity
        )
        self.worker_id = support.make_model_worker(self.identity)

    def test_resolve_models_uses_identity_model_attribute(self):
        worker_id = support.make_model_worker(
            self.identity,
            model=["primary-model", "fast-model", "primary-model"],
            permission=["model:invoke:*", "project:proj-1", "task:" + support.SAMPLE_TASK_ID],
        )
        specs = self.registry.resolve_models(worker_id)
        self.assertEqual([spec.model_id for spec in specs], ["primary-model", "fast-model"])
        self.assertEqual(
            self.registry.available_model_ids(worker_id),
            ["primary-model", "fast-model"],
        )
        self.assertEqual(specs[0].provider, "mock")
        self.assertGreaterEqual(specs[0].input_price, 0)

    def test_legitimate_invocation_returns_result_tokens_duration_and_attribution(self):
        result = self.registry.invoke(
            self.worker_id,
            "primary-model",
            "请总结这条需求的验收标准",
            project="proj-1",
            task_id=support.SAMPLE_TASK_ID,
        )
        self.assertIsInstance(result.result, str)
        self.assertIn("primary-model", result.result)
        self.assertGreater(result.input_tokens, 0)
        self.assertGreater(result.output_tokens, 0)
        self.assertGreaterEqual(result.duration_ms, 0)
        self.assertEqual(result.worker_id, self.worker_id)
        self.assertEqual(result.task_id, support.SAMPLE_TASK_ID)
        self.assertEqual(result.project, "proj-1")
        self.assertEqual(result.model, "primary-model")
        self.assertRegex(result.call_id, CALL_ID_PATTERN)
        self.assertRegex(result.evidence_ref, EVIDENCE_ID_PATTERN)

        records = self.registry.list_records()
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record["call_id"], result.call_id)
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["input_tokens"], result.input_tokens)
        self.assertEqual(record["output_tokens"], result.output_tokens)
        self.assertEqual(record["duration_ms"], result.duration_ms)
        self.assertEqual(record["model"], "primary-model")
        self.assertEqual(record["worker_id"], self.worker_id)
        self.assertEqual(record["task_id"], support.SAMPLE_TASK_ID)
        self.assertEqual(record["project"], "proj-1")
        self.assertRegex(record["call_id"], CALL_ID_PATTERN)
        self.assertRegex(record["evidence_ref"], EVIDENCE_ID_PATTERN)
        self.assertEqual(record["unit"], "per_1k_tokens")
        self.assertGreaterEqual(record["input_price"], 0)
        self.assertGreaterEqual(record["output_price"], 0)
        self.assertGreaterEqual(record["cost"], 0)

    def test_twenty_four_calls_have_complete_nfr007_fields_and_export_roundtrip(self):
        worker_id = support.make_model_worker(
            self.identity,
            label="批量抽样 Worker",
            model=["primary-model", "fast-model"],
            permission=["model:invoke:*", "project:proj-1", "task:" + support.SAMPLE_TASK_ID],
        )
        for index in range(24):
            model_id = "primary-model" if index % 2 == 0 else "fast-model"
            self.registry.invoke(
                worker_id,
                model_id,
                "抽样调用 %02d：模型记账字段检查" % index,
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
            )
        records = self.registry.list_records()
        self.assertGreaterEqual(len(records), 20)
        self.assertEqual(len({r["call_id"] for r in records}), len(records))
        for record in records:
            for field in NFR_007_FIELDS:
                self.assertIn(field, record)
                self.assertIsNotNone(record[field], field)
            self.assertIn(record["status"], ("completed", "failed"))
            self.assertIsInstance(record["input_tokens"], int)
            self.assertIsInstance(record["output_tokens"], int)
            self.assertGreaterEqual(record["input_tokens"], 0)
            self.assertGreaterEqual(record["output_tokens"], 0)
            self.assertGreaterEqual(record["duration_ms"], 0)
            self.assertRegex(record["call_id"], CALL_ID_PATTERN)
            self.assertRegex(record["evidence_ref"], EVIDENCE_ID_PATTERN)

        snapshot = self.registry.export()
        self.assertEqual(snapshot["schema_version"], 1)
        self.assertEqual(snapshot["count"], len(records))
        self.assertEqual(snapshot["records"], records)
        restored = CallLedger.from_export(self.registry.ledger.export())
        self.assertEqual(restored.list_records(), records)
        self.assertEqual(restored.count(), len(records))

    def test_unknown_model_rejected_without_ledger_record(self):
        with self.assertRaises(ModelError) as ctx:
            self.registry.invoke(
                self.worker_id,
                "not-in-catalog",
                "未知模型调用",
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_MODEL_NOT_FOUND)
        self.assertEqual(self.registry.list_records(), [])

    def test_unknown_worker_rejected(self):
        with self.assertRaises(ModelError) as ctx:
            self.registry.invoke(
                "wkr_" + "9" * 32,
                "primary-model",
                "未知 Worker 调用",
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_WORKER_NOT_FOUND)

    def test_empty_model_list_denied_and_recorded(self):
        worker_id = support.make_model_worker(self.identity, model=[], label="无模型 Worker")
        with self.assertRaises(ModelPermissionDenied) as ctx:
            self.registry.invoke(
                worker_id,
                "primary-model",
                "空模型列表调用",
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_EMPTY_MODEL_LIST)
        denials = self.registry.list_denials()
        self.assertEqual(len(denials), 1)
        self.assertEqual(denials[0]["reason"], REASON_EMPTY_MODEL_LIST)
        self.assertEqual(self.registry.list_records(), [])

    def test_empty_permission_denied_and_recorded(self):
        worker_id = support.make_model_worker(
            self.identity, permission=[], label="无权限 Worker"
        )
        with self.assertRaises(ModelPermissionDenied) as ctx:
            self.registry.invoke(
                worker_id,
                "primary-model",
                "空权限调用",
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_EMPTY_PERMISSION)
        denials = self.registry.list_denials()
        self.assertEqual(len(denials), 1)
        self.assertEqual(denials[0]["reason"], REASON_EMPTY_PERMISSION)

    def test_legitimate_invocation_ignores_unrelated_permission_namespaces(self):
        worker_id = support.make_model_worker(
            self.identity,
            permission=[
                "repo:read",
                "repo:write",
                "model:invoke:primary-model",
                "project:proj-1",
                "task:" + support.SAMPLE_TASK_ID,
            ],
            label="含通用权限 Worker",
        )
        result = self.registry.invoke(
            worker_id,
            "primary-model",
            "通用权限与模型权限共存",
            project="proj-1",
            task_id=support.SAMPLE_TASK_ID,
        )
        self.assertEqual(result.model, "primary-model")

    def test_invalid_permission_entry_rejected(self):
        worker_id = support.make_model_worker(
            self.identity,
            permission=["model:evict:primary-model"],
            label="非法权限 Worker",
        )
        with self.assertRaises(ModelError) as ctx:
            self.registry.invoke(
                worker_id,
                "primary-model",
                "非法权限条目调用",
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_INVALID_PERMISSION)
        self.assertEqual(self.registry.list_records(), [])

    def test_invalid_invocation_arguments_rejected(self):
        for kwargs in (
            {"prompt": ""},
            {"prompt": "ok", "timeout": 0},
            {"prompt": "ok", "timeout": -1},
        ):
            with self.subTest(kwargs=kwargs):
                prompt = kwargs.pop("prompt")
                with self.assertRaises(ModelError) as ctx:
                    self.registry.invoke(
                        self.worker_id,
                        "primary-model",
                        prompt,
                        project="proj-1",
                        task_id=support.SAMPLE_TASK_ID,
                        **kwargs
                    )
                self.assertEqual(ctx.exception.reason, REASON_INVALID_INVOCATION)

    def test_default_scope_invocation_without_project_or_task_records_null_attribution(self):
        """FR-3.3/FR-5.5：身份无 project:/task: 授权时请求可缺省范围，记账字段恒存在、值为 None。"""
        worker_id = support.make_model_worker(
            self.identity,
            permission=["model:invoke:primary-model"],
            label="无范围授权 Worker",
        )
        result = self.registry.invoke(worker_id, "primary-model", "缺省 project/task 范围的调用")
        self.assertIsNone(result.project)
        self.assertIsNone(result.task_id)
        self.assertIn("primary-model", result.result)

        records = self.registry.list_records()
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["call_id"], result.call_id)
        self.assertEqual(record["input_tokens"], result.input_tokens)
        self.assertEqual(record["output_tokens"], result.output_tokens)
        self.assertIsNone(record["project"])
        self.assertIsNone(record["task_id"])
        for field in NFR_007_FIELDS:
            self.assertIn(field, record)
        self.assertEqual(record["worker_id"], worker_id)

    def test_default_scope_provider_failure_keeps_reason_and_records_failed_call(self):
        """缺省范围 + provider 异常：原因码不被记账校验掩盖，且失败记账仍落账。"""
        worker_id = support.make_model_worker(
            self.identity,
            permission=["model:invoke:primary-model"],
            label="无范围失败 Worker",
        )
        provider = RaisingProvider()
        registry = support.make_model_registry(
            self,
            identity_registry=self.identity,
            providers={"mock": provider},
        )
        with self.assertRaises(ModelError) as ctx:
            registry.invoke(worker_id, "primary-model", "缺省范围触发 provider 异常")
        self.assertEqual(ctx.exception.reason, REASON_PROVIDER_ERROR)
        self.assertNotIn(provider.seen_secret, str(ctx.exception))
        records = registry.list_records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["status"], "failed")
        self.assertIsNone(records[0]["project"])
        self.assertIsNone(records[0]["task_id"])
        self.assertEqual(records[0]["input_tokens"], 0)
        self.assertEqual(records[0]["output_tokens"], 0)

    def test_provider_exception_is_redacted_and_records_failed_call(self):
        provider = RaisingProvider()
        registry = support.make_model_registry(
            self,
            identity_registry=self.identity,
            providers={"mock": provider},
        )
        with self.assertRaises(ModelError) as ctx:
            registry.invoke(
                self.worker_id,
                "primary-model",
                "触发 provider 异常",
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_PROVIDER_ERROR)
        self.assertNotIn(provider.seen_secret, str(ctx.exception))
        self.assertNotIn(provider.seen_secret, repr(ctx.exception))
        records = registry.list_records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["status"], "failed")
        self.assertEqual(records[0]["input_tokens"], 0)
        self.assertEqual(records[0]["output_tokens"], 0)
        self.assertEqual(records[0]["task_id"], support.SAMPLE_TASK_ID)
        self.assertEqual(records[0]["worker_id"], self.worker_id)
        self.assertEqual(records[0]["project"], "proj-1")
        self.assertEqual(registry.list_denials(), [])

    def test_provider_timeout_is_redacted_and_records_failed_call(self):
        provider = TimeoutProvider()
        registry = support.make_model_registry(
            self,
            identity_registry=self.identity,
            providers={"mock": provider},
        )
        with self.assertRaises(ModelError) as ctx:
            registry.invoke(
                self.worker_id,
                "primary-model",
                "触发 provider 超时",
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
                timeout=5.0,
            )
        self.assertEqual(ctx.exception.reason, REASON_PROVIDER_TIMEOUT)
        self.assertNotIn(provider.seen_secret, str(ctx.exception))
        records = registry.list_records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["status"], "failed")
        self.assertEqual(records[0]["evidence_ref"][:4], "evd_")

    def test_custom_provider_seam_overrides_mock_result(self):
        registry = support.make_model_registry(
            self,
            identity_registry=self.identity,
            providers={"mock": CustomProvider()},
        )
        result = registry.invoke(
            self.worker_id,
            "primary-model",
            "自定义 provider",
            project="proj-1",
            task_id=support.SAMPLE_TASK_ID,
        )
        self.assertEqual(result.result, "custom[primary-model]: 自定义 provider")
        self.assertEqual(result.input_tokens, 7)
        self.assertEqual(result.output_tokens, 11)

    def test_catalog_extension_adds_model_without_code_change(self):
        tmpdir = support.make_temp_dir(self)
        config = support.load_json(support.MODEL_CATALOG_PATH)
        config["models"].append(
            {
                "id": "special-model",
                "provider": "mock",
                "input_price": 0.01,
                "output_price": 0.02,
                "description": "配置化新增模型（NFR-004 扩展点）",
            }
        )
        config_path = support.write_config(tmpdir, config, name="model-catalog.json")
        worker_id = support.make_model_worker(
            self.identity,
            model=["special-model"],
            permission=[
                "model:invoke:special-model",
                "project:proj-1",
                "task:" + support.SAMPLE_TASK_ID,
            ],
        )
        registry = support.make_model_registry(
            self, identity_registry=self.identity, config_path=config_path
        )
        self.assertEqual(
            registry.available_model_ids(worker_id), ["special-model"]
        )
        result = registry.invoke(
            worker_id,
            "special-model",
            "目录扩展模型调用",
            project="proj-1",
            task_id=support.SAMPLE_TASK_ID,
        )
        self.assertEqual(result.model, "special-model")
        self.assertEqual(registry.list_records()[0]["input_price"], 0.01)

    def test_corrupt_catalog_rejected_with_stable_reason(self):
        tmpdir = support.make_temp_dir(self)
        bad_json = os.path.join(tmpdir, "bad.json")
        with open(bad_json, "w", encoding="utf-8") as fh:
            fh.write("{not-json")
        with self.assertRaises(ModelCatalogError) as ctx:
            ModelCatalog.load(bad_json)
        self.assertEqual(ctx.exception.reason, REASON_MODEL_CATALOG_INVALID)

        baseline = support.load_json(support.MODEL_CATALOG_PATH)
        cases = []
        cases.append(("top-not-object", []))
        cases.append(("missing-models", {"schema_version": 1, "version": "v1"}))
        dup = json.loads(json.dumps(baseline))
        dup["models"].append(dict(dup["models"][0]))
        cases.append(("duplicate-id", dup))
        bad_price = json.loads(json.dumps(baseline))
        bad_price["models"][0]["input_price"] = -1
        cases.append(("negative-price", bad_price))
        bool_price = json.loads(json.dumps(baseline))
        bool_price["models"][0]["output_price"] = True
        cases.append(("bool-price", bool_price))
        bad_id = json.loads(json.dumps(baseline))
        bad_id["models"][0]["id"] = "Bad Model!"
        cases.append(("bad-id", bad_id))
        bad_version = json.loads(json.dumps(baseline))
        bad_version["version"] = ""
        cases.append(("empty-version", bad_version))

        for name, payload in cases:
            with self.subTest(case=name):
                path = support.write_config(
                    tmpdir, payload, name="case-%s.json" % name
                )
                with self.assertRaises(ModelCatalogError) as ctx:
                    ModelCatalog.load(path)
                self.assertEqual(ctx.exception.reason, REASON_MODEL_CATALOG_INVALID)

    def test_ledger_from_export_rejects_corrupt_snapshot(self):
        with self.assertRaises(Exception) as ctx:
            CallLedger.from_export({"schema_version": 1, "records": [{"bad": 1}]})
        self.assertEqual(ctx.exception.reason, "model_ledger_error")
        with self.assertRaises(Exception) as ctx:
            CallLedger.from_export("not-a-dict")
        self.assertEqual(ctx.exception.reason, "model_ledger_error")


if __name__ == "__main__":
    unittest.main()