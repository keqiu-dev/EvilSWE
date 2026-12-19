"""NFR-004 微核零改动校验：组织变更只落在 organization 构件与配置/脚本/文档。

比较基线走共享实现 `evilswe.organization.baseline`（用例与演示同源，避免两处口径漂移）：
显式 `EVILSWE_BASELINE_REF` → `origin/<base>` → 本地 `<base>`，并统一取与 HEAD 的
merge-base 作为比较基线。不采信可能陈旧的本地 main（陈旧 main 会把此前已合入的微核
模块误判成改核），浅克隆下也不静默 skipTest —— 取不到基线即 fail-closed。
"""

import os
import subprocess
import sys
import tempfile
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
# 构件目录白名单：新增构件（organization / blackboard）的源码落位不算改核
ALLOWED_PREFIXES = (
    os.path.join("src", "evilswe", "organization"),
    os.path.join("src", "evilswe", "blackboard"),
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


def _sha(root, ref):
    probe = _git(root, "rev-parse", "--verify", "--quiet", ref)
    if probe.returncode != 0:
        return None
    return probe.stdout.decode("utf-8", "replace").strip()


class NoKernelChangeTest(unittest.TestCase):
    def test_only_organization_module_added_under_src_evilswe(self):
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
            "NFR-004 违约：组织变更改动了既有微核源码：%s" % kernel_changes,
        )

    def test_organization_module_is_new_component(self):
        module_dir = os.path.join(ROOT, "src", "evilswe", "organization")
        self.assertTrue(os.path.isdir(module_dir))
        for name in (
            "__init__.py",
            "baseline.py",
            "catalog.py",
            "manager.py",
            "model.py",
            "store.py",
        ):
            self.assertTrue(os.path.isfile(os.path.join(module_dir, name)))


class BaselineRefResolutionTest(unittest.TestCase):
    """R4：基线解析必须确定、可覆盖，且取不到时 fail-closed（不 skipTest）。"""

    def test_explicit_env_override_wins(self):
        expected = _sha(ROOT, "HEAD")
        self.assertIsNotNone(expected, "当前工作区不是 git 检出，无法校验基线解析")
        self.assertEqual(
            resolve_baseline_ref(ROOT, environ={BASELINE_ENV_VAR: "HEAD"}), expected
        )

    def test_unresolvable_explicit_ref_fails_closed(self):
        with self.assertRaises(BaselineUnavailable):
            resolve_baseline_ref(
                ROOT, environ={BASELINE_ENV_VAR: "refs/heads/does-not-exist"}
            )

    def test_candidate_order_prefers_origin_refs_over_local_main(self):
        refs = candidate_refs(environ={})
        self.assertLess(refs.index("origin/main"), refs.index("main"))

    def test_missing_baseline_in_git_repo_is_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_git(tmp, "init").returncode, 0, "git init 不可用")
            with self.assertRaises(BaselineUnavailable):
                require_baseline_ref(tmp, environ={})

    def test_non_git_directory_has_no_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(require_baseline_ref(tmp, environ={}))


if __name__ == "__main__":
    unittest.main()