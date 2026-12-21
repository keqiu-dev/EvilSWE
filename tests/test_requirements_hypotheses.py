"""潜在需求推测与待验证假设标记测试（Issue #34 / 任务 13 / RE-003 / NFR-003）。

断言口径：潜在需求一律标记为待验证假设（`status=hypothesis`），必须附推测依据
（`basis`）、待验证项（`verify_by`）与业务场景提问（`question`）；缺依据的假设
在模型层被拒绝登记，杜绝「凭空推测」混入需求文档。
"""

import unittest

from support import make_requirements_env

from evilswe.requirements import (
    STATUS_HYPOTHESIS,
    RequirementsError,
    REASON_MISSING_BASIS,
    validate_assumption,
)

LOGIN_STATEMENT = "系统需要支持用户登录。"


class LatentRequirementTest(unittest.TestCase):
    def setUp(self):
        self.env = make_requirements_env(self)
        self.manager = self.env["manager"]

    def test_latent_requirements_are_marked_as_hypotheses(self):
        document = self.manager.analyze(LOGIN_STATEMENT)
        self.assertTrue(document["assumptions"])
        for assumption in document["assumptions"]:
            self.assertEqual(assumption["status"], STATUS_HYPOTHESIS)
            self.assertTrue(assumption["assumption"])
            self.assertRegex(assumption["trace_id"], r"^ASM-\d{3}$")

    def test_each_hypothesis_carries_basis_and_verification(self):
        document = self.manager.analyze(LOGIN_STATEMENT)
        for assumption in document["assumptions"]:
            self.assertTrue(assumption["basis"].strip())
            self.assertTrue(assumption["verify_by"].strip())
            self.assertTrue(assumption["question"].strip())
            self.assertTrue(assumption["requirement"].strip())

    def test_login_trigger_infers_account_security_hypothesis(self):
        document = self.manager.analyze(LOGIN_STATEMENT)
        codes = {item["rule_code"] for item in document["assumptions"]}
        self.assertIn("LAT-account", codes)

    def test_hypothesis_basis_names_the_trigger(self):
        document = self.manager.analyze(LOGIN_STATEMENT)
        account = [
            item for item in document["assumptions"] if item["rule_code"] == "LAT-account"
        ][0]
        self.assertIn("登录", account["triggers"])

    def test_hypotheses_are_not_promoted_to_confirmed_requirements(self):
        document = self.manager.analyze(LOGIN_STATEMENT)
        confirmed_ids = {
            item["trace_id"]
            for item in document["items"]
            if item["status"] != STATUS_HYPOTHESIS
        }
        assumption_ids = {item["trace_id"] for item in document["assumptions"]}
        self.assertEqual(confirmed_ids & assumption_ids, set())

    def test_assumption_without_basis_is_rejected(self):
        for basis in ("", "   "):
            with self.assertRaises(RequirementsError) as ctx:
                validate_assumption(
                    {
                        "trace_id": "ASM-001",
                        "requirement": "账号凭证管理",
                        "basis": basis,
                        "verify_by": "确认凭证管理方式",
                        "question": "账号数据由谁存储？",
                    }
                )
            self.assertEqual(ctx.exception.reason, REASON_MISSING_BASIS)

    def test_assumption_without_verification_item_is_rejected(self):
        with self.assertRaises(RequirementsError) as ctx:
            validate_assumption(
                {
                    "trace_id": "ASM-002",
                    "requirement": "账号凭证管理",
                    "basis": "输入出现账号场景",
                    "verify_by": "",
                    "question": "账号数据由谁存储？",
                }
            )
        self.assertEqual(ctx.exception.reason, REASON_MISSING_BASIS)

    def test_valid_assumption_is_accepted(self):
        record = validate_assumption(
            {
                "trace_id": "ASM-003",
                "requirement": "账号凭证管理",
                "basis": "输入出现登录场景但未提及凭证存储",
                "verify_by": "确认凭证由谁管理",
                "question": "凭证如何存储？",
                "status": STATUS_HYPOTHESIS,
            }
        )
        self.assertEqual(record["status"], STATUS_HYPOTHESIS)


if __name__ == "__main__":
    unittest.main()