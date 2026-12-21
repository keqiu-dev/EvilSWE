"""需求模型校验负例测试（Issue #34 / 任务 13 / NFR-002、NFR-003、NFR-006）。

断言口径：`validate_document` / `validate_issue` / `validate_criterion` /
`validate_example` / `validate_assumption` 一律失败关闭并附 `requirements_invalid_record`
（假设缺依据仍为 `requirements_missing_basis`）——坏 ID、坏类别/状态、缺失必填字段、
挂靠到不存在的条目（游离条目，含假设 `requirement_ref`）、验收条件与示例不成对、
checksum 缺失都必须被拒绝，不允许静默落库。
"""

import copy
import unittest

from support import make_requirements_env

from evilswe.requirements import (
    REASON_INVALID_RECORD,
    RequirementsError,
    seal_record,
    validate_assumption,
    validate_criterion,
    validate_document,
    validate_example,
    validate_issue,
)

STATEMENT = "系统需要支持用户注册。登录响应时间不超过 2 秒。"


class ValidateDocumentNegativeTest(unittest.TestCase):
    def setUp(self):
        self.env = make_requirements_env(self)
        self.manager = self.env["manager"]
        self.document = self.manager.analyze(STATEMENT)

    def _rejects(self, mutate):
        broken = copy.deepcopy(self.document)
        mutate(broken)
        sealed = seal_record(broken)
        with self.assertRaises(RequirementsError) as ctx:
            validate_document(sealed)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_RECORD)
        return ctx.exception

    def test_valid_document_passes(self):
        sealed = seal_record(self.document)
        self.assertIs(validate_document(sealed), sealed)

    def test_missing_checksum_rejected(self):
        broken = copy.deepcopy(self.document)
        broken.pop("checksum", None)
        with self.assertRaises(RequirementsError) as ctx:
            validate_document(broken)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_RECORD)

    def test_bad_document_id_rejected(self):
        self._rejects(lambda doc: doc.__setitem__("document_id", "reqdoc_not_hex"))

    def test_bad_schema_version_rejected(self):
        self._rejects(lambda doc: doc.__setitem__("schema_version", 99))

    def test_bad_version_rejected(self):
        self._rejects(lambda doc: doc.__setitem__("version", "1.0"))

    def test_empty_version_history_rejected(self):
        self._rejects(lambda doc: doc.__setitem__("version_history", []))

    def test_wrong_nfr_policy_rejected(self):
        self._rejects(lambda doc: doc.__setitem__("nfr_policy", "evilswe_baseline"))

    def test_blank_source_rejected(self):
        self._rejects(lambda doc: doc.__setitem__("source", "   "))

    def test_empty_items_rejected(self):
        self._rejects(lambda doc: doc.__setitem__("items", []))

    def test_assumption_with_unknown_requirement_ref_rejected(self):
        self.assertTrue(self.document["assumptions"])
        exc = self._rejects(
            lambda doc: doc["assumptions"][0].__setitem__("requirement_ref", "REQ-999")
        )
        self.assertEqual(exc.details.get("requirement_ref"), "REQ-999")

    def test_assumption_without_requirement_ref_rejected(self):
        self.assertTrue(self.document["assumptions"])

        def drop_ref(doc):
            doc["assumptions"][0].pop("requirement_ref", None)

        self._rejects(drop_ref)

    def test_issue_with_unknown_requirement_ref_rejected(self):
        self.assertTrue(self.document["issues"])

        def detach(doc):
            doc["issues"][0]["requirement_ref"] = "REQ-999"

        self._rejects(detach)

    def test_criterion_with_unknown_requirement_ref_rejected(self):
        self.assertTrue(self.document["acceptance"]["criteria"])

        def detach(doc):
            doc["acceptance"]["criteria"][0]["requirement_ref"] = "REQ-999"

        self._rejects(detach)

    def test_example_with_unknown_criterion_id_rejected(self):
        self.assertTrue(self.document["acceptance"]["examples"])

        def detach(doc):
            doc["acceptance"]["examples"][0]["criterion_id"] = "AC-999"

        self._rejects(detach)

    def test_unpaired_examples_rejected(self):
        self._rejects(
            lambda doc: doc["acceptance"]["examples"].pop()
        )

    def test_pair_count_mismatch_rejected(self):
        self._rejects(
            lambda doc: doc["acceptance"].__setitem__("pair_count", 0)
        )


