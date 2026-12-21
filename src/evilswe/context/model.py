"""任务上下文与快照模型：结构校验、checksum 与绑定版本比对。

绑定字段（`git_sha` + `doc_version`）复用持久化构件的 NFR-006 校验口径，
避免两处漂移；checksum 对组装内容（不含 generated_at/checksum）的规范化
JSON 序列化取 sha256，快照重建时复算比对（半写/漂移即回落重新组装）。
"""

import copy
import hashlib
import json
import re

from ..persistence.errors import PersistenceError
from ..persistence.model import validate_binding
from .constants import (
    BLOCKS,
    SCHEMA_VERSION,
    SNAPSHOT_ID_PATTERN,
)
from .errors import (
    REASON_INVALID_CONTEXT,
    REASON_INVALID_TASK,
    REASON_SNAPSHOT_CORRUPT,
    ContextError,
)


def _fail(reason, message, **details):
    raise ContextError(reason, message, **details)


def validate_binding_fields(binding):
    """校验上下文基线绑定（git_sha + doc_version，复用 NFR-006 口径）。"""
    if not isinstance(binding, dict):
        _fail(REASON_INVALID_CONTEXT, "binding 必须是对象", binding=binding)
    try:
        git_sha, doc_version = validate_binding(
            binding.get("git_sha"), binding.get("doc_version")
        )
    except PersistenceError as exc:
        _fail(
            REASON_INVALID_CONTEXT,
            "上下文基线缺少有效绑定：%s" % exc.message,
            git_sha=binding.get("git_sha"),
            doc_version=binding.get("doc_version"),
        )
    return {"git_sha": git_sha, "doc_version": doc_version}


def is_stale(binding, baseline):
    """绑定版本落后于当前基线（doc_version 或 git_sha 任一不一致）。"""
    if not isinstance(binding, dict) or not isinstance(baseline, dict):
        return True
    return (
        binding.get("doc_version") != baseline.get("doc_version")
        or binding.get("git_sha") != baseline.get("git_sha")
    )


def _canonical_payload(context):
    """组装内容的可复算载荷（剔除生成时间与 checksum 自身）。"""
    payload = copy.deepcopy(context)
    payload.pop("generated_at", None)
    payload.pop("checksum", None)
    return payload


def context_checksum(context):
    encoded = json.dumps(
        _canonical_payload(context),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_task_context(context, catalog=None):
    """校验组装结果结构；返回可直接落盘的字典（不修改入参）。"""
    if not isinstance(context, dict):
        _fail(REASON_INVALID_CONTEXT, "任务上下文必须是对象")
    task_id = context.get("task_id")
    if not isinstance(task_id, str) or not task_id.strip():
        _fail(REASON_INVALID_TASK, "任务上下文缺少 task_id", task_id=task_id)
    project = context.get("project")
    if not isinstance(project, str) or not project.strip():
        _fail(REASON_INVALID_CONTEXT, "任务上下文缺少 project（项目边界）")
    blocks = context.get("blocks")
    if not isinstance(blocks, dict) or set(blocks) != set(BLOCKS):
        _fail(
            REASON_INVALID_CONTEXT,
            "上下文区块必须恰为 %s" % "/".join(BLOCKS),
            blocks=sorted(blocks) if isinstance(blocks, dict) else blocks,
        )
    for name in BLOCKS:
        if not isinstance(blocks[name], list):
            _fail(REASON_INVALID_CONTEXT, "区块 %s 必须是列表" % name)
    binding = validate_binding_fields(context.get("binding"))
    if not isinstance(context.get("obsolete"), dict):
        _fail(REASON_INVALID_CONTEXT, "上下文缺少 obsolete 清单")
    if not isinstance(context.get("stats"), dict):
        _fail(REASON_INVALID_CONTEXT, "上下文缺少 stats 统计")
    normalized = dict(context)
    normalized["schema_version"] = context.get("schema_version", SCHEMA_VERSION)
    normalized["binding"] = binding
    normalized["checksum"] = context_checksum(normalized)
    return normalized


def validate_snapshot(record, expected_task_id=None, expected_project=None):
    """校验快照记录：结构、checksum 复算、任务与项目归属一致。"""
    if not isinstance(record, dict):
        _fail(REASON_SNAPSHOT_CORRUPT, "快照非对象")
    if record.get("schema_version") != SCHEMA_VERSION:
        _fail(
            REASON_SNAPSHOT_CORRUPT,
            "快照 schema_version 非法",
            schema_version=record.get("schema_version"),
        )
    snapshot_id = record.get("snapshot_id")
    if not isinstance(snapshot_id, str) or not re.match(
        SNAPSHOT_ID_PATTERN, snapshot_id
    ):
        _fail(REASON_SNAPSHOT_CORRUPT, "快照 ID 非法", snapshot_id=snapshot_id)
    seq = record.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq <= 0:
        _fail(REASON_SNAPSHOT_CORRUPT, "快照序号非法", seq=seq)
    task_id = record.get("task_id")
    if not isinstance(task_id, str) or not task_id.strip():
        _fail(REASON_SNAPSHOT_CORRUPT, "快照缺少 task_id")
    if expected_task_id is not None and task_id != expected_task_id:
        _fail(
            REASON_SNAPSHOT_CORRUPT,
            "快照任务 ID 与请求不一致",
            task_id=task_id,
            expected=expected_task_id,
        )
    context = record.get("context")
    if not isinstance(context, dict):
        _fail(REASON_SNAPSHOT_CORRUPT, "快照缺少上下文载荷")
    if context.get("task_id") != task_id:
        _fail(REASON_SNAPSHOT_CORRUPT, "快照载荷与 task_id 不一致")
    project = record.get("project")
    if not isinstance(project, str) or not project.strip():
        _fail(REASON_SNAPSHOT_CORRUPT, "快照缺少 project")
    if expected_project is not None and project != expected_project:
        _fail(
            REASON_SNAPSHOT_CORRUPT,
            "快照项目归属与当前会话不一致（NFR-008）",
            project=project,
            expected=expected_project,
        )
    validate_binding_fields(record.get("binding"))
    checksum = record.get("checksum")
    if not isinstance(checksum, str) or checksum != context_checksum(context):
        _fail(
            REASON_SNAPSHOT_CORRUPT,
            "快照完整性校验失败（checksum 不符，半写或被篡改）",
            snapshot_id=snapshot_id,
        )
    return record


__all__ = [
    "context_checksum",
    "is_stale",
    "validate_binding_fields",
    "validate_snapshot",
    "validate_task_context",
]
