"""NFR-004 微核零改动校验：组织变更只落在 organization 构件与配置/脚本/文档。"""

import os
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KERNEL_DIR = os.path.join("src", "evilswe")
ALLOWED_PREFIX = os.path.join("src", "evilswe", "organization")


def _git(*args):
    return subprocess.run(
        ["git"] + list(args),
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def _baseline_ref():
    for ref in ("main", "origin/main"):
        probe = _git("rev-parse", "--verify", "--quiet", ref)
        if probe.returncode == 0:
            return ref
    return None


class NoKernelChangeTest(unittest.TestCase):
    def test_only_organization_module_added_under_src_evilswe(self):
        ref = _baseline_ref()
        if ref is None:
            self.skipTest("缺少 main/origin/main 基线引用，跳过 git diff 校验")
        result = _git("diff", "--name-only", ref, "--", KERNEL_DIR)
        if result.returncode != 0:
            self.skipTest("git diff 不可用：%s" % result.stderr.decode("utf-8", "replace"))
        changed = [
            line.strip()
            for line in result.stdout.decode("utf-8").splitlines()
            if line.strip()
        ]
        kernel_changes = [
            path
            for path in changed
            if not path.startswith(ALLOWED_PREFIX + os.sep)
            and path != ALLOWED_PREFIX
        ]
        self.assertEqual(
            kernel_changes,
            [],
            "NFR-004 违约：组织变更改动了既有微核源码：%s" % kernel_changes,
        )

    def test_organization_module_is_new_component(self):
        module_dir = os.path.join(ROOT, "src", "evilswe", "organization")
        self.assertTrue(os.path.isdir(module_dir))
        for name in ("__init__.py", "catalog.py", "manager.py", "model.py", "store.py"):
            self.assertTrue(os.path.isfile(os.path.join(module_dir, name)))


if __name__ == "__main__":
    unittest.main()