"""NFR-004 微核零改动校验（Issue #24）：记忆变更只落在 memory 构件与配置/脚本/文档。

比较基线走共享实现 `evilswe.organization.baseline`（用例与演示同源）：
显式 `EVILSWE_BASELINE_REF` → `origin/<base>` → 本地 `<base>`，并统一取与 HEAD 的
merge-base。取不到基线即 fail-closed，不静默 skip。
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
    require_baseline_ref,
)

KERNEL_DIR = os.path.join("src", "evilswe")
# 构件目录白名单：新增构件（organization / blackboard / memory）的源码落位不算改核
ALLOWED_PREFIXES = (
    os.path.join("src", "evilswe", "organization"),
    os.path.join("src", "evilswe", "blackboard"),
    os.path.join("src", "evilswe", "memory"),
)


def _outside_allowed(path):
    for prefix in ALLOWED_PREFIXES:
        if path == prefix or path.startswith(prefix + os.sep):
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


class MemoryNoKernelChangeTest(unittest.TestCase):
    def test_only_memory_module_added_under_src_evilswe(self):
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
            "NFR-004 违约：记忆变更改动了既有微核源码：%s" % kernel_changes,
        )

    def test_memory_module_is_new_component(self):
        module_dir = os.path.join(ROOT, "src", "evilswe", "memory")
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


if __name__ == "__main__":
    unittest.main()