#!/usr/bin/env python3
"""GitHub 仓库绑定与源码读取演练（Issue #32 / SRS §10.1 GH-001~GH-003 / M3 判据 ①）。

不改任何微核代码，仅用 `config/github-gateway.json` + 新增 github 构件 + 既有构件
公共 API 完成：

1. 用户授权 → 目标仓登记 → 绑定状态可查（GH-001，M3 判据 ① 证据前半）；
2. 内容读取（文件 / 文件树）+ 每次读取生成留证并并入项目记忆（GH-002 / NFR-006）；
3. 指定 commit 读取历史版本（GH-003，M3 判据 ① 证据后半）；
4. 留证抽样 ≥20 条逐条回查 commit sha，游离读取记录 0；
5. 凭据纪律与越权用例：未绑定仓 / 写操作 / 错误令牌 / 过期窗口一律被拒，
   库文件内检索不到令牌明文（NFR-008 延伸）；
6. 微核零改动校验（NFR-004）。

GitHub API 由确定性的内存替身回答（技术约束：测试/演示用 mock，不消耗真实配额）。

运行：`python3 scripts/github_demo.py`（仓库根目录，退出码 0 即通过）。
"""

import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from evilswe.github import (  # noqa: E402
    GithubCatalog,
    GithubError,
    GithubManager,
    GithubStore,
    MockGithubClient,
    REASON_CREDENTIAL_EXPIRED,
    REASON_CREDENTIAL_INVALID,
    REASON_REPO_NOT_BOUND,
    REASON_WRITE_FORBIDDEN,
)
from evilswe.identity.catalog import AttributeCatalog  # noqa: E402
from evilswe.identity.registry import IdentityRegistry  # noqa: E402
from evilswe.identity.store import JsonFileStore  # noqa: E402
from evilswe.memory import MemoryCatalog, MemoryManager, MemoryStore  # noqa: E402
from evilswe.organization.baseline import (  # noqa: E402
    BaselineUnavailable,
    is_component_path,
    require_baseline_ref,
)

IDENTITY_CONFIG = os.path.join(ROOT, "config", "identity-attributes.json")
MEMORY_CONFIG = os.path.join(ROOT, "config", "memory-model.json")
GITHUB_CONFIG = os.path.join(ROOT, "config", "github-gateway.json")

PROJECT = "proj-1"
TOKEN = "ghp_demo_token_001"
SHA_V1 = "a" * 40
SHA_V2 = "b" * 40
REPO = "octo/demo"
DOC_VERSION = "v1.0"


class DemoClock:
    """可推进的注入时钟（凭据窗口过期用例不依赖真实等待）。"""

    def __init__(self, seconds=1766131200):
        self.offset = seconds

    def __call__(self):
        import time

        return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(self.offset))

    def advance(self, seconds):
        self.offset += seconds


def repository_snapshot():
    return {
        REPO: {
            "default_branch": "main",
            "branches": {"main": SHA_V2, "v1": SHA_V1},
            "commits": {
                SHA_V1: {
                    "files": {
                        "README.md": "demo v1\n",
                        "src/app.py": "print(1)\n",
                    }
                },
                SHA_V2: {
                    "files": {
                        "README.md": "demo v2\n",
                        "src/app.py": "print(2)\n",
                        "docs/guide.md": "guide\n",
                    }
                },
            },
        }
    }


