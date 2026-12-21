"""验收条件与验收示例测试（Issue #34 / 任务 13 / RE-008）。

断言口径：每条需求恰好一条验收条件与一条验收示例，成对出现且互相引用；非功能项
已量化时验收条件引用该阈值，未量化时明确标注「阈值待澄清」并 `measurable=False`
——不允许凭空填入任何阈值。
"""

import unittest

from support import make_requirements_env

from evilswe.requirements import (
    CATEGORY_NON_FUNCTIONAL,
    EXAMPLE_KIND_PENDING_THRESHOLD,
    EXAMPLE_KIND_SAMPLE_IO,
    EXAMPLE_KIND_THRESHOLD_CHECK,
)

MIXED_STATEMENT = "系统需要支持用户注册。登录响应时间不超过 2 秒。"
UNQUANTIFIED_STATEMENT = "系统在高峰期要保持稳定。"


class AcceptancePairingTest(unittest.TestCase):
    def setUp(self):
        self.env = make_requirements_env(self)
        self.manager = self.env["manager"]

    def test_criteria_and_examples_are_paired(self):
        document = self.manager.analyze(MIXED_STATEMENT)
        criteria = document["acceptance"]["criteria"]
        examples = document["acceptance"]["examples"]
        self.assertEqual(len(criteria), len(document["items"]))
        self.assertEqual(len(criteria), len(examples))
        self.assertEqual(document["acceptance"]["pair_count"], len(criteria))

    def test_each_example_references_an_existing_criterion(self):
        document = self.manager.analyze(MIXED_STATEMENT)
        criteria = document["acceptance"]["criteria"]
        examples = document["acceptance"]["examples"]
        criterion_ids = [row["trace_id"] for row in criteria]
        self.assertEqual(
            [row["criterion_id"] for row in examples], criterion_ids
        )
        for row in examples:
            self.assertRegex(row["trace_id"], r"^EX-\d{3}$")

    def test_each_criterion_references_an_existing_requirement(self):
        document = self.manager.analyze(MIXED_STATEMENT)
        item_ids = {item["trace_id"] for item in document["items"]}
        for criterion in document["acceptance"]["criteria"]:
            self.assertIn(criterion["requirement_ref"], item_ids)
            self.assertTrue(criterion["given"].strip())
            self.assertTrue(criterion["when"].strip())
            self.assertTrue(criterion["then"].strip())

    def test_functional_acceptance_uses_sample_io_example(self):
        document = self.manager.analyze(MIXED_STATEMENT)
        criteria = document["acceptance"]["criteria"]
        examples = document["acceptance"]["examples"]
        functional_ids = {
            item["trace_id"]
            for item in document["items"]
            if item["category"] != CATEGORY_NON_FUNCTIONAL
        }
        rows = [
            example
            for example in examples
            if any(
                criterion["trace_id"] == example["criterion_id"]
                and criterion["requirement_ref"] in functional_ids
                for criterion in criteria
            )
        ]
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row["kind"], EXAMPLE_KIND_SAMPLE_IO)

    def test_quantified_non_functional_acceptance_tests_the_threshold(self):
        document = self.manager.analyze(MIXED_STATEMENT)
        non_functional_ids = {
            item["trace_id"]
            for item in document["items"]
            if item["category"] == CATEGORY_NON_FUNCTIONAL
        }
        criteria = [
            row
            for row in document["acceptance"]["criteria"]
            if row["requirement_ref"] in non_functional_ids
        ]
        self.assertEqual(len(criteria), 1)
        self.assertTrue(criteria[0]["measurable"])
        self.assertIn("2 秒", criteria[0]["then"])
        example = [
            row
            for row in document["acceptance"]["examples"]
            if row["criterion_id"] == criteria[0]["trace_id"]
        ][0]
        self.assertEqual(example["kind"], EXAMPLE_KIND_THRESHOLD_CHECK)
        self.assertIn("2 秒", example["expected_output"])

    def test_unquantified_non_functional_acceptance_is_not_measurable(self):
        document = self.manager.analyze(UNQUANTIFIED_STATEMENT)
        non_functional_ids = {
            item["trace_id"]
            for item in document["items"]
            if item["category"] == CATEGORY_NON_FUNCTIONAL
        }
        criteria = [
            row
            for row in document["acceptance"]["criteria"]
            if row["requirement_ref"] in non_functional_ids
        ]
        self.assertEqual(len(criteria), 1)
        self.assertFalse(criteria[0]["measurable"])
        self.assertIn("阈值待澄清", criteria[0]["then"])
        example = [
            row
            for row in document["acceptance"]["examples"]
            if row["criterion_id"] == criteria[0]["trace_id"]
        ][0]
        self.assertEqual(example["kind"], EXAMPLE_KIND_PENDING_THRESHOLD)

    def test_no_orphan_example(self):
        document = self.manager.analyze(UNQUANTIFIED_STATEMENT)
        criterion_ids = {
            row["trace_id"] for row in document["acceptance"]["criteria"]
        }
        for example in document["acceptance"]["examples"]:
            self.assertIn(example["criterion_id"], criterion_ids)


if __name__ == "__main__":
    unittest.main()