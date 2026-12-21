"""微核零改动（NFR-004）门禁的比较基线解析：用例与演示共用这一处实现。

判据口径（三档，写死不再各处分叉）：

1. 显式覆盖 `EVILSWE_BASELINE_REF` 优先（CI / 接力环境可指定）；显式指定却解析不到
   即 fail-closed，**不回落**到默认候选，避免拿错基线做校验；
2. `GITHUB_BASE_REF` 对应的 `origin/<base>`，其后 `origin/main`、`main` 等候选
   （`origin/*` 一律排在本地同名分支之前：本地 main 可能陈旧，拿它做 diff 会把此前
   已合入的微核模块误判成「本次改核」）；
3. 命中引用后统一取与 HEAD 的 merge-base 作为比较基线——只比本分支引入的改动，
   目标分支推进不再改变结论。

git 元数据存在但一个候选都解析不到（典型：`actions/checkout` 默认 `fetch-depth: 1`
的浅克隆）→ 抛 `BaselineUnavailable`，由调用方 fail-closed；严禁静默 skip 把门禁变成
「看起来通过」。完全没有 git 元数据（源码导出目录）才返回 None（无从比对）。
"""

import os
import subprocess

ENV_VAR = "EVILSWE_BASELINE_REF"
CI_BASE_ENV_VAR = "GITHUB_BASE_REF"

_DEFAULT_CANDIDATES = (
    "origin/main",
    "main",
    "origin/master",
    "master",
)


class BaselineUnavailable(RuntimeError):
    """git 元数据存在但取不到可用基线引用（典型：浅克隆 / 缺 origin 分支）。"""


def _git(root, *args):
    return subprocess.run(
        ["git"] + list(args),
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def _resolve_commit(root, ref):
    """把引用解析为提交 sha；失败返回 None。"""
    if not ref:
        return None
    probe = _git(root, "rev-parse", "--verify", "--quiet", ref)
    if probe.returncode != 0:
        return None
    sha = probe.stdout.decode("utf-8", "replace").strip()
    return sha or None


def is_git_repository(root):
    probe = _git(root, "rev-parse", "--git-dir")
    return probe.returncode == 0


def is_shallow_repository(root):
    probe = _git(root, "rev-parse", "--is-shallow-repository")
    if probe.returncode != 0:
        return False
    return probe.stdout.decode("utf-8", "replace").strip() == "true"


def candidate_refs(environ=None):
    """按优先级给出候选基线引用（`origin/*` 先于本地同名分支）。"""
    env = os.environ if environ is None else environ
    refs = []
    explicit = (env.get(ENV_VAR) or "").strip()
    if explicit:
        refs.append(explicit)
    ci_base = (env.get(CI_BASE_ENV_VAR) or "").strip()
    if ci_base:
        refs.append("origin/%s" % ci_base)
        refs.append(ci_base)
    for ref in _DEFAULT_CANDIDATES:
        refs.append(ref)
    ordered = []
    for ref in refs:
        if ref not in ordered:
            ordered.append(ref)
    return ordered


def merge_base(root, ref):
    """取 HEAD 与 ref 的分叉点；不可得返回 None。"""
    probe = _git(root, "merge-base", "HEAD", ref)
    if probe.returncode != 0:
        return None
    sha = probe.stdout.decode("utf-8", "replace").strip()
    return sha or None


def resolve_baseline_ref(root, environ=None, candidates=None):
    """解析可交给 `git diff` 的基线 sha。

    返回 None 表示无任何候选可解析（调用方可结合 `is_git_repository` 决定语义）；
    显式 `EVILSWE_BASELINE_REF` 不可解析时抛 `BaselineUnavailable`（不静默回落）。
    """
    env = os.environ if environ is None else environ
    refs = list(candidates) if candidates is not None else candidate_refs(env)
    explicit = (env.get(ENV_VAR) or "").strip()
    if explicit:
        # 显式指定即唯一基线：解析不到就报错，绝不回落到 main/origin/main
        sha = _resolve_commit(root, explicit)
        if sha is None:
            raise BaselineUnavailable("%s=%r 无法解析为提交" % (ENV_VAR, explicit))
        return merge_base(root, sha) or sha
    for ref in refs:
        sha = _resolve_commit(root, ref)
        if sha is None:
            continue
        return merge_base(root, sha) or sha
    return None


COMPONENT_DIRS = ("organization", "blackboard", "memory", "context", "handover", "github", "requirements")


def component_paths():
    """新增构件的源码落位目录（相对仓库根，POSIX 分隔符）。"""
    return tuple("src/evilswe/%s" % name for name in COMPONENT_DIRS)


def is_component_path(path):
    """判断路径是否落在新增构件目录内（构件源码落位不算改核，NFR-004）。

    NFR-004 白名单的唯一真值来源：用例与演示一律经本函数判定，不再各写一份
    ALLOWED_PREFIXES —— 四处副本正是「新增 memory 构件后白名单漏更新」的成因。
    """
    normalized = str(path).replace("\\", "/").rstrip("/")
    for base in component_paths():
        if normalized == base or normalized.startswith(base + "/"):
            return True
    return False


def require_baseline_ref(root, environ=None):
    """门禁用入口：取不到基线即 fail-closed（仅在无 git 元数据时返回 None）。"""
    base = resolve_baseline_ref(root, environ=environ)
    if base is not None:
        return base
    if is_git_repository(root):
        raise BaselineUnavailable(
            "git 仓库内未找到可解析的基线引用（候选：%s；浅克隆=%s）——"
            "请以 fetch-depth: 0 检出，或设置 %s"
            % (", ".join(candidate_refs(environ)), is_shallow_repository(root), ENV_VAR)
        )
    return None