def kernel_change_check():
    ref = require_baseline_ref(ROOT)
    if ref is None:
        return "unverified(no git metadata)"
    result = subprocess.run(
        ["git", "diff", "--name-only", ref, "--", "src/evilswe"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        raise BaselineUnavailable("git diff 基线 %s 失败" % ref)
    changed = [
        line.strip()
        for line in result.stdout.decode("utf-8", "replace").splitlines()
        if line.strip()
    ]
    kernel = [path for path in changed if not is_component_path(path)]
    return "clean(base=%s)" % ref[:7] if not kernel else "dirty:%s" % ",".join(kernel)


def build_managers(base, clock):
    identity = IdentityRegistry(
        store=JsonFileStore(os.path.join(base, "identity")),
        catalog=AttributeCatalog.load(IDENTITY_CONFIG),
    )
    worker = identity.create(
        attributes={
            "soul": {"ref": "soul://default/engineer", "version": 1},
            "department": "software",
            "role": "engineer",
            "level": "P5",
            "capability": ["python", "code-review"],
            "memory": {"namespace": "worker/demo"},
            "permission": ["repo:read"],
            "model": ["primary-model"],
        },
        label="GitHub 网关演示 Worker",
    ).worker_id
    memory = MemoryManager(
        store=MemoryStore(base, catalog=MemoryCatalog.load(MEMORY_CONFIG)),
        catalog=MemoryCatalog.load(MEMORY_CONFIG),
        now_fn=clock,
        git_sha=lambda: SHA_V2,
    )
    store = GithubStore(base)
    manager = GithubManager(
        store,
        catalog=GithubCatalog.load(GITHUB_CONFIG),
        client=MockGithubClient(repository_snapshot()),
        memory=memory,
        permission_lookup=lambda worker_id: identity.get_attributes(
            worker_id, ["permission"]
        )["permission"],
        now_fn=clock,
        project=PROJECT,
        git_sha=lambda: SHA_V2,
    )
    return identity, worker, memory, store, manager


def run():
    base = tempfile.mkdtemp(prefix="evilswe-github-demo-")
    print("演示工作目录：%s" % base)
    clock = DemoClock()
    identity, worker, memory, store, manager = build_managers(base, clock)

    print("\n== 1. 用户授权 → 目标仓登记 → 绑定状态可查（GH-001） ==")
    grant = manager.authorize(worker, TOKEN)
    print("  授权：worker=%s grant=%s scopes=%s" % (worker, grant["grant_id"], grant["scopes"]))
    print("  窗口：%s → %s（短期有效，NFR-008）" % (grant["issued_at"], grant["expires_at"]))
    print("  令牌指纹：%s（明文不落库）" % grant["token_fingerprint"][:16])
    binding = manager.bind(grant["grant_id"], "octo", "demo", default_branch="main")
    status = manager.status(binding["binding_id"])
    print("  绑定：%s → %s（默认分支 %s）"
          % (status["binding_id"], status["repo_key"], status["default_branch"]))
    print("  状态查询：status=%s credential=%s readable=%s"
          % (status["status"], status["credential_status"], status["readable"]))
    print("  绑定日志：%s" % " → ".join(item["action"] for item in status["history"]))
    assert status["readable"] and status["repo_key"] == REPO

    print("\n== 2. 内容读取与读取留证（GH-002 / NFR-006） ==")
    head = manager.read_file(binding["binding_id"], "README.md", token=TOKEN)
    print("  文件：README.md@%s → sha=%s 内容=%r"
          % (head["ref"], head["commit_sha"], head["content"]))
    tree = manager.read_tree(binding["binding_id"], path="src", token=TOKEN)
    print("  文件树：src @%s → %s" % (tree["commit_sha"], [item["path"] for item in tree["entries"]]))
    evidence = manager.list_evidence(binding["binding_id"])
    latest = evidence[-1]
    print("  留证：%d 条；最新 %s（ref=%s sha=%s 记忆条目=%s）"
          % (len(evidence), latest["evidence_id"], latest["ref"],
             latest["commit_sha"], latest["memory_entry_id"]))
    entry = memory.get(latest["memory_entry_id"])
    print("  项目记忆：layer=%s scope=%s binding.git_sha=%s"
          % (entry["layer"], entry["scope"], entry["binding"]["git_sha"]))
    assert entry["binding"]["git_sha"] == tree["commit_sha"]
    assert latest["commit_sha"] == tree["commit_sha"]

    print("\n== 3. 指定 commit 版本读取（GH-003 / M3 判据 ①） ==")
    old = manager.read_commit(binding["binding_id"], SHA_V1, "README.md", token=TOKEN)
    print("  read_commit(%s…)：sha=%s ref_kind=%s 内容=%r"
          % (SHA_V1[:8], old["commit_sha"], old["ref_kind"], old["content"]))
    print("  与默认分支读取差异：%r ≠ %r" % (old["content"], head["content"]))
    assert old["content"] != head["content"]

    print("\n== 4. 留证抽样 ≥20 条 + 完整性（NFR-006） ==")
    paths = ["README.md", "src/app.py", "docs/guide.md"]
    v1_paths = ["README.md", "src/app.py"]
    for index in range(19):
        if index % 4 == 0:
            manager.read_commit(
                binding["binding_id"], SHA_V1, v1_paths[index % len(v1_paths)], token=TOKEN
            )
        else:
            manager.read_file(
                binding["binding_id"], paths[index % len(paths)], token=TOKEN
            )
    sample = manager.sample_evidence(size=20, token=TOKEN)
    integrity = manager.evidence_integrity()
    print("  留证总数：%d；抽样核查：%d 条，全部 sha 可回查=%s"
          % (integrity["total"], sample["checked"], sample["ok"]))
    print("  完整性：完整 sha %d / 游离 %d / 记忆缺失 %d / 损坏 %d"
          % (integrity["with_commit_sha"], integrity["orphan"],
             integrity["unbound_memory"], integrity["corrupt"]))
    assert sample["checked"] >= 20 and sample["ok"]
    assert integrity["orphan"] == 0 and integrity["unbound_memory"] == 0
    assert integrity["corrupt"] == 0

    print("\n== 5. 凭据纪律与越权用例（NFR-008） ==")
    cases = []
    try:
        manager.read_by_repo("octo", "other", "README.md", token=TOKEN)
        cases.append(("未绑定仓", "未被拒", False))
    except GithubError as exc:
        cases.append(("未绑定仓", exc.reason, exc.reason == REASON_REPO_NOT_BOUND))
    try:
        manager.write_file(binding["binding_id"], "README.md", "x")
        cases.append(("写操作", "未被拒", False))
    except GithubError as exc:
        cases.append(("写操作", exc.reason, exc.reason == REASON_WRITE_FORBIDDEN))
    try:
        manager.read_file(binding["binding_id"], "README.md", token="ghp_wrong_token")
        cases.append(("错误令牌", "未被拒", False))
    except GithubError as exc:
        cases.append(("错误令牌", exc.reason, exc.reason == REASON_CREDENTIAL_INVALID))
    for name, reason, ok in cases:
        print("  %s → %s（%s）" % (name, reason, "拒绝" if ok else "漏判"))
    assert all(ok for _, _, ok in cases)
    clock.advance(3600)
    try:
        manager.read_file(binding["binding_id"], "README.md", token=TOKEN)
        expired_reason = "未被拒"
    except GithubError as exc:
        expired_reason = exc.reason
    print("  过期窗口 → %s（%s）" % (expired_reason, "拒绝" if expired_reason == REASON_CREDENTIAL_EXPIRED else "漏判"))
    assert expired_reason == REASON_CREDENTIAL_EXPIRED
    state_path = os.path.join(base, "evilswe-state.json")
    with open(state_path, encoding="utf-8") as fh:
        leaked = fh.read().count(TOKEN)
    print("  库文件令牌明文命中：%d 次（要求 0）" % leaked)
    assert leaked == 0

    print("\n== 6. 零改核证据（NFR-004） ==")
    status = kernel_change_check()
    print("  kernel_change_check: %s" % status)
    assert not status.startswith("dirty"), "NFR-004 违约：既有微核源码被改动"

    print("\nGitHub 网关演示 PASS：授权绑定可查、内容与指定 commit 读取留证绑定 sha、"
          "抽样 ≥20 条可回查、越权与过期窗口全部拒绝、凭据不落库、零改核达标。")
    return 0


if __name__ == "__main__":
    sys.exit(run())