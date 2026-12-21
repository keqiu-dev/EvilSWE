"""绑定与读取的权限核验：复用 `model/permission.py` 的形态解析与默认拒绝口径。

身份 `permission` 属性中的 `repo:read` 条目是通用命名空间权限（不参与模型核验），
本模块按同一「默认拒绝」纪律核验：无条目、无 `repo:read`、操作不是只读、
未装配权限通道一律拒绝（fail-closed）。返回 `PermissionDecision`，与模型调用
通道的决策结构一致（NFR-003 可解释）。
"""

from ..model.errors import ModelError
from ..model.permission import PermissionDecision, parse_permissions
from .constants import READ_OPERATIONS, SCOPE_READ
from .errors import (
    REASON_EMPTY_PERMISSION,
    REASON_INVALID_REQUEST,
    REASON_PERMISSION_DENIED,
    REASON_WRITE_FORBIDDEN,
)


def check_repo_permission(entries, repo_key, operation):
    """核验某 Worker 对某绑定仓的读取授权；不抛核验异常，只返回决策。"""
    required = {"repo": repo_key, "operation": operation, "scope": SCOPE_READ}

    def deny(reason, message, granted=None):
        return PermissionDecision(False, reason, message, required, granted or {})

    if operation not in READ_OPERATIONS:
        return deny(
            REASON_WRITE_FORBIDDEN,
            "只读网关拒绝该操作（分支/PR/合并写操作归 M7 任务 31）：%r" % (operation,),
        )
    if not isinstance(repo_key, str) or not repo_key.strip():
        return deny(REASON_INVALID_REQUEST, "权限核验缺少目标仓：%r" % (repo_key,))
    try:
        parse_permissions(entries)
    except ModelError as exc:
        return deny(
            REASON_PERMISSION_DENIED,
            "身份权限条目非法，按默认拒绝处理：%s" % exc.message,
        )
    if not entries:
        return deny(REASON_EMPTY_PERMISSION, "身份 permission 属性为空（默认拒绝）")
    granted = sorted(
        {entry for entry in entries if isinstance(entry, str) and entry == SCOPE_READ}
    )
    if SCOPE_READ not in entries:
        return deny(
            REASON_PERMISSION_DENIED,
            "缺少 %s 授权，拒绝访问绑定仓 %s" % (SCOPE_READ, repo_key),
            {"scopes": granted},
        )
    return PermissionDecision(
        True,
        "allowed",
        "权限核验通过（%s）" % SCOPE_READ,
        required,
        {"scopes": granted},
    )


__all__ = ["check_repo_permission"]