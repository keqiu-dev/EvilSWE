"""产物绑定校验（NFR-006：git sha + 文档版本）。"""

import re

from .constants import GIT_SHA_PATTERN
from .errors import REASON_ARTIFACT_UNBOUND, PersistenceError

_SHA_RE = re.compile(GIT_SHA_PATTERN)


def is_valid_git_sha(git_sha):
    return isinstance(git_sha, str) and bool(_SHA_RE.match(git_sha))


def validate_binding(git_sha, doc_version):
    """校验 git_sha + doc_version 绑定；缺失/非法抛 artifact_unbound。"""
    missing = []
    if not is_valid_git_sha(git_sha):
        missing.append("git_sha")
    if not isinstance(doc_version, str) or not doc_version.strip():
        missing.append("doc_version")
    if missing:
        raise PersistenceError(
            REASON_ARTIFACT_UNBOUND,
            "产物缺少有效绑定字段：%s" % ",".join(missing),
            missing=missing,
            git_sha=git_sha,
            doc_version=doc_version,
        )
    return git_sha, doc_version.strip()


def is_bound(ref):
    """检查一条产物引用/记录是否同时具备有效 git_sha 与 doc_version。"""
    if not isinstance(ref, dict):
        return False
    try:
        validate_binding(ref.get("git_sha"), ref.get("doc_version"))
    except PersistenceError:
        return False
    return True


def validate_artifact_refs(artifact_refs):
    """完成态门禁：任一条未绑定产物即抛 artifact_unbound。"""
    if artifact_refs is None:
        return
    if not isinstance(artifact_refs, list):
        raise PersistenceError(
            REASON_ARTIFACT_UNBOUND,
            "artifact_refs 必须为列表",
            artifact_refs=artifact_refs,
        )
    for index, ref in enumerate(artifact_refs):
        if not is_bound(ref):
            raise PersistenceError(
                REASON_ARTIFACT_UNBOUND,
                "第 %d 条产物未绑定 git_sha/doc_version" % index,
                index=index,
                artifact_ref=ref,
            )