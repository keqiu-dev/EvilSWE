"""GitHub 网关配置目录：操作闭集、凭据窗口、API 口径与留证规则的加载与校验。

单一真值：操作闭集、范围、令牌时限、API 基址与留证规则一律来自
`config/github-gateway.json`（NFR-004 扩展点）；本模块只校验结构完整性与
闭集一致性。只读纪律是验收要求：配置若允许 `repo:write` 或允许写操作，
直接判配置错误（fail-closed）——本任务不做分支/PR/合并写操作（M7 任务 31）。
"""

import json
from typing import NoReturn

from .constants import (
    ALLOWED_SCOPES,
    DEFAULT_CONFIG_PATH,
    DEFAULT_MAX_TREE_ENTRIES,
    DEFAULT_MEMORY_LAYER,
    DEFAULT_MEMORY_SOURCE_KIND,
    DEFAULT_SAMPLE_SIZE,
    DEFAULT_TTL_SECONDS,
    FORBIDDEN_WRITE_OPERATIONS,
    MAX_TTL_SECONDS,
    READ_OPERATIONS,
    SCOPE_READ,
    SCOPE_WRITE,
)
from .errors import GithubConfigError, REASON_CONFIG_ERROR


def _fail(message, **details) -> NoReturn:
    raise GithubConfigError(REASON_CONFIG_ERROR, message, **details)


def _require_bool(value, label):
    if not isinstance(value, bool):
        _fail("%s 必须是布尔值：%r" % (label, value), **{label: value})
    return value


