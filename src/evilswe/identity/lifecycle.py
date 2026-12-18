"""六态生命周期状态机（K-002）：创建、启动、暂停、恢复、退出、回收。

每条合法迁移都带守卫条件；非法迁移被拒绝并返回稳定原因码。
状态机本身无状态（规则表 + 守卫），对档案对象做校验与审计追加，
因此任务 03 的调度器、任务 06 的恢复流程可复用同一规则表。
"""

from .clock import utc_now
from .constants import (
    STATUS_CREATED,
    STATUS_EXITED,
    STATUS_PAUSED,
    STATUS_RECLAIMED,
    STATUS_RESUMED,
    STATUS_STARTED,
    STATUSES,
    TASK_IN_PROGRESS,
    TASK_PENDING_HANDOVER,
    TERMINAL_STATES,
)
from .errors import (
    REASON_ACTIVE_TASKS_PRESENT,
    REASON_HANDOVER_PENDING,
    REASON_ILLEGAL_TRANSITION,
    REASON_INCOMPLETE_PROFILE,
    REASON_PENDING_OPERATION,
    REASON_TERMINAL_STATE,
    REASON_WORKER_NOT_FOUND,
    IdentityError,
)

GUARD_COMPLETE_PROFILE = "complete_profile"
GUARD_PROFILE_READABLE = "profile_readable"
GUARD_NO_PENDING_OPERATION = "no_pending_operation"
GUARD_NO_ACTIVE_TASK = "no_active_task"
GUARD_NO_PENDING_HANDOVER = "no_pending_handover"

# 合法迁移表：8 条，每条绑定一个守卫
TRANSITION_TABLE = {
    (STATUS_CREATED, STATUS_STARTED): GUARD_COMPLETE_PROFILE,
    (STATUS_STARTED, STATUS_PAUSED): GUARD_NO_PENDING_OPERATION,
    (STATUS_PAUSED, STATUS_RESUMED): GUARD_PROFILE_READABLE,
    (STATUS_RESUMED, STATUS_PAUSED): GUARD_NO_PENDING_OPERATION,
    (STATUS_STARTED, STATUS_EXITED): GUARD_NO_ACTIVE_TASK,
    (STATUS_RESUMED, STATUS_EXITED): GUARD_NO_ACTIVE_TASK,
    (STATUS_PAUSED, STATUS_EXITED): GUARD_NO_ACTIVE_TASK,
    (STATUS_EXITED, STATUS_RECLAIMED): GUARD_NO_PENDING_HANDOVER,
}


