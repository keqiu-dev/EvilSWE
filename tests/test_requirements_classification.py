"""功能与非功能需求分类测试（Issue #34 / 任务 13 / RE-006）。

断言口径：含非功能类目线索的子句归 `non_functional` 并带类目码/名称；量化阈值只能
取自用户原文（`quantified_from=user_input`），原文没给阈值时 `quantified=None` 并
登记歧义——绝不预置 EvilSWE 自身 NFR 基线数值。
"""

import unittest

from support import make_requirements_env

from evilswe.requirements import (
    CATEGORY_FUNCTIONAL,
    CATEGORY_NON_FUNCTIONAL,
    ISSUE_AMBIGUITY,
    NFR_POLICY_TARGET_PROJECT,
    QUANTIFIED_FROM_USER_INPUT,
)

MIXED_STATEMENT = "系统需要支持用户注册。登录响应时间不超过 2 秒。"
UNQUANTIFIED_STATEMENT = "系统在高峰期要保持稳定。"


def _by_category(document, category):
    return [item for item in document["items"] if item["category"] == category]


class ClassificationTest(unittest.TestCase):
    def setUp(self):
        self.env = make_requirements_env(self)
        self.manager = self.env["manager"]

    def test_functional_and_non_functional_are_separated(self):
        document = self.manager.analyze(MIXED_STATEMENT)
        functional = _by_category(document, CATEGORY_FUNCTIONAL)
        non_functional = _by_category(document, CATEGORY_NON_FUNCTIONAL)
        self.assertEqual(len(functional), 1)
        self.assertEqual(len(non_functional), 1)
        self.assertEqual(non_functional[0]["source_clause"], "登录响应时间不超过 2 秒")

    def test_non_functional_item_carries_category_code(self):
        document = self.manager.analyze(MIXED_STATEMENT)
        item = _by_category(document, CATEGORY_NON_FUNCTIONAL)[0]
        self.assertEqual(item["nfr_code"], "performance")
        self.assertEqual(item["nfr_name"], "性能")

    def test_functional_item_has_no_nfr_code(self):
        document = self.manager.analyze(MIXED_STATEMENT)
        item = _by_category(document, CATEGORY_FUNCTIONAL)[0]
        self.assertIsNone(item["nfr_code"])

    def test_quantified_threshold_comes_from_user_input(self):
        document = self.manager.analyze(MIXED_STATEMENT)
        item = _by_category(document, CATEGORY_NON_FUNCTIONAL)[0]
        self.assertEqual(item["quantified"], "2 秒")
        self.assertEqual(item["quantified_from"], QUANTIFIED_FROM_USER_INPUT)
        self.assertIn(item["quantified"], MIXED_STATEMENT)

    def test_unquantified_non_functional_is_not_preset(self):
        document = self.manager.analyze(UNQUANTIFIED_STATEMENT)
        items = _by_category(document, CATEGORY_NON_FUNCTIONAL)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["nfr_code"], "availability")
        self.assertIsNone(item["quantified"])
        self.assertIsNone(item["quantified_from"])

    def test_unquantified_non_functional_raises_ambiguity(self):
        document = self.manager.analyze(UNQUANTIFIED_STATEMENT)
        ambiguities = [
            issue for issue in document["issues"] if issue["kind"] == ISSUE_AMBIGUITY
        ]
        self.assertTrue(ambiguities)
        self.assertTrue(
            any("量化" in issue["basis"] for issue in ambiguities),
            [issue["basis"] for issue in ambiguities],
        )

    def test_quantified_values_only_ever_come_from_the_statement(self):
        for statement in (MIXED_STATEMENT, UNQUANTIFIED_STATEMENT):
            document = self.manager.analyze(statement)
            for item in _by_category(document, CATEGORY_NON_FUNCTIONAL):
                if item["quantified"] is not None:
                    self.assertIn(item["quantified"], statement)

    def test_document_declares_target_project_policy(self):
        document = self.manager.analyze(UNQUANTIFIED_STATEMENT)
        self.assertEqual(document["nfr_policy"], NFR_POLICY_TARGET_PROJECT)

    def test_classification_counts_match_items(self):
        document = self.manager.analyze(MIXED_STATEMENT)
        self.assertEqual(
            document["classification"]["functional"],
            len(_by_category(document, CATEGORY_FUNCTIONAL)),
        )
        self.assertEqual(
            document["classification"]["non_functional"],
            len(_by_category(document, CATEGORY_NON_FUNCTIONAL)),
        )
        self.assertEqual(document["classification"]["nfr_codes"], ["performance"])

    def test_every_item_is_classified(self):
        document = self.manager.analyze(MIXED_STATEMENT)
        categories = {item["category"] for item in document["items"]}
        self.assertEqual(
            categories, {CATEGORY_FUNCTIONAL, CATEGORY_NON_FUNCTIONAL}
        )


if __name__ == "__main__":
    unittest.main()