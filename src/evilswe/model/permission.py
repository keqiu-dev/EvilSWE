"""权限条目解析与默认拒绝核验（K-008 / NFR-008）。

身份 `permission` 属性条目闭集：
- `model:invoke:<model_id>` 或 `model:invoke:*`
- `project:<id>`
- `task:<id>`

核验默认拒绝：无匹配授权、空权限、范围缺失/不匹配、操作越权一律拒绝。
"""

import re

from .constants import (
    DEFAULT_OPERATION,
    MODEL_ID_PATTERN,
    SCOPE_ID_PATTERN,
)
from .errors import (
    REASON_EMPTY_PERMISSION,
    REASON_INVALID_PERMISSION,
    REASON_MODEL_NOT_AUTHORIZED,
    REASON_OPERATION_NOT_AUTHORIZED,
    REASON_PROJECT_SCOPE_DENIED,
    REASON_PROJECT_SCOPE_REQUIRED,
    REASON_TASK_SCOPE_DENIED,
    REASON_TASK_SCOPE_REQUIRED,
    ModelError,
)


def _invalid(message, **details):
    return ModelError(REASON_INVALID_PERMISSION, message, **details)


def parse_permissions(entries):
    """解析身份 permission 列表；非法条目抛 invalid_permission。"""
    if entries is None:
        return []
    if not isinstance(entries, (list, tuple)):
        raise _invalid("permission 属性必须为列表", permission=entries)

    parsed = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, str) or not entry or entry != entry.strip():
            raise _invalid(
                "第 %d 条权限条目非法：%r" % (index, entry), index=index, entry=entry
            )
        parts = entry.split(":")
        if len(parts) == 3 and parts[0] == "model":
            operation, target = parts[1], parts[2]
            if operation != DEFAULT_OPERATION:
                raise _invalid(
                    "模型权限操作非法：%r（仅支持 invoke）" % operation,
                    index=index,
                    entry=entry,
                )
            if target != "*" and not re.match(MODEL_ID_PATTERN, target):
                raise _invalid(
                    "模型权限目标非法：%r" % target, index=index, entry=entry
                )
            parsed.append(("model", operation, target))
        elif len(parts) == 2 and parts[0] == "project":
            target = parts[1]
            if not re.match(SCOPE_ID_PATTERN, target):
                raise _invalid(
                    "project 权限目标非法：%r" % target, index=index, entry=entry
                )
            parsed.append(("project", target))
        elif len(parts) == 2 and parts[0] == "task":
            target = parts[1]
            if not re.match(SCOPE_ID_PATTERN, target):
                raise _invalid(
                    "task 权限目标非法：%r" % target, index=index, entry=entry
                )
            parsed.append(("task", target))
        else:
            # 其它命名空间的通用权限（如 repo:read）不参与模型核验，但形态仍须合法
            if len(parts) == 2 and all(
                part and re.match(SCOPE_ID_PATTERN, part) for part in parts
            ):
                continue
            raise _invalid(
                "未知权限条目形态：%r" % entry, index=index, entry=entry
            )
    return parsed


class PermissionDecision:
    """一次权限核验决策（allow/deny + 稳定原因码 + 依据摘要）。"""

    __slots__ = ("allowed", "reason", "message", "required", "granted")

    def __init__(self, allowed, reason, message="", required=None, granted=None):
        self.allowed = allowed
        self.reason = reason
        self.message = message
        self.required = required or {}
        self.granted = granted or {}

    def to_dict(self):
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "message": self.message,
            "required": dict(self.required),
            "granted": dict(self.granted),
        }

    def __repr__(self):
        return "PermissionDecision(allowed=%r, reason=%r)" % (self.allowed, self.reason)


def evaluate_permissions(
    entries,
    model_id,
    operation=DEFAULT_OPERATION,
    project=None,
    task_id=None,
):
    """按默认拒绝顺序核验权限，返回 PermissionDecision（不抛核验异常）。"""
    parsed = parse_permissions(entries)
    model_targets = sorted(
        {item[2] for item in parsed if item[0] == "model"}
    )
    project_targets = sorted(
        {item[1] for item in parsed if item[0] == "project"}
    )
    task_targets = sorted({item[1] for item in parsed if item[0] == "task"})
    required = {
        "model": model_id,
        "operation": operation,
        "project": project,
        "task_id": task_id,
    }
    granted = {
        "model": model_targets,
        "project": project_targets,
        "task": task_targets,
    }

    def deny(reason, message):
        return PermissionDecision(False, reason, message, required, granted)

    if not entries:
        return deny(REASON_EMPTY_PERMISSION, "身份 permission 属性为空（默认拒绝）")
    if operation != DEFAULT_OPERATION:
        return deny(
            REASON_OPERATION_NOT_AUTHORIZED,
            "操作未授权：%r（仅支持 %s）" % (operation, DEFAULT_OPERATION),
        )
    if not any(target == "*" or target == model_id for target in model_targets):
        return deny(
            REASON_MODEL_NOT_AUTHORIZED,
            "缺少模型调用授权：model:invoke:%s" % model_id,
        )
    if project_targets:
        if project is None:
            return deny(REASON_PROJECT_SCOPE_REQUIRED, "缺少 project 范围参数")
        if project not in project_targets:
            return deny(
                REASON_PROJECT_SCOPE_DENIED,
                "project 范围未授权：%s" % project,
            )
    elif project is not None:
        return deny(
            REASON_PROJECT_SCOPE_DENIED,
            "身份未授予任何 project 范围：%s" % project,
        )
    if task_targets:
        if task_id is None:
            return deny(REASON_TASK_SCOPE_REQUIRED, "缺少 task 范围参数")
        if task_id not in task_targets:
            return deny(
                REASON_TASK_SCOPE_DENIED,
                "task 范围未授权：%s" % task_id,
            )
    elif task_id is not None:
        return deny(
            REASON_TASK_SCOPE_DENIED,
            "身份未授予任何 task 范围：%s" % task_id,
        )
    return PermissionDecision(True, "allowed", "权限核验通过", required, granted)