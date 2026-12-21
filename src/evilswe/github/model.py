"""GitHub 网关记录模型：绑定/凭据/读取留证的结构校验、checksum 防半写。

字段口径来自 `config/github-gateway.json`；`commit_sha` 一律落库为完整 40 位
（简称 ref 先解析再留证，NFR-006「读取留证绑定 commit sha」）。三类记录均带
checksum：读取时复核，半写或内容漂移即拒绝（fail-closed），与交接包/记忆条目
的既有纪律同源。
"""

import copy
import datetime
import hashlib
import json
import re
import uuid
from typing import NoReturn

from .constants import (
    ALLOWED_SCOPES,
    BINDING_ID_PATTERN,
    BINDING_ID_PREFIX,
    BINDING_STATUSES,
    EVIDENCE_ID_PATTERN,
    EVIDENCE_ID_PREFIX,
    GRANT_ID_PATTERN,
    GRANT_ID_PREFIX,
    READ_OPERATIONS,
    REF_KINDS,
    SCHEMA_VERSION,
    SCOPE_READ,
)
from .errors import (
    REASON_EVIDENCE_CORRUPT,
    REASON_EVIDENCE_UNBOUND,
    REASON_INVALID_RECORD,
    REASON_SCOPE_NOT_ALLOWED,
    REASON_WRITE_FORBIDDEN,
    GithubError,
)

UTC = datetime.timezone.utc

OWNER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}$")
REPO_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
BRANCH_PATTERN = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._/-]{0,199}$")
SHA_FULL_PATTERN = re.compile(r"^[0-9a-f]{40}$")
SHA_PREFIX_PATTERN = re.compile(r"^[0-9a-f]{7,40}$")
FINGERPRINT_PATTERN = re.compile(r"^[0-9a-f]{64}$")
PATH_PATTERN = re.compile(r"^[A-Za-z0-9._/@+-][A-Za-z0-9._/@+ -]{0,299}$")


def _fail(reason, message, **details) -> NoReturn:
    raise GithubError(reason, message, **details)


def new_grant_id():
    return GRANT_ID_PREFIX + uuid.uuid4().hex


def new_binding_id():
    return BINDING_ID_PREFIX + uuid.uuid4().hex


def new_evidence_id():
    return EVIDENCE_ID_PREFIX + uuid.uuid4().hex


def parse_datetime(value, field="at"):
    """解析带时区的 UTC ISO-8601 时间戳；缺失时区视为非法。"""
    if not isinstance(value, str) or not value.strip():
        _fail(REASON_INVALID_RECORD, "时间戳非法：%r" % (value,), field=field)
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        _fail(REASON_INVALID_RECORD, "时间戳不可解析：%r" % (value,), field=field)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        _fail(REASON_INVALID_RECORD, "时间戳必须带时区：%r" % (value,), field=field)
    return parsed.astimezone(UTC)


def parse_timestamp(value, field="at"):
    return parse_datetime(value, field=field).isoformat()


def normalize_owner(owner):
    if not isinstance(owner, str) or not OWNER_PATTERN.match(owner.strip()):
        _fail(
            REASON_INVALID_RECORD,
            "GitHub owner 非法：%r" % (owner,),
            owner=owner,
        )
    return owner.strip()


def normalize_repo_name(repo):
    if not isinstance(repo, str) or not REPO_PATTERN.match(repo.strip()):
        _fail(REASON_INVALID_RECORD, "GitHub repo 名非法：%r" % (repo,), repo=repo)
    name = repo.strip()
    if name in (".", ".."):
        _fail(REASON_INVALID_RECORD, "GitHub repo 名非法：%r" % (repo,), repo=repo)
    return name


def repo_key(owner, repo):
    return "%s/%s" % (normalize_owner(owner), normalize_repo_name(repo))


def split_repo_key(value):
    if not isinstance(value, str) or value.count("/") != 1:
        _fail(
            REASON_INVALID_RECORD,
            "repo_key 必须是 owner/repo 形态：%r" % (value,),
            repo_key=value,
        )
    owner, repo = value.split("/")
    return normalize_owner(owner), normalize_repo_name(repo)


def normalize_branch(value):
    if not isinstance(value, str) or not BRANCH_PATTERN.match(value.strip()):
        _fail(REASON_INVALID_RECORD, "分支/ref 名非法：%r" % (value,), ref=value)
    text = value.strip()
    if ".." in text or text.endswith("/") or text.endswith(".lock"):
        _fail(REASON_INVALID_RECORD, "分支/ref 名非法：%r" % (value,), ref=value)
    return text


