"""SOUL 文档模型：八要素结构化头部 + 自然语言正文 + 版本与修订元数据。

ADR-0003 方案 A：头部为机器可读字段（字段定义由 `config/soul-fields.json`
声明），正文承载岗位叙述；修订以版本化记录追加（NFR-006：每版本绑定
git sha + 文档版本）。
"""

import copy
import re

from ..identity.clock import utc_now
from ..identity.constants import WORKER_ID_PATTERN
from .constants import SOUL_REF_PREFIX, SOUL_SCHEMA_VERSION
from .errors import (
    REASON_INVALID_SOUL_DOCUMENT,
    REASON_INVALID_SOUL_FIELD,
    REASON_INVALID_WORKER_ID,
    REASON_SOUL_REF_MISMATCH,
    SoulError,
)


def _require_worker_id(worker_id):
    if not isinstance(worker_id, str) or not re.match(WORKER_ID_PATTERN, worker_id):
        raise SoulError(
            REASON_INVALID_WORKER_ID,
            "身份 ID 形态非法：%r" % (worker_id,),
            worker_id=worker_id,
        )
    return worker_id


def _require_text(value, label, reason=REASON_INVALID_SOUL_FIELD):
    if not isinstance(value, str) or not value.strip():
        raise SoulError(reason, "%s 必须为非空字符串" % label, field=label)
    return value


def _require_version(version):
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise SoulError(
            REASON_INVALID_SOUL_DOCUMENT,
            "版本号必须为正整数：%r" % (version,),
            version=version,
        )
    return version


def _require_schema_version(schema_version):
    """schema_version 必须为当前唯一支持的版本（未知/非整数一律拒绝）。"""
    if (
        not isinstance(schema_version, int)
        or isinstance(schema_version, bool)
        or schema_version != SOUL_SCHEMA_VERSION
    ):
        raise SoulError(
            REASON_INVALID_SOUL_DOCUMENT,
            "不支持的 SOUL schema_version：%r（当前支持 %d）"
            % (schema_version, SOUL_SCHEMA_VERSION),
            schema_version=schema_version,
        )
    return schema_version


def _validate_header(header, catalog):
    """头部字段全部经目录校验：未声明字段拒绝，必填字段缺失/类型不符拒绝。"""
    if not isinstance(header, dict):
        raise SoulError(
            REASON_INVALID_SOUL_FIELD, "header 必须为对象（结构化头部）", header=header
        )
    for name in header:
        catalog.get(name) or _raise_undeclared(name)
    for spec in catalog.fields:
        value = header.get(spec.name)
        if value is None:
            if spec.required:
                raise SoulError(
                    REASON_INVALID_SOUL_FIELD,
                    "缺少必填头部字段：%s" % spec.name,
                    field=spec.name,
                )
            continue
        catalog.validate(spec.name, value)
    return copy.deepcopy(header)


def _raise_undeclared(name):
    raise SoulError(
        REASON_INVALID_SOUL_FIELD, "字段未在 SOUL 目录声明：%r" % (name,), field=name
    )


class SoulDocument:
    """一个 Worker 的一个 SOUL 版本（不可变值对象：读回/序列化均经校验）。"""

    __slots__ = (
        "schema_version",
        "worker_id",
        "ref",
        "version",
        "header",
        "body",
        "git_sha",
        "revision_reason",
        "revision_by",
        "created_at",
    )

    def __init__(
        self,
        worker_id,
        ref,
        version,
        header,
        body,
        git_sha,
        revision_reason,
        revision_by,
        created_at,
        schema_version=SOUL_SCHEMA_VERSION,
    ):
        self.schema_version = _require_schema_version(schema_version)
        self.worker_id = worker_id
        self.ref = ref
        self.version = version
        self.header = header
        self.body = body
        self.git_sha = git_sha
        self.revision_reason = revision_reason
        self.revision_by = revision_by
        self.created_at = created_at

    # ---- 构造 ----

    @classmethod
    def create(cls, catalog, worker_id, header, body, revision_reason, revision_by, git_sha):
        """首版安装（version=1）：ref 与 worker_id 绑定，杜绝错误挂载。"""
        worker_id = _require_worker_id(worker_id)
        return cls(
            worker_id=worker_id,
            ref=SOUL_REF_PREFIX + worker_id,
            version=1,
            header=_validate_header(header, catalog),
            body=_require_text(body, "body"),
            git_sha=_require_text(git_sha, "git_sha"),
            revision_reason=_require_text(revision_reason, "revision_reason"),
            revision_by=_require_text(revision_by, "revision_by"),
            created_at=utc_now(),
        )

    @classmethod
    def revise_from(
        cls, current, catalog, header_updates, body, revision_reason, revision_by, git_sha
    ):
        """增量修订：未提供的头部字段与正文沿用当前版本，生成 version+1。"""
        merged = copy.deepcopy(current.header)
        if header_updates:
            if not isinstance(header_updates, dict):
                raise SoulError(
                    REASON_INVALID_SOUL_FIELD, "header 修订必须为对象（增量合并）"
                )
            merged.update(header_updates)
        next_body = body if body is not None else current.body
        return cls(
            worker_id=current.worker_id,
            ref=current.ref,
            version=_require_version(current.version + 1),
            header=_validate_header(merged, catalog),
            body=_require_text(next_body, "body"),
            git_sha=_require_text(git_sha, "git_sha"),
            revision_reason=_require_text(revision_reason, "revision_reason"),
            revision_by=_require_text(revision_by, "revision_by"),
            created_at=utc_now(),
        )

    @classmethod
    def from_dict(cls, data, catalog):
        """从存储结构还原一个版本；结构不自洽即拒绝（不静默兜底）。"""
        if not isinstance(data, dict):
            raise SoulError(REASON_INVALID_SOUL_DOCUMENT, "SOUL 版本结构非法（非对象）")
        worker_id = _require_worker_id(data.get("worker_id"))
        ref = data.get("ref")
        if ref != SOUL_REF_PREFIX + worker_id:
            raise SoulError(
                REASON_SOUL_REF_MISMATCH,
                "SOUL ref 与 worker_id 不一致（版本被错误挂载）：%r" % (ref,),
                ref=ref,
                worker_id=worker_id,
            )
        return cls(
            worker_id=worker_id,
            ref=ref,
            version=_require_version(data.get("version")),
            header=_validate_header(data.get("header"), catalog),
            body=_require_text(data.get("body"), "body"),
            git_sha=_require_text(data.get("git_sha"), "git_sha"),
            revision_reason=_require_text(data.get("revision_reason"), "revision_reason"),
            revision_by=_require_text(data.get("revision_by"), "revision_by"),
            created_at=_require_text(
                data.get("created_at"), "created_at", REASON_INVALID_SOUL_DOCUMENT
            ),
            schema_version=data.get("schema_version", SOUL_SCHEMA_VERSION),
        )

    def to_dict(self):
        return {
            "schema_version": self.schema_version,
            "worker_id": self.worker_id,
            "ref": self.ref,
            "version": self.version,
            "header": copy.deepcopy(self.header),
            "body": self.body,
            "git_sha": self.git_sha,
            "revision_reason": self.revision_reason,
            "revision_by": self.revision_by,
            "created_at": self.created_at,
        }