class ValidateIssueNegativeTest(unittest.TestCase):
    def _valid(self):
        return {
            "trace_id": "QST-001",
            "kind": "ambiguity",
            "basis": "模糊表述",
            "question": "口径是什么？",
            "requirement_ref": "REQ-001",
            "status": "pending",
        }

    def _rejects(self, mutate):
        record = self._valid()
        mutate(record)
        with self.assertRaises(RequirementsError) as ctx:
            validate_issue(record)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_RECORD)

    def test_valid_issue_passes(self):
        self.assertEqual(validate_issue(self._valid())["trace_id"], "QST-001")

    def test_bad_trace_id_rejected(self):
        self._rejects(lambda r: r.__setitem__("trace_id", "QST-1"))

    def test_bad_kind_rejected(self):
        self._rejects(lambda r: r.__setitem__("kind", "unknown"))

    def test_bad_status_rejected(self):
        self._rejects(lambda r: r.__setitem__("status", "closed"))

    def test_missing_basis_rejected(self):
        self._rejects(lambda r: r.__setitem__("basis", " "))

    def test_missing_question_rejected(self):
        self._rejects(lambda r: r.__setitem__("question", ""))

    def test_bad_requirement_ref_rejected(self):
        self._rejects(lambda r: r.__setitem__("requirement_ref", "REQ-UNKNOWN"))


class ValidateCriterionNegativeTest(unittest.TestCase):
    def _valid(self):
        return {
            "trace_id": "AC-001",
            "requirement_ref": "REQ-001",
            "given": "给定输入",
            "when": "执行操作",
            "then": "观测结果",
            "measurable": True,
        }

    def _rejects(self, mutate):
        record = self._valid()
        mutate(record)
        with self.assertRaises(RequirementsError) as ctx:
            validate_criterion(record)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_RECORD)

    def test_valid_criterion_passes(self):
        self.assertEqual(validate_criterion(self._valid())["trace_id"], "AC-001")

    def test_bad_trace_id_rejected(self):
        self._rejects(lambda r: r.__setitem__("trace_id", "AC-1"))

    def test_bad_requirement_ref_rejected(self):
        self._rejects(lambda r: r.__setitem__("requirement_ref", "AC-001"))

    def test_missing_given_rejected(self):
        self._rejects(lambda r: r.__setitem__("given", ""))

    def test_missing_when_rejected(self):
        self._rejects(lambda r: r.__setitem__("when", "  "))

    def test_missing_then_rejected(self):
        self._rejects(lambda r: r.__setitem__("then", None))

    def test_non_boolean_measurable_rejected(self):
        self._rejects(lambda r: r.__setitem__("measurable", "yes"))


class ValidateExampleNegativeTest(unittest.TestCase):
    def _valid(self):
        return {
            "trace_id": "EX-001",
            "criterion_id": "AC-001",
            "kind": "sample_io",
            "input": "样例输入",
            "expected_output": "期望输出",
        }

    def _rejects(self, mutate):
        record = self._valid()
        mutate(record)
        with self.assertRaises(RequirementsError) as ctx:
            validate_example(record)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_RECORD)

    def test_valid_example_passes(self):
        self.assertEqual(validate_example(self._valid())["trace_id"], "EX-001")

    def test_bad_trace_id_rejected(self):
        self._rejects(lambda r: r.__setitem__("trace_id", "EX-1"))

    def test_bad_criterion_id_rejected(self):
        self._rejects(lambda r: r.__setitem__("criterion_id", "EX-001"))

    def test_bad_kind_rejected(self):
        self._rejects(lambda r: r.__setitem__("kind", "unknown_kind"))

    def test_missing_input_rejected(self):
        self._rejects(lambda r: r.__setitem__("input", ""))

    def test_missing_expected_output_rejected(self):
        self._rejects(lambda r: r.__setitem__("expected_output", " "))


class ValidateAssumptionNegativeTest(unittest.TestCase):
    def _valid(self):
        return {
            "trace_id": "ASM-001",
            "requirement": "账号凭证安全存储",
            "basis": "输入出现登录场景",
            "verify_by": "确认凭证管理方式",
            "question": "账号数据由谁存储？",
            "status": "hypothesis",
            "requirement_ref": "REQ-001",
        }

    def test_valid_assumption_passes(self):
        self.assertEqual(validate_assumption(self._valid())["trace_id"], "ASM-001")

    def test_bad_trace_id_rejected(self):
        record = self._valid()
        record["trace_id"] = "ASM-1"
        with self.assertRaises(RequirementsError) as ctx:
            validate_assumption(record)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_RECORD)

    def test_non_hypothesis_status_rejected(self):
        record = self._valid()
        record["status"] = "confirmed"
        with self.assertRaises(RequirementsError) as ctx:
            validate_assumption(record)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_RECORD)


if __name__ == "__main__":
    unittest.main()