class LifecycleMachine:
    """规则表 + 守卫校验；校验通过才落状态与审计。"""

    def __init__(self, catalog):
        self.catalog = catalog

    # ---- 对外 ----

    def can_transition(self, profile, target):
        """返回 (是否可迁移, 原因码)；不抛异常，供调用方预判。"""
        try:
            self.check(profile, target)
        except IdentityError as exc:
            return False, exc.reason
        return True, ""

    def check(self, profile, target):
        """校验一次迁移是否合法；不合法抛 IdentityError（携带原因码）。"""
        if profile is None:
            raise IdentityError(
                REASON_WORKER_NOT_FOUND, "身份档案不可读：档案缺失", target=target
            )
        if target not in STATUSES:
            raise IdentityError(
                REASON_ILLEGAL_TRANSITION,
                "目标状态非法：%r" % (target,),
                source=profile.status,
                target=target,
            )
        if profile.status not in STATUSES:
            raise IdentityError(
                REASON_ILLEGAL_TRANSITION,
                "档案状态非法：%r" % (profile.status,),
                source=profile.status,
                target=target,
            )
        # 终态：回收之后任何迁移都拒绝
        if profile.status in TERMINAL_STATES:
            raise IdentityError(
                REASON_TERMINAL_STATE,
                "身份已回收（终态），不接受迁移到 %s" % target,
                source=profile.status,
                target=target,
            )

        guard_name = TRANSITION_TABLE.get((profile.status, target))
        if guard_name is None:
            raise IdentityError(
                REASON_ILLEGAL_TRANSITION,
                "不允许从 %s 迁移到 %s" % (profile.status, target),
                source=profile.status,
                target=target,
            )
        self._run_guard(guard_name, profile, target)
        return guard_name

    def apply(self, profile, target, actor="kernel", reason=""):
        """校验通过后迁移状态并追加审计条目，返回该条目。"""
        self.check(profile, target)
        entry = {
            "from": profile.status,
            "to": target,
            "at": utc_now(),
            "actor": actor,
            "reason": reason,
        }
        profile.status = target
        profile.updated_at = entry["at"]
        profile.transitions.append(entry)
        return entry

    # ---- 守卫 ----

    def _run_guard(self, guard_name, profile, target):
        if guard_name == GUARD_COMPLETE_PROFILE:
            self._guard_complete_profile(profile, target)
        elif guard_name == GUARD_PROFILE_READABLE:
            self._guard_profile_readable(profile, target)
        elif guard_name == GUARD_NO_PENDING_OPERATION:
            self._guard_no_pending_operation(profile, target)
        elif guard_name == GUARD_NO_ACTIVE_TASK:
            self._guard_no_active_task(profile, target)
        elif guard_name == GUARD_NO_PENDING_HANDOVER:
            self._guard_no_pending_handover(profile, target)
        else:  # pragma: no cover - 规则表与守卫实现必须同步
            raise IdentityError(
                REASON_ILLEGAL_TRANSITION, "未知守卫：%s" % guard_name, guard=guard_name
            )

    def _guard_complete_profile(self, profile, target):
        missing = profile.missing_required(self.catalog)
        if missing:
            raise IdentityError(
                REASON_INCOMPLETE_PROFILE,
                "身份档案缺少必填属性：%s" % ",".join(missing),
                source=profile.status,
                target=target,
                missing=missing,
            )

    def _guard_profile_readable(self, profile, target):
        """恢复守卫（FR-3.2「身份档案可读」/ plan §5.1 失败码 `worker_not_found`）。

        档案存在性与可解析性由注册表读取路径保证（缺失即 `worker_not_found`，
        解析失败为 `store_error`）；此处再校验读回的档案自身可辨识（唯一标识与
        属性表可用），防止把结构残缺的对象当成可恢复身份。
        注意：这里**不**校验属性齐备——齐备性只在 `created → started` 强制。
        """
        worker_id = getattr(profile, "worker_id", None)
        attributes = getattr(profile, "attributes", None)
        if not isinstance(worker_id, str) or not worker_id or not isinstance(attributes, dict):
            raise IdentityError(
                REASON_WORKER_NOT_FOUND,
                "身份档案不可读（唯一标识或属性表缺失）",
                source=getattr(profile, "status", None),
                target=target,
                worker_id=worker_id,
            )

    def _guard_no_pending_operation(self, profile, target):
        if profile.pending_operations:
            raise IdentityError(
                REASON_PENDING_OPERATION,
                "存在未完成的外部操作：%s"
                % ",".join(str(op) for op in profile.pending_operations),
                source=profile.status,
                target=target,
                operations=[str(op) for op in profile.pending_operations],
            )

    @staticmethod
    def _task_ids_with_status(profile, status):
        return [
            str(entry.get("task_id") or "<unknown>")
            for entry in profile.task_index
            if entry.get("status") == status
        ]

    def _guard_no_active_task(self, profile, target):
        active = self._task_ids_with_status(profile, TASK_IN_PROGRESS)
        if active:
            raise IdentityError(
                REASON_ACTIVE_TASKS_PRESENT,
                "存在进行中的任务：%s" % ",".join(active),
                source=profile.status,
                target=target,
                tasks=active,
            )

    def _guard_no_pending_handover(self, profile, target):
        pending = self._task_ids_with_status(profile, TASK_PENDING_HANDOVER)
        if pending:
            raise IdentityError(
                REASON_HANDOVER_PENDING,
                "存在待交接任务：%s" % ",".join(pending),
                source=profile.status,
                target=target,
                tasks=pending,
            )