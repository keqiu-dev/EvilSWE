"""凭据窗口：短期有效的只读令牌授权，明文不落库（NFR-008 延伸）。

令牌只在授权时算一次 sha256 指纹落库；之后每次读取都要求调用方携带原令牌
并按指纹核验。窗口有明确到期时间，过期/撤销即 fail-closed，凭据不出现在
日志与库文件中（验收：库文件内检索不到令牌明文）。
"""

import datetime
import hashlib

from ..identity.clock import utc_now
from .constants import SCHEMA_VERSION
from .errors import (
    REASON_CREDENTIAL_EXPIRED,
    REASON_CREDENTIAL_INVALID,
    REASON_CREDENTIAL_REQUIRED,
    REASON_CREDENTIAL_REVOKED,
    REASON_INVALID_REQUEST,
    REASON_SCOPE_NOT_ALLOWED,
    REASON_WRITE_FORBIDDEN,
    GithubError,
)
from .model import new_grant_id, parse_datetime, parse_timestamp, seal, validate_scopes


def token_fingerprint(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def validate_token(token):
    """令牌形态校验：非空、无控制字符与首尾空白（避免日志/头部注入）。"""
    if not isinstance(token, str) or not token.strip():
        raise GithubError(
            REASON_CREDENTIAL_INVALID,
            "GitHub 访问令牌必须为非空字符串",
            token_type=type(token).__name__,
        )
    if (
        token != token.strip()
        or any(ch.isspace() for ch in token)
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in token)
    ):
        raise GithubError(
            REASON_CREDENTIAL_INVALID,
            "GitHub 访问令牌不得含空白或控制字符（避免头部/日志注入）",
        )
    if len(token) < 8:
        raise GithubError(
            REASON_CREDENTIAL_INVALID,
            "GitHub 访问令牌长度不足（最短 8 位）",
            length=len(token),
        )
    return token


def issue_grant(catalog, worker_id, token, now=None, ttl_seconds=None, scopes=None):
    """签发一条只读凭据授权（返回已封装的记录，含指纹而不是明文）。"""
    if not isinstance(worker_id, str) or not worker_id.strip():
        raise GithubError(REASON_INVALID_REQUEST, "授权必须绑定非空 worker_id")
    token = validate_token(token)
    now = now or utc_now()
    ttl = catalog.default_ttl_seconds if ttl_seconds is None else ttl_seconds
    if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl <= 0:
        raise GithubError(
            REASON_INVALID_REQUEST, "ttl_seconds 必须是正整数：%r" % (ttl,), ttl=ttl
        )
    if ttl > catalog.max_ttl_seconds:
        raise GithubError(
            REASON_INVALID_REQUEST,
            "ttl_seconds 超出上限（%d > %d）：短期有效是 NFR-008 要求"
            % (ttl, catalog.max_ttl_seconds),
            ttl_seconds=ttl,
            max_ttl_seconds=catalog.max_ttl_seconds,
        )
    normalized_scopes = validate_scopes(
        list(scopes) if scopes is not None else list(catalog.allowed_scopes)
    )
    issued = parse_timestamp(now, field="issued_at")
    expires = parse_timestamp(_shift(issued, ttl), field="expires_at")
    grant = {
        "schema_version": SCHEMA_VERSION,
        "grant_id": new_grant_id(),
        "worker_id": worker_id.strip(),
        "scopes": normalized_scopes,
        "issued_at": issued,
        "expires_at": expires,
        "token_fingerprint": token_fingerprint(token),
        "revoked_at": None,
        "history": [{"at": issued, "action": "issued", "actor": worker_id.strip()}],
    }
    return seal(grant)


def _shift(iso_timestamp, seconds):
    """在带时区的 ISO-8601 时间戳上平移秒数（保持 UTC）。"""
    return (
        parse_datetime(iso_timestamp) + datetime.timedelta(seconds=seconds)
    ).isoformat()


def verify_grant(grant, token, operation, now=None, catalog=None):
    """核验授权是否可用于某次读取操作；任一项不符即 fail-closed。"""
    if not isinstance(grant, dict):
        raise GithubError(REASON_CREDENTIAL_INVALID, "授权记录必须是对象")
    now = now or utc_now()
    if grant.get("revoked_at") is not None:
        raise GithubError(
            REASON_CREDENTIAL_REVOKED,
            "凭据已撤销：%s" % grant.get("revoked_at"),
            grant_id=grant.get("grant_id"),
        )
    if parse_datetime(now) >= parse_datetime(grant.get("expires_at")):
        raise GithubError(
            REASON_CREDENTIAL_EXPIRED,
            "凭据窗口已过期（短期有效，NFR-008）",
            grant_id=grant.get("grant_id"),
            expires_at=grant.get("expires_at"),
            now=now,
        )
    if catalog is not None and operation not in catalog.operations:
        if operation in catalog.forbidden_operations:
            raise GithubError(
                REASON_WRITE_FORBIDDEN,
                "写操作不在本网关能力范围（M7 任务 31 才引入）：%r" % (operation,),
                operation=operation,
            )
        raise GithubError(
            REASON_INVALID_REQUEST,
            "未声明的网关操作：%r" % (operation,),
            operation=operation,
        )
    if catalog is not None and catalog.scope_read not in (grant.get("scopes") or []):
        raise GithubError(
            REASON_SCOPE_NOT_ALLOWED,
            "凭据缺少 %s 范围" % catalog.scope_read,
            scopes=grant.get("scopes"),
        )
    if token is None:
        raise GithubError(
            REASON_CREDENTIAL_REQUIRED,
            "读取必须携带授权令牌（明文不落库，每次读取现用现给）",
            grant_id=grant.get("grant_id"),
        )
    token = validate_token(token)
    if token_fingerprint(token) != grant.get("token_fingerprint"):
        raise GithubError(
            REASON_CREDENTIAL_INVALID,
            "令牌与授权指纹不匹配（凭据已轮换或错用）",
            grant_id=grant.get("grant_id"),
        )
    return grant


__all__ = [
    "issue_grant",
    "token_fingerprint",
    "validate_token",
    "verify_grant",
]