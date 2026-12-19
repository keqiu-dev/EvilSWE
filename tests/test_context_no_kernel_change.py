"""NFR-004 微核零改动校验（Issue #26）：context 变更只落在新构件与白名单单点。

比较基线走共享实现 `evilswe.organization.baseline`（用例与演示同源）；
白名单唯一真值 `COMPONENT_DIRS`（新增构件落位声明），本任务单点增列 context
（与 memory 构件落地审查修复 6d989f6 同口径）。
"""

import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from evilswe.organization.baseline import (
    ENV_VAR as BASELINE_ENV_VAR,
    BaselineUnavailable,
    is_component_path,
    require_baseline_ref,
)

KERNEL_DIR = os.path.join("src", "evilswe")


def _outside_allowed(path):
    if is_component_path(path):
        return False
    # 白名单单点增列：organization/baseline.py 的 COMPONENT_DIRS 收口（先例 6d989f6）
    if path == "src/evilswe/organization/baseline.py":
        return False
    return True


def _git(root, *args):
    return subprocess.run(
        ["git"] + list(args),
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


class ContextNoKernelChangeTest(unittest.TestCase):
    def test_only_context_module_added_under_src_evilswe(self):
        try:
            ref = require_baseline_ref(ROOT)
        except BaselineUnavailable as exc:
            self.fail(
                "NFR-004 门禁无法解析比较基线（浅克隆 / 缺 origin 分支）：%s；"
                "请以 fetch-depth: 0 检出，或设置 %s" % (exc, BASELINE_ENV_VAR)
            )
        if ref is None:
            self.skipTest("工作区无 git 元数据（非 VCS 检出），无基线可比")
        result = _git(ROOT, "diff", "--name-only", ref, "--", KERNEL_DIR)
        self.assertEqual(
            result.returncode,
            0,
            "git diff 失败：%s" % result.stderr.decode("utf-8", "replace"),
        )
        changed = [
            line.strip()
            for line in result.stdout.decode("utf-8").splitlines()
            if line.strip()
        ]
        kernel_changes = [path for path in changed if _outside_allowed(path)]
        self.assertEqual(
            kernel_changes,
            [],
            "NFR-004 违约：上下文变更改动了既有微核源码：%s" % kernel_changes,
        )

    def test_context_module_is_new_component(self):
        module_dir = os.path.join(ROOT, "src", "evilswe", "context")
        self.assertTrue(os.path.isdir(module_dir))
        for name in (
            "__init__.py",
            "catalog.py",
            "constants.py",
            "errors.py",
            "manager.py",
            "model.py",
            "store.py",
        ):
            self.assertTrue(os.path.isfile(os.path.join(module_dir, name)), name)

    def test_baseline_whitelist_declares_context(self):
        self.assertTrue(is_component_path("src/evilswe/context/manager.py"))
        self.assertTrue(is_component_path("src/evilswe/context"))
        self.assertFalse(is_component_path("src/evilswe/task/registry.py"))
        self.assertFalse(is_component_path("src/evilswe/contextuality.py"))


if __name__ == "__main__":
    unittest.main()
