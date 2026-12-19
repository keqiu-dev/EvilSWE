"""黑板构件零改核校验（NFR-004）：只允许新增 src/evilswe/blackboard。

基线与 `tests/test_organization_no_kernel_change.py` 共用同一处实现
（`evilswe.organization.baseline`），不复制候选顺序，避免两处口径漂移。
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
    candidate_refs,
    require_baseline_ref,
    resolve_baseline_ref,
)

KERNEL_DIR = os.path.join("src", "evilswe")
ALLOWED_PREFIXES = (
    os.path.join("src", "evilswe", "organization"),
    os.path.join("src", "evilswe", "blackboard"),
)
MODULE_DIR = os.path.join(ROOT, "src", "evilswe", "blackboard")
MODULE_FILES = (
    "__init__.py",
    "catalog.py",
    "constants.py",
    "errors.py",
    "integration.py",
    "manager.py",
    "model.py",
    "projection.py",
    "store.py",
)


def _git(root, *args):
    return subprocess.run(
        ["git"] + list(args),
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def _outside_allowed(path):
    for prefix in ALLOWED_PREFIXES:
        if path == prefix or path.startswith(prefix + os.sep):
            return False
    return True


class BlackboardNoKernelChangeTest(unittest.TestCase):
    def test_only_blackboard_and_organization_added_under_src_evilswe(self):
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
            "NFR-004 违约：黑板变更改动了既有微核源码：%s" % kernel_changes,
        )

    def test_blackboard_module_is_new_component(self):
        self.assertTrue(os.path.isdir(MODULE_DIR), "黑板构件目录缺失")
        for name in MODULE_FILES:
            self.assertTrue(
                os.path.isfile(os.path.join(MODULE_DIR, name)),
                "黑板构件缺少文件：%s" % name,
            )

    def test_blackboard_config_is_extension_point(self):
        config = os.path.join(ROOT, "config", "blackboard-model.json")
        self.assertTrue(os.path.isfile(config), "缺少黑榜配置 config/blackboard-model.json")

    def test_baseline_resolution_shared_with_organization_gate(self):
        # 与组织门禁同源：显式覆盖解析到 HEAD，缺基线 fail-closed
        expected = _git(ROOT, "rev-parse", "--verify", "--quiet", "HEAD")
        self.assertEqual(expected.returncode, 0, "当前工作区不是 git 检出")
        sha = expected.stdout.decode("utf-8", "replace").strip()
        self.assertEqual(
            resolve_baseline_ref(ROOT, environ={BASELINE_ENV_VAR: "HEAD"}), sha
        )
        with self.assertRaises(BaselineUnavailable):
            resolve_baseline_ref(
                ROOT, environ={BASELINE_ENV_VAR: "refs/heads/does-not-exist"}
            )
        self.assertLess(candidate_refs(environ={}).index("origin/main"), candidate_refs(environ={}).index("main"))


if __name__ == "__main__":
    unittest.main()