def normalize_path(value):
    """仓库内路径：允许空串（文件树根）与常规路径，拒绝绝对路径与上跳。"""
    if value is None:
        return ""
    if not isinstance(value, str):
        _fail(REASON_INVALID_RECORD, "路径必须是字符串：%r" % (value,), path=value)
    text = value.strip()
    if not text:
        return ""
    if text.startswith("/") or ".." in text.split("/"):
        _fail(REASON_INVALID_RECORD, "路径非法（绝对路径或上跳）：%r" % (value,), path=value)
    if not PATH_PATTERN.match(text):
        _fail(REASON_INVALID_RECORD, "路径非法：%r" % (value,), path=value)
    return text


def normalize_commit_sha(value, field="commit_sha"):
    """完整 40 位小写 hex commit sha（留证只接受完整值）。"""
    if not isinstance(value, str) or not SHA_FULL_PATTERN.match(value.strip().lower()):
        _fail(
            REASON_EVIDENCE_CORRUPT,
            "commit sha 必须是完整 40 位 hex：%r" % (value,),
            field=field,
        )
    return value.strip().lower()


def normalize_ref_prefix(value):
    """ref 简称（7~40 位 hex）或分支/标签名。"""
    if not isinstance(value, str) or not value.strip():
        _fail(REASON_INVALID_RECORD, "ref 必须非空：%r" % (value,), ref=value)
    text = value.strip()
    if SHA_PREFIX_PATTERN.match(text.lower()):
        return text.lower()
    return normalize_branch(text)


def ref_kind_of(ref):
    return "commit" if SHA_PREFIX_PATTERN.match(str(ref).strip().lower()) else "branch"


def validate_scopes(scopes, allowed=ALLOWED_SCOPES, allow_write=False):
    """凭据/绑定的范围闭集校验；写范围在本任务恒拒（只读起步，NFR-008）。"""
    if not isinstance(scopes, (list, tuple)) or not scopes:
        _fail(REASON_SCOPE_NOT_ALLOWED, "scopes 必须为非空列表", scopes=scopes)
    normalized = []
    for scope in scopes:
        if not isinstance(scope, str) or not scope.strip():
            _fail(REASON_SCOPE_NOT_ALLOWED, "scope 条目非法：%r" % (scope,), scope=scope)
        scope = scope.strip()
        if not allow_write and scope not in ALLOWED_SCOPES:
            raise GithubError(
                REASON_WRITE_FORBIDDEN,
                "只读网关不接受写范围（NFR-008 最小范围）：%r" % scope,
                scope=scope,
            )
        if scope not in allowed and not allow_write:
            _fail(
                REASON_SCOPE_NOT_ALLOWED,
                "scope 未在配置声明：%r" % scope,
                scope=scope,
            )
        if scope not in normalized:
            normalized.append(scope)
    if SCOPE_READ not in normalized:
        _fail(
            REASON_SCOPE_NOT_ALLOWED,
            "范围必须包含读取授权 %s：%r" % (SCOPE_READ, normalized),
            scopes=normalized,
        )
    return normalized


def record_checksum(record):
    payload = {key: value for key, value in record.items() if key != "checksum"}
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def seal(record):
    """计算并写入 checksum；返回深拷贝（不改入参）。"""
    sealed = copy.deepcopy(record)
    sealed.pop("checksum", None)
    sealed["checksum"] = record_checksum(sealed)
    return sealed


def _require_checksum(record, reason=REASON_INVALID_RECORD):
    expected = record_checksum(record)
    if record.get("checksum") != expected:
        _fail(
            reason,
            "记录 checksum 校验失败（半写或内容漂移）",
            checksum=record.get("checksum"),
            expected=expected,
        )


def _require_schema(record):
    if record.get("schema_version") != SCHEMA_VERSION:
        _fail(
            REASON_INVALID_RECORD,
            "记录 schema_version 不支持：%r" % (record.get("schema_version"),),
        )


def _require_history(record):
    history = record.get("history", [])
    if not isinstance(history, list) or any(
        not isinstance(item, dict) for item in history
    ):
        _fail(REASON_INVALID_RECORD, "history 必须是对象列表")
    return copy.deepcopy(history)


