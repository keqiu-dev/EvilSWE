"""七态任务生命周期状态机（K-003）：规则表 + 守卫，无状态可复用。

每条合法迁移都带守卫条件；非法迁移被拒绝并返回稳定原因码。
状态机本身无状态（规则表 + 守卫），只对任务对象做校验与审计追加，
因此任务 06 的恢复流程可复用同一规则表。
"""

from ..identity.clock import utc_now
from .constants import (
    BLOCK_REASON_CODES,
    STATUS_BLOCKED,
    STATUS_COMPLETED,
    STATUS_CREATED,
    STATUS_FAILED,
    STATUS_PAUSED,
    STATUS_PENDING_CLAIM,
    STATUS_RUNNING,
    STATUSES,
    TERMINAL_STATES,
)
from .errors import (
    REASON_BLOCK_REASON_INVALID,
    REASON_BLOCKED_METADATA_MISSING,
    REASON_DEPENDENCY_NOT_READY,
    REASON_ILLEGAL_TRANSITION,
    REASON_TERMINAL_STATE,
    REASON_TASK_NOT_FOUND,
    TaskError,
)

GUARD_NONE = "none"
GUARD_DEPENDENCIES_READY = "dependencies_ready"
GUARD_BLOCKED_METADATA = "blocked_metadata"

# 合法迁移表：每条迁移绑定守卫
TASK_TRANSITION_TABLE = {
    (STATUS_CREATED, STATUS_PENDING_CLAIM): GUARD_NONE,
    (STATUS_CREATED, STATUS_FAILED): GUARD_NONE,
    # 不可恢复的创建态任务也必须能落 blocked（NFR-009：原因码 + 责任部门）
    (STATUS_CREATED, STATUS_BLOCKED): GUARD_BLOCKED_METADATA,
    (STATUS_PENDING_CLAIM, STATUS_RUNNING): GUARD_DEPENDENCIES_READY,
    (STATUS_PENDING_CLAIM, STATUS_FAILED): GUARD_NONE,
    # 待认领任务恢复失败时同样必须落 blocked（不能停在 pending_claim）
    (STATUS_PENDING_CLAIM, STATUS_BLOCKED): GUARD_BLOCKED_METADATA,
    (STATUS_RUNNING, STATUS_PAUSED): GUARD_NONE,
    (STATUS_RUNNING, STATUS_BLOCKED): GUARD_BLOCKED_METADATA,
    (STATUS_RUNNING, STATUS_COMPLETED): GUARD_NONE,
    (STATUS_RUNNING, STATUS_FAILED): GUARD_NONE,
    (STATUS_PAUSED, STATUS_RUNNING): GUARD_NONE,
    # 中断恢复最小扩展：恢复编排在暂停态遇不可恢复条件时需落 blocked（必带原因码+部门）
    (STATUS_PAUSED, STATUS_BLOCKED): GUARD_BLOCKED_METADATA,
    (STATUS_PAUSED, STATUS_FAILED): GUARD_NONE,
    (STATUS_BLOCKED, STATUS_RUNNING): GUARD_NONE,
    (STATUS_BLOCKED, STATUS_FAILED): GUARD_NONE,
}


