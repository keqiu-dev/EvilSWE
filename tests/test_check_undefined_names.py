"""零依赖未定义名静态检查测试（Issue #28 审查遗留项）。

断言口径：`scripts/check_undefined_names.py` 必须拦住 NameError 类缺陷
（模块级与函数作用域未定义名），并对仓库当前代码零误报。
"""

import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "check_undefined_names.py")


def _run(paths):
    return subprocess.run(
        [sys.executable, SCRIPT] + list(paths),
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


class UndefinedNamesCheckTest(unittest.TestCase):
    def test_repository_is_clean(self):
        result = _run([])
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("未定义名 0 处", result.stdout)

    def test_missing_module_and_function_names_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "bad.py"), "w", encoding="utf-8") as fh:
                fh.write(
                    "def f():\n"
                    "    return MISSING_IN_FUNCTION\n"
                    "\n"
                    "print(f(), MISSING_AT_MODULE)\n"
                )
            result = _run([tmp])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MISSING_IN_FUNCTION", result.stdout)
        self.assertIn("MISSING_AT_MODULE", result.stdout)

    def test_local_and_builtin_names_are_not_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "ok.py"), "w", encoding="utf-8") as fh:
                fh.write(
                    "import os\n"
                    "CONST = 1\n"
                    "\n"
                    "def f(value, *args):\n"
                    "    total = sum(args)\n"
                    "    return os.path.basename(str(value)) + str(CONST) + str(total)\n"
                    "\n"
                    "print([f(item) for item in (1, 2)])\n"
                )
            result = _run([tmp])
        self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == "__main__":
    unittest.main()