def _validate_credential_fields(credential):
    if not isinstance(credential, dict):
        _fail(REASON_INVALID_RECORD, "credential 必须是对象", credential=credential)
    grant_id = credential.get("grant_id")
    if not isinstance(grant_id, str) or not re.match(GRANT_ID_PATTERN, grant_id):
        _fail(
            REASON_INVALID_RECORD,
            "凭据授权 ID 非法：%r" % (grant_id,),
            grant_id=grant_id,
        )
    fingerprint = credential.get("token_fingerprint")
    if not isinstance(fingerprint, str) or not FINGERPRINT_PATTERN.match(fingerprint):
        _fail(
            REASON_INVALID_RECORD,
            "令牌指纹非法（只允许 sha256 hex，不落明文）：%r" % (fingerprint,),
            token_fingerprint=fingerprint,
        )
    issued_at = parse_timestamp(credential.get("issued_at"), field="issued_at")
    expires_at = parse_timestamp(credential.get("expires_at"), field="expires_at")
    if not parse_datetime(expires_at) > parse_datetime(issued_at):
        _fail(
            REASON_INVALID_RECORD,
            "凭据有效期非法：expires_at 必须晚于 issued_at",
            issued_at=issued_at,
            expires_at=expires_at,
        )
    return {
        "grant_id": grant_id,
        "token_fingerprint": fingerprint,
        "issued_at": issued_at,
        "expires_at": expires_at,
    }


def validate_grant(record):
    """校验一条凭据授权记录（存储读取路径）；返回深拷贝。"""
    if not isinstance(record, dict):
        _fail(REASON_INVALID_RECORD, "凭据记录必须是对象")
    _require_schema(record)
    grant_id = record.get("grant_id")
    if not isinstance(grant_id, str) or not re.match(GRANT_ID_PATTERN, grant_id):
        _fail(REASON_INVALID_RECORD, "非法凭据 ID：%r" % (grant_id,), grant_id=grant_id)
    worker_id = record.get("worker_id")
    if not isinstance(worker_id, str) or not worker_id.strip():
        _fail(REASON_INVALID_RECORD, "凭据记录缺少 worker_id")
    scopes = validate_scopes(record.get("scopes"))
    issued_at = parse_timestamp(record.get("issued_at"), field="issued_at")
    expires_at = parse_timestamp(record.get("expires_at"), field="expires_at")
    fingerprint = record.get("token_fingerprint")
    if not isinstance(fingerprint, str) or not FINGERPRINT_PATTERN.match(fingerprint):
        _fail(
            REASON_INVALID_RECORD,
            "令牌指纹非法（只允许 sha256 hex，不落明文）：%r" % (fingerprint,),
        )
    revoked_at = record.get("revoked_at")
    if revoked_at is not None:
        revoked_at = parse_timestamp(revoked_at, field="revoked_at")
    _require_history(record)
    _require_checksum(record)
    normalized = copy.deepcopy(record)
    normalized["scopes"] = scopes
    normalized["issued_at"] = issued_at
    normalized["expires_at"] = expires_at
    normalized["revoked_at"] = revoked_at
    return normalized


def validate_binding_record(record):
    """校验一条仓库绑定记录（存储读取路径）；返回深拷贝。"""
    if not isinstance(record, dict):
        _fail(REASON_INVALID_RECORD, "绑定记录必须是对象")
    _require_schema(record)
    binding_id = record.get("binding_id")
    if not isinstance(binding_id, str) or not re.match(BINDING_ID_PATTERN, binding_id):
        _fail(
            REASON_INVALID_RECORD,
            "非法绑定 ID：%r" % (binding_id,),
            binding_id=binding_id,
        )
    worker_id = record.get("worker_id")
    if not isinstance(worker_id, str) or not worker_id.strip():
        _fail(REASON_INVALID_RECORD, "绑定记录缺少 worker_id")
    owner, repo = split_repo_key(record.get("repo_key"))
    if record.get("owner") is not None and record.get("owner") != owner:
        _fail(REASON_INVALID_RECORD, "绑定记录 owner 与 repo_key 不一致")
    if record.get("repo") is not None and record.get("repo") != repo:
        _fail(REASON_INVALID_RECORD, "绑定记录 repo 与 repo_key 不一致")
    default_branch = normalize_branch(record.get("default_branch"))
    status = record.get("status")
    if status not in BINDING_STATUSES:
        _fail(
            REASON_INVALID_RECORD,
            "绑定状态非法：%r" % (status,),
            status=status,
        )
    scopes = validate_scopes(record.get("scopes"))
    credential = _validate_credential_fields(record.get("credential"))
    bound_at = parse_timestamp(record.get("bound_at"), field="bound_at")
    updated_at = parse_timestamp(record.get("updated_at"), field="updated_at")
    history = _require_history(record)
    _require_checksum(record)
    normalized = copy.deepcopy(record)
    normalized.update(
        {
            "repo_key": "%s/%s" % (owner, repo),
            "owner": owner,
            "repo": repo,
            "default_branch": default_branch,
            "scopes": scopes,
            "credential": credential,
            "bound_at": bound_at,
            "updated_at": updated_at,
            "history": history,
        }
    )
    return normalized