def _require_positive_int(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        _fail("%s 必须是正整数：%r" % (label, value), **{label: value})
    return value


class GithubCatalog:
    """已校验的 GitHub 网关配置。"""

    def __init__(
        self,
        operations=READ_OPERATIONS,
        forbidden_operations=FORBIDDEN_WRITE_OPERATIONS,
        scope_read=SCOPE_READ,
        scope_write=SCOPE_WRITE,
        allowed_scopes=ALLOWED_SCOPES,
        default_ttl_seconds=DEFAULT_TTL_SECONDS,
        max_ttl_seconds=MAX_TTL_SECONDS,
        require_fingerprint_match=True,
        base_url="https://api.github.com",
        api_version="2022-11-28",
        timeout_seconds=10,
        max_tree_entries=DEFAULT_MAX_TREE_ENTRIES,
        require_commit_sha=True,
        sample_size=DEFAULT_SAMPLE_SIZE,
        memory_layer=DEFAULT_MEMORY_LAYER,
        memory_source_kind=DEFAULT_MEMORY_SOURCE_KIND,
        source="",
        description="",
        schema_version=1,
    ):
        self.operations = tuple(operations)
        self.forbidden_operations = tuple(forbidden_operations)
        self.scope_read = scope_read
        self.scope_write = scope_write
        self.allowed_scopes = tuple(allowed_scopes)
        self.default_ttl_seconds = default_ttl_seconds
        self.max_ttl_seconds = max_ttl_seconds
        self.require_fingerprint_match = require_fingerprint_match
        self.base_url = base_url
        self.api_version = api_version
        self.timeout_seconds = timeout_seconds
        self.max_tree_entries = max_tree_entries
        self.require_commit_sha = require_commit_sha
        self.sample_size = sample_size
        self.memory_layer = memory_layer
        self.memory_source_kind = memory_source_kind
        self.source = source
        self.description = description
        self.schema_version = schema_version

    # ---- 查询 ----

    def is_read_operation(self, operation):
        return operation in self.operations

    def as_dict(self):
        return {
            "schema_version": self.schema_version,
            "source": self.source,
            "operations": list(self.operations),
            "forbidden_operations": list(self.forbidden_operations),
            "scopes": {"read": self.scope_read, "write": self.scope_write},
            "credential": {
                "allowed_scopes": list(self.allowed_scopes),
                "default_ttl_seconds": self.default_ttl_seconds,
                "max_ttl_seconds": self.max_ttl_seconds,
                "require_fingerprint_match": self.require_fingerprint_match,
            },
            "api": {
                "base_url": self.base_url,
                "api_version": self.api_version,
                "timeout_seconds": self.timeout_seconds,
                "max_tree_entries": self.max_tree_entries,
            },
            "evidence": {
                "require_commit_sha": self.require_commit_sha,
                "sample_size": self.sample_size,
                "memory_layer": self.memory_layer,
                "memory_source_kind": self.memory_source_kind,
            },
        }

    # ---- 加载 ----

    @classmethod
    def load(cls, path=None):
        path = path or DEFAULT_CONFIG_PATH
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise GithubConfigError(
                REASON_CONFIG_ERROR,
                "GitHub 网关配置不可读：%s" % exc,
                path=path,
            )
        catalog = cls.from_dict(data)
        catalog.source = path
        return catalog

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            _fail("GitHub 网关配置必须是对象")

        schema_version = data.get("schema_version", 1)
        if schema_version != 1:
            _fail("不支持的配置 schema_version：%r" % (schema_version,))

        operations = data.get("operations")
        if (
            not isinstance(operations, list)
            or sorted(operations) != sorted(READ_OPERATIONS)
        ):
            _fail(
                "operations 必须恰为只读三类：%s" % "/".join(READ_OPERATIONS),
                operations=operations,
            )

        forbidden = data.get("forbidden_operations")
        if not isinstance(forbidden, list) or any(
            item not in FORBIDDEN_WRITE_OPERATIONS for item in forbidden
        ):
            _fail(
                "forbidden_operations 必须是写操作闭集子集：%s"
                % "/".join(FORBIDDEN_WRITE_OPERATIONS),
                forbidden_operations=forbidden,
            )
        missing_forbidden = [
            item for item in FORBIDDEN_WRITE_OPERATIONS if item not in forbidden
        ]
        if missing_forbidden:
            _fail(
                "forbidden_operations 必须显式拒绝全部写操作（缺 %s）"
                % "/".join(missing_forbidden),
                missing=missing_forbidden,
            )

        scopes = data.get("scopes")
        if not isinstance(scopes, dict):
            _fail("scopes 必须是对象")
        scope_read = scopes.get("read")
        scope_write = scopes.get("write")
        if scope_read != SCOPE_READ:
            _fail("scopes.read 必须是 %s：%r" % (SCOPE_READ, scope_read))
        if scope_write != SCOPE_WRITE:
            _fail("scopes.write 必须是 %s：%r" % (SCOPE_WRITE, scope_write))

        credential = data.get("credential")
        if not isinstance(credential, dict):
            _fail("credential 必须是对象")
        allowed_scopes = credential.get("allowed_scopes", list(ALLOWED_SCOPES))
        if not isinstance(allowed_scopes, list) or not allowed_scopes:
            _fail("credential.allowed_scopes 必须为非空列表", allowed_scopes=allowed_scopes)
        if SCOPE_WRITE in allowed_scopes:
            _fail(
                "credential.allowed_scopes 不得包含 %s：本任务只读起步"
                "（M7 任务 31 才引入写操作）" % SCOPE_WRITE,
            )
        for scope in allowed_scopes:
            if scope not in ALLOWED_SCOPES:
                _fail(
                    "credential.allowed_scopes 含未声明范围：%r" % (scope,),
                    scope=scope,
                )
        if SCOPE_READ not in allowed_scopes:
            _fail("credential.allowed_scopes 必须包含 %s" % SCOPE_READ)

        default_ttl = _require_positive_int(
            credential.get("default_ttl_seconds", DEFAULT_TTL_SECONDS),
            "credential.default_ttl_seconds",
        )
        max_ttl = _require_positive_int(
            credential.get("max_ttl_seconds", MAX_TTL_SECONDS),
            "credential.max_ttl_seconds",
        )
        if default_ttl > max_ttl:
            _fail(
                "credential.default_ttl_seconds 不得大于 max_ttl_seconds",
                default_ttl_seconds=default_ttl,
                max_ttl_seconds=max_ttl,
            )
        require_fingerprint = _require_bool(
            credential.get("require_fingerprint_match", True),
            "credential.require_fingerprint_match",
        )
        if not require_fingerprint:
            _fail(
                "credential.require_fingerprint_match 必须为 true："
                "明文令牌不落库，读取时只能凭指纹核验（NFR-008）",
            )

        api = data.get("api")
        if not isinstance(api, dict):
            _fail("api 必须是对象")
        base_url = api.get("base_url")
        if not isinstance(base_url, str) or not base_url.startswith("https://"):
            _fail("api.base_url 必须是 https 地址：%r" % (base_url,))
        api_version = api.get("api_version")
        if not isinstance(api_version, str) or not api_version.strip():
            _fail("api.api_version 必须为非空字符串")
        timeout_seconds = _require_positive_int(
            api.get("timeout_seconds", 10), "api.timeout_seconds"
        )
        max_tree_entries = _require_positive_int(
            api.get("max_tree_entries", DEFAULT_MAX_TREE_ENTRIES),
            "api.max_tree_entries",
        )

        evidence = data.get("evidence")
        if not isinstance(evidence, dict):
            _fail("evidence 必须是对象")
        require_commit_sha = _require_bool(
            evidence.get("require_commit_sha", True), "evidence.require_commit_sha"
        )
        if not require_commit_sha:
            _fail(
                "evidence.require_commit_sha 必须为 true：读取留证绑定 commit sha 是"
                "验收判据（NFR-006），不存在允许留证缺 sha 的合法配置",
            )
        sample_size = _require_positive_int(
            evidence.get("sample_size", DEFAULT_SAMPLE_SIZE), "evidence.sample_size"
        )
        memory_layer = evidence.get("memory_layer", DEFAULT_MEMORY_LAYER)
        if memory_layer != DEFAULT_MEMORY_LAYER:
            _fail(
                "evidence.memory_layer 必须是 %s（读取留证并入项目记忆）"
                % DEFAULT_MEMORY_LAYER,
                memory_layer=memory_layer,
            )
        memory_source_kind = evidence.get(
            "memory_source_kind", DEFAULT_MEMORY_SOURCE_KIND
        )
        if memory_source_kind != DEFAULT_MEMORY_SOURCE_KIND:
            _fail(
                "evidence.memory_source_kind 必须是 %s" % DEFAULT_MEMORY_SOURCE_KIND,
                memory_source_kind=memory_source_kind,
            )

        return cls(
            operations=tuple(operations),
            forbidden_operations=tuple(forbidden),
            scope_read=scope_read,
            scope_write=scope_write,
            allowed_scopes=tuple(allowed_scopes),
            default_ttl_seconds=default_ttl,
            max_ttl_seconds=max_ttl,
            require_fingerprint_match=require_fingerprint,
            base_url=base_url,
            api_version=api_version,
            timeout_seconds=timeout_seconds,
            max_tree_entries=max_tree_entries,
            require_commit_sha=require_commit_sha,
            sample_size=sample_size,
            memory_layer=memory_layer,
            memory_source_kind=memory_source_kind,
            description=data.get("description", ""),
            schema_version=schema_version,
        )


__all__ = ["GithubCatalog"]