class TaskLifecycle:
    """规则表 + 守卫校验；校验通过才落状态与审计。"""

    def __init__(self, dependency_resolver=None, transition_hook=None):
        # 可选依赖就绪解析器：callback(task) -> bool；由调度器/注册表注入
        self.dependency_resolver = dependency_resolver
        # 可选迁移钩子：callback(task, entry)；由注册表登记事件后落盘派发
        self.transition_hook = transition_hook

    # ---- 对外 ----

    def can_transition(self, task, target, context=None):
        """返回 (是否可迁移, 原因码)；不抛异常，供调用方预判。"""
        try:
            self.check(task, target, context=context)
        except TaskError as exc:
            return False, exc.reason
        return True, ""

    def check(self, task, target, context=None):
        """校验一次迁移是否合法；不合法抛 TaskError（携带原因码）。"""
        if task is None:
            raise TaskError(
                REASON_TASK_NOT_FOUND, "任务不可读：任务缺失", target=target
            )
        if target not in STATUSES:
            raise TaskError(
                REASON_ILLEGAL_TRANSITION,
                "目标状态非法：%r" % (target,),
                source=task.status,
                target=target,
            )
        if task.status not in STATUSES:
            raise TaskError(
                REASON_ILLEGAL_TRANSITION,
                "任务状态非法：%r" % (task.status,),
                source=task.status,
                target=target,
            )
        if task.status in TERMINAL_STATES:
            raise TaskError(
                REASON_TERMINAL_STATE,
                "任务已处于终态 %s，不接受迁移到 %s" % (task.status, target),
                source=task.status,
                target=target,
            )
        guard_name = TASK_TRANSITION_TABLE.get((task.status, target))
        if guard_name is None:
            raise TaskError(
                REASON_ILLEGAL_TRANSITION,
                "不允许从 %s 迁移到 %s" % (task.status, target),
                source=task.status,
                target=target,
            )
        self._run_guard(guard_name, task, target, context or {})
        return guard_name

    def apply(self, task, target, actor="kernel", reason="", context=None):
        """校验通过后迁移状态并追加审计条目，返回该条目。"""
        context = context or {}
        self.check(task, target, context=context)
        now = utc_now()
        entry = {
            "from": task.status,
            "to": target,
            "at": now,
            "actor": actor or "kernel",
            "reason": reason or "",
        }
        if target == STATUS_BLOCKED:
            code, dept = self._resolve_blocked_metadata(task, context)
            entry["reason_code"] = code
            entry["responsible_department"] = dept
            task.reason_code = code
            task.responsible_department = dept
        elif task.status == STATUS_BLOCKED and target != STATUS_BLOCKED:
            # 离开阻塞态：清当前阻塞元数据，旧值保留在历史条目中
            if task.reason_code is not None:
                entry["resolved_reason_code"] = task.reason_code
            if task.responsible_department is not None:
                entry["resolved_responsible_department"] = task.responsible_department
            task.reason_code = None
            task.responsible_department = None
        if context.get("worker_id"):
            entry["worker_id"] = context["worker_id"]
        task.status = target
        task.updated_at = now
        task.transitions.append(entry)
        if self.transition_hook is not None:
            self.transition_hook(task, entry)
        return entry

    # ---- 守卫 ----

    def _run_guard(self, guard_name, task, target, context):
        if guard_name == GUARD_NONE:
            return
        if guard_name == GUARD_DEPENDENCIES_READY:
            self._guard_dependencies_ready(task, target, context)
            return
        if guard_name == GUARD_BLOCKED_METADATA:
            self._resolve_blocked_metadata(task, context)
            return
        raise TaskError(  # pragma: no cover - 规则表与守卫实现必须同步
            REASON_ILLEGAL_TRANSITION,
            "未知守卫：%s" % guard_name,
            guard=guard_name,
        )

    def _guard_dependencies_ready(self, task, target, context):
        if not task.dependencies:
            return
        statuses = context.get("dependencies_status")
        if statuses is None and "dependencies_ready" in context:
            ready = bool(context["dependencies_ready"])
            if not ready:
                raise TaskError(
                    REASON_DEPENDENCY_NOT_READY,
                    "任务依赖尚未全部完成（dependency_not_ready）",
                    source=task.status,
                    target=target,
                    dependencies=list(task.dependencies),
                )
            return
        if statuses is None and self.dependency_resolver is not None:
            if not self.dependency_resolver(task):
                raise TaskError(
                    REASON_DEPENDENCY_NOT_READY,
                    "任务依赖尚未全部完成（dependency_not_ready）",
                    source=task.status,
                    target=target,
                    dependencies=list(task.dependencies),
                )
            return
        if not isinstance(statuses, dict):
            raise TaskError(
                REASON_DEPENDENCY_NOT_READY,
                "依赖状态不可判定，拒绝进入执行态",
                source=task.status,
                target=target,
                dependencies=list(task.dependencies),
            )
        pending = [
            dep
            for dep in task.dependencies
            if statuses.get(dep) != STATUS_COMPLETED
        ]
        if pending:
            raise TaskError(
                REASON_DEPENDENCY_NOT_READY,
                "任务依赖尚未全部 completed：%s" % ",".join(pending),
                source=task.status,
                target=target,
                dependencies=pending,
            )

    @staticmethod
    def _resolve_blocked_metadata(task, context):
        reason_code = context.get("reason_code", task.reason_code)
        department = context.get(
            "responsible_department", task.responsible_department
        )
        missing = []
        if not isinstance(reason_code, str) or not reason_code.strip():
            missing.append("reason_code")
        if not isinstance(department, str) or not department.strip():
            missing.append("responsible_department")
        if missing:
            raise TaskError(
                REASON_BLOCKED_METADATA_MISSING,
                "进入 blocked 必须同时提供 reason_code 与 responsible_department：缺 %s"
                % ",".join(missing),
                missing=missing,
                source=task.status,
                target=STATUS_BLOCKED,
            )
        reason_code = reason_code.strip()
        if reason_code not in BLOCK_REASON_CODES:
            raise TaskError(
                REASON_BLOCK_REASON_INVALID,
                "阻塞原因码不在闭集内：%r" % (reason_code,),
                reason_code=reason_code,
                source=task.status,
                target=STATUS_BLOCKED,
            )
        return reason_code, department.strip()