def validate_evidence(record, require_memory=True):
    """校验一条读取留证记录（存储读取路径）；返回深拷贝。

    `commit_sha` 必须是完整 40 位：留证只接受解析后的完整 sha（NFR-006）。
    """
    if not isinstance(record, dict):
        _fail(REASON_EVIDENCE_CORRUPT, "读取留证必须是对象")
    _require_schema(record)
    evidence_id = record.get("evidence_id")
    if not isinstance(evidence_id, str) or not re.match(EVIDENCE_ID_PATTERN, evidence_id):
        _fail(
            REASON_EVIDENCE_CORRUPT,
            "非法留证 ID：%r" % (evidence_id,),
            evidence_id=evidence_id,
        )
    binding_id = record.get("binding_id")
    if not isinstance(binding_id, str) or not re.match(BINDING_ID_PATTERN, binding_id):
        _fail(
            REASON_EVIDENCE_CORRUPT,
            "留证缺少合法 binding_id：%r" % (binding_id,),
            binding_id=binding_id,
        )
    owner, repo = split_repo_key(record.get("repo_key"))
    operation = record.get("operation")
    if operation not in READ_OPERATIONS:
        _fail(
            REASON_EVIDENCE_CORRUPT,
            "留证操作非法（只能是读取类）：%r" % (operation,),
            operation=operation,
        )
    path = normalize_path(record.get("path"))
    ref = record.get("ref")
    if not isinstance(ref, str) or not ref.strip():
        _fail(REASON_EVIDENCE_CORRUPT, "留证缺少 ref：%r" % (ref,))
    ref_kind = record.get("ref_kind")
    if ref_kind not in REF_KINDS:
        _fail(
            REASON_EVIDENCE_CORRUPT,
            "留证 ref_kind 非法：%r" % (ref_kind,),
            ref_kind=ref_kind,
        )
    commit_sha = normalize_commit_sha(record.get("commit_sha"))
    content_sha256 = record.get("content_sha256")
    if not isinstance(content_sha256, str) or not FINGERPRINT_PATTERN.match(
        content_sha256
    ):
        _fail(
            REASON_EVIDENCE_CORRUPT,
            "留证内容摘要非法：%r" % (content_sha256,),
        )
    size = record.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        _fail(REASON_EVIDENCE_CORRUPT, "留证 size 非法：%r" % (size,), size=size)
    worker_id = record.get("worker_id")
    if not isinstance(worker_id, str) or not worker_id.strip():
        _fail(REASON_EVIDENCE_CORRUPT, "留证缺少 worker_id")
    project = record.get("project")
    if not isinstance(project, str) or not project.strip():
        _fail(REASON_EVIDENCE_CORRUPT, "留证缺少归属项目（NFR-008）")
    task_id = record.get("task_id")
    if task_id is not None and (not isinstance(task_id, str) or not task_id.strip()):
        _fail(REASON_EVIDENCE_CORRUPT, "留证 task_id 非法：%r" % (task_id,))
    read_at = parse_timestamp(record.get("read_at"), field="read_at")
    memory_entry_id = record.get("memory_entry_id")
    if memory_entry_id is not None and (
        not isinstance(memory_entry_id, str) or not memory_entry_id.strip()
    ):
        _fail(
            REASON_EVIDENCE_CORRUPT,
            "留证 memory_entry_id 非法：%r" % (memory_entry_id,),
        )
    if require_memory and memory_entry_id is None:
        _fail(
            REASON_EVIDENCE_UNBOUND,
            "读取留证未绑定项目记忆（NFR-006：游离读取记录 0）",
            evidence_id=evidence_id,
        )
    _require_checksum(record, reason=REASON_EVIDENCE_CORRUPT)
    normalized = copy.deepcopy(record)
    normalized.update(
        {
            "repo_key": "%s/%s" % (owner, repo),
            "path": path,
            "ref": ref.strip(),
            "commit_sha": commit_sha,
            "read_at": read_at,
        }
    )
    return normalized


__all__ = [
    "normalize_branch",
    "normalize_commit_sha",
    "normalize_owner",
    "normalize_path",
    "normalize_ref_prefix",
    "normalize_repo_name",
    "new_binding_id",
    "new_evidence_id",
    "new_grant_id",
    "parse_datetime",
    "parse_timestamp",
    "record_checksum",
    "ref_kind_of",
    "repo_key",
    "seal",
    "split_repo_key",
    "validate_binding_record",
    "validate_evidence",
    "validate_grant",
    "validate_scopes",
]