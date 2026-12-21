"""NFR-004 微核零改动校验（Issue #30）：handover 变更只落在新构件与白名单单点。

比较基线走共享实现 `evilswe.organization.baseline`（用例与演示同源）；
白名单唯一真值 `COMPONENT_DIRS`（新增构件落位声明），本任务单点增列 handover
（与 context 构件落地口径一致）。
"""

import ast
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
BASELINE_PATH = "src/evilswe/organization/baseline.py"


def _parse_component_dirs(line):
    stripped = line.strip()
    if not stripped.startswith("COMPONENT_DIRS") or "=" not in stripped:
        return None
    name, rhs = stripped.split("=", 1)
    if name.strip() != "COMPONENT_DIRS":
        return None
    try:
        value = ast.literal_eval(rhs.strip())
    except (SyntaxError, ValueError):
        return None
    return value if isinstance(value, tuple) else None


def _is_expected_baseline_change(diff_text):
    """白名单单点增列：只允许 COMPONENT_DIRS 末尾追加一个构件目录。"""
    removed = []
    added = []
    for line in diff_text.splitlines():
        if line.startswith("---") or line.startswith("+++"):
            continue
        if line.startswith("-"):
            removed.append(line[1:])
        elif line.startswith("+"):
            added.append(line[1:])
    if len(removed) != 1 or len(added) != 1:
        return False
    old = _parse_component_dirs(removed[0])
    new = _parse_component_dirs(added[0])
    if old is None or new is None:
        return False
    if len(new) != len(old) + 1 or new[:-1] != old:
        return False
    return new[-1] not in old


def _outside_allowed(path, root=None, ref=None):
    if is_component_path(path):
        return False
    if path == BASELINE_PATH and root is not None and ref is not None:
        result = _git(root, "diff", ref, "--", BASELINE_PATH)
        if result.returncode != 0:
            return True
        return not _is_expected_baseline_change(
            result.stdout.decode("utf-8", "replace")
        )
    return True


def _git(root, *args):
    return subprocess.run(
        ["git"] + list(args),
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


class HandoverNoKernelChangeTest(unittest.TestCase):
    def test_only_declared_components_added_under_src_evilswe(self):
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
        kernel_changes = [
            path for path in changed if _outside_allowed(path, root=ROOT, ref=ref)
        ]
        self.assertEqual(
            kernel_changes,
            [],
            "NFR-004 违约：交接变更改动了既有微核源码：%s" % kernel_changes,
        )

    def test_handover_module_is_new_component(self):
        module_dir = os.path.join(ROOT, "src", "evilswe", "handover")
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

    def test_baseline_whitelist_declares_handover(self):
        self.assertTrue(is_component_path("src/evilswe/handover/manager.py"))
        self.assertTrue(is_component_path("src/evilswe/handover"))
        self.assertFalse(is_component_path("src/evilswe/task/registry.py"))
        self.assertFalse(is_component_path("src/evilswe/handovers.py"))

    def test_baseline_change_only_allows_one_whitelist_addition(self):
        allowed = (
            "diff --git a/src/evilswe/organization/baseline.py "
            "b/src/evilswe/organization/baseline.py\n"
            "--- a/src/evilswe/organization/baseline.py\n"
            "+++ b/src/evilswe/organization/baseline.py\n"
            "@@ -118,7 +118,7 @@\n"
            '-COMPONENT_DIRS = ("organization", "blackboard", "memory", "context")\n'
            '+COMPONENT_DIRS = ("organization", "blackboard", "memory", "context", "handover")\n'
        )
        self.assertTrue(_is_expected_baseline_change(allowed))
        extra_change = allowed + (
            "-def is_component_path(path):\n"
            "+def is_component_path(path, wildcard=False):\n"
        )
        self.assertFalse(_is_expected_baseline_change(extra_change))
        extra_member = (
            '-COMPONENT_DIRS = ("organization", "blackboard", "memory", "context")\n'
            '+COMPONENT_DIRS = ("organization", "blackboard", "memory", "context", "handover", "task")\n'
        )
        self.assertFalse(_is_expected_baseline_change(extra_member))
        reordered = (
            '-COMPONENT_DIRS = ("organization", "blackboard", "memory", "context")\n'
            '+COMPONENT_DIRS = ("handover", "organization", "blackboard", "memory", "context")\n'
        )
        self.assertFalse(_is_expected_baseline_change(reordered))


if __name__ == "__main__":
    unittest.main()