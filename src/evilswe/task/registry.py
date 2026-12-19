"""任务注册表：任务生命周期 API 的统一门面（K-003/K-004）。

内核进程内的单例门面；任务状态读写经 store seam（本任务为内存实现，任务 05
替换为落盘实现），调度准入由 scheduler 记账，认领/分派复用
`IdentityRegistry` 只读校验（身份存在且 started/resumed）。
"""

import copy
import functools
import os
import re
import time

from ..identity.clock import utc_now
from ..identity.constants import (
    STATUS_RESUMED,
    STATUS_STARTED,
    WORKER_ID_PATTERN,
)
from ..identity.errors import IdentityError
from .constants import (
    MAX_PLATFORM_OBJECTS,
    MAX_PROJECT_RUNNING,
    STATUS_BLOCKED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_PAUSED,
    STATUS_PENDING_CLAIM,
    STATUS_RUNNING,
    STATUSES,
)
from .errors import (
    REASON_ARTIFACT_UNBOUND,
    REASON_DEPENDENCY_CYCLE,
    REASON_DEPENDENCY_NOT_FOUND,
    REASON_DUPLICATE_COMPLETION,
    REASON_DUPLICATE_TASK,
    REASON_IDENTITY_NOT_ACTIVE,
    REASON_ILLEGAL_TRANSITION,
    REASON_INVALID_TASK,
    REASON_INVALID_WORKER_ID,
    REASON_PLATFORM_CAPACITY,
    REASON_PROJECT_CAPACITY,
    REASON_TASK_NOT_FOUND,
    REASON_TERMINAL_STATE,
    REASON_WORKER_MISMATCH,
    REASON_WORKER_NOT_FOUND,
    TaskError,
)
from .lifecycle import TaskLifecycle
from .model import Task, normalize_artifact_refs
from .scheduler import TaskScheduler
from .store import InMemoryTaskStore

_ACTIVE_IDENTITY_STATUSES = (STATUS_STARTED, STATUS_RESUMED)


def _discard_pending_events_on_error(method):
    """apply→_save 区间异常安全：异常时清空未随落盘提交的待派发事件。"""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except BaseException:
            self._pending_events = []
            raise

    return wrapper


class TaskRegistry:
    """任务生命周期门面。一个实例对应内核的一次运行（kernel 进程）。"""

    def __init__(
        self,
        store=None,
        identity_registry=None,
        scheduler=None,
        max_project_running=MAX_PROJECT_RUNNING,
        max_platform_objects=MAX_PLATFORM_OBJECTS,
        root=None,
        event_hook=None,
        completion_validator=None,
    ):
        self.store = store if store is not None else InMemoryTaskStore()
        self.root = root
        self.identity_registry = identity_registry
        self.event_hook = event_hook
        self.completion_validator = completion_validator
        self._pending_events = []
        # 事件钩子失败记录（显式上报，不阻断已落盘状态与后续派发）
        self.event_hook_errors = []
        self.scheduler = scheduler or TaskScheduler(
            max_project_running=max_project_running,
            max_platform_objects=max_platform_objects,
            store=self.store,
        )
        if getattr(self.scheduler, "store", None) is None:
            self.scheduler.attach_store(self.store)
        self._machine = TaskLifecycle(
            dependency_resolver=self._dependencies_ready,
            transition_hook=self._record_transition_event,
        )
        self.kernel_pid = os.getpid()
        self.kernel_started_at = utc_now()
        self._monotonic_start = time.monotonic()

    @classmethod
    def bootstrap(
        cls,
        root=None,
        identity_registry=None,
        store=None,
        event_hook=None,
        completion_validator=None,
    ):
        """装配注册表；`root` 为内核装配根，登记在 `registry.root` 上。

        未注入 `store` 时使用内存 store；持久化场景注入落盘 store 与可选
        `event_hook` / `completion_validator`（鸭子类型回调），本模块不静态
        依赖 persistence。
        """
        return cls(
            store=store if store is not None else InMemoryTaskStore(),
            identity_registry=identity_registry,
            root=root,
            event_hook=event_hook,
            completion_validator=completion_validator,
        )

    def uptime_seconds(self):
        return round(time.monotonic() - self._monotonic_start, 3)

    # ---- 内部工具 ----

    def _load(self, task_id):
        data = self.store.load(task_id)
        if data is None:
            raise TaskError(
                REASON_TASK_NOT_FOUND, "任务不存在：%s" % task_id, task_id=task_id
            )
        return Task.from_dict(data)

    def _record_transition_event(self, task, entry):
        """状态机迁移回调：先登记，待 `_save` 落盘成功后派发事件钩子。

        快照**不在钩子内固化**：迁移钩子在 `apply()` 内触发，而 `complete` /
        `_report_blocked` 等调用方在 `apply()` 之后才追加本次产物引用与报告。
        若在此处 `task.to_dict()`，事件钩子（检查点写入）拿到的是缺少本次新增
        `artifact_refs` 的旧快照，`recover()` 用该检查点覆盖任务库会丢已持久化
        产物（NFR-006）。改由 `_save` 在落盘前统一取最终任务状态。
        """
        self._pending_events.append(("transition", task, copy.deepcopy(entry)))

    def _save(self, task):
        pending = self._pending_events
        self._pending_events = []
        try:
            self.store.save(task.to_dict())
        except Exception:
            # 落盘失败不派发未提交的迁移事件，避免事件与任务状态分叉
            raise
        self._dispatch_events(self._event_snapshots(pending))
        return task

    @staticmethod
    def _event_snapshots(pending):
        """事件快照取落盘前的最终任务状态（钩子登记的 Task 引用在此序列化）。"""
        snapshots = []
        for event_type, task_state, payload in pending:
            if isinstance(task_state, Task):
                task_state = task_state.to_dict()
            snapshots.append((event_type, task_state, payload))
        return snapshots

    def _dispatch_events(self, pending):
        """落盘成功后逐个派发事件；单个钩子异常隔离并上报，不阻断后续派发。"""
        if self.event_hook is None or not pending:
            return
        for event_type, task_dict, payload in pending:
            try:
                self.event_hook(event_type, task_dict, copy.deepcopy(payload))
            except Exception as exc:
                self.event_hook_errors.append(
                    {
                        "event_type": event_type,
                        "task_id": (task_dict or {}).get("task_id"),
                        "error": "%s: %s" % (type(exc).__name__, exc),
                    }
                )

    def _require_worker_id(self, worker_id):
        if not isinstance(worker_id, str) or not re.match(WORKER_ID_PATTERN, worker_id):
            raise TaskError(
                REASON_INVALID_WORKER_ID,
                "身份 ID 形态非法：%r" % (worker_id,),
                worker_id=worker_id,
            )
        return worker_id

    def _require_active_worker(self, worker_id):
        worker_id = self._require_worker_id(worker_id)
        if self.identity_registry is None:
            raise TaskError(
                REASON_WORKER_NOT_FOUND,
                "身份注册表未装配，无法校验认领身份：%s" % worker_id,
                worker_id=worker_id,
            )
        try:
            profile = self.identity_registry.get(worker_id)
        except IdentityError:
            raise TaskError(
                REASON_WORKER_NOT_FOUND,
                "身份不存在：%s" % worker_id,
                worker_id=worker_id,
            )
        if profile.status not in _ACTIVE_IDENTITY_STATUSES:
            raise TaskError(
                REASON_IDENTITY_NOT_ACTIVE,
                "身份状态不可认领任务（需 started/resumed，实为 %s）：%s"
                % (profile.status, worker_id),
                worker_id=worker_id,
                status=profile.status,
            )
        return profile

    def _dependencies_ready(self, task):
        """依赖就绪解析：全部依赖处于 completed（切片 2 完整接入）。"""
        for dep_id in task.dependencies:
            data = self.store.load(dep_id)
            if data is None or data.get("status") != STATUS_COMPLETED:
                return False
        return True

    def _dependency_statuses(self, task):
        statuses = {}
        for dep_id in task.dependencies:
            data = self.store.load(dep_id)
            statuses[dep_id] = data.get("status") if data else None
        return statuses

    def _depends_transitively_on(self, start_id, target_id):
        """沿依赖边 DFS：判断 start_id 是否已（传递）依赖 target_id。"""
        stack = [start_id]
        seen = set()
        while stack:
            current = stack.pop()
            if current == target_id:
                return True
            if current in seen:
                continue
            seen.add(current)
            data = self.store.load(current)
            if data is None:
                continue
            for dep_id in data.get("dependencies") or []:
                if dep_id == target_id:
                    return True
                stack.append(dep_id)
        return False

    # ---- 创建与依赖 ----

    @_discard_pending_events_on_error
    def create(
        self,
        title=None,
        project=None,
        initiator=None,
        project_id=None,
        created_by=None,
        dependencies=None,
        priority=0,
        description="",
        artifact_refs=None,
        task_id=None,
        actor="kernel",
    ):
        project = project if project is not None else project_id
        initiator = initiator if initiator is not None else created_by
        if task_id is not None and self.store.exists(task_id):
            raise TaskError(
                REASON_DUPLICATE_TASK, "任务已存在：%s" % task_id, task_id=task_id
            )
        task = Task.create(
            title=title,
            project=project,
            initiator=initiator,
            dependencies=dependencies,
            priority=priority,
            description=description,
            artifact_refs=artifact_refs,
            task_id=task_id,
            actor=actor,
        )
        for dep_id in task.dependencies:
            if not self.store.exists(dep_id):
                raise TaskError(
                    REASON_DEPENDENCY_NOT_FOUND,
                    "依赖任务不存在：%s" % dep_id,
                    task_id=task.task_id,
                    dependency=dep_id,
                )
            if self._depends_transitively_on(dep_id, task.task_id):
                raise TaskError(
                    REASON_DEPENDENCY_CYCLE,
                    "依赖关系成环：%s -> %s" % (task.task_id, dep_id),
                    task_id=task.task_id,
                    dependency=dep_id,
                )
        self._pending_events.append(
            ("created", task.to_dict(), {"actor": actor or "kernel", "reason": "created"})
        )
        self._save(task)
        return task

    @_discard_pending_events_on_error
    def add_dependency(self, task_id, dependency_id, actor="kernel"):
        task = self._load(task_id)
        if task.status in (STATUS_COMPLETED, STATUS_FAILED):
            raise TaskError(
                REASON_TERMINAL_STATE,
                "任务已处于终态，不能追加依赖",
                task_id=task_id,
                status=task.status,
            )
        if dependency_id == task_id:
            raise TaskError(
                REASON_DEPENDENCY_CYCLE,
                "任务不能依赖自身：%s" % task_id,
                task_id=task_id,
                dependency=dependency_id,
            )
        if not self.store.exists(dependency_id):
            raise TaskError(
                REASON_DEPENDENCY_NOT_FOUND,
                "依赖任务不存在：%s" % dependency_id,
                task_id=task_id,
                dependency=dependency_id,
            )
        if self._depends_transitively_on(dependency_id, task_id):
            raise TaskError(
                REASON_DEPENDENCY_CYCLE,
                "追加依赖将成环：%s -> %s" % (task_id, dependency_id),
                task_id=task_id,
                dependency=dependency_id,
            )
        if dependency_id not in task.dependencies:
            task.dependencies.append(dependency_id)
        task.updated_at = utc_now()
        self._save(task)
        return task

    def dependencies_of(self, task_id):
        return list(self._load(task_id).dependencies)

    # ---- 发布 / 认领 / 分派 ----

    @_discard_pending_events_on_error
    def publish(self, task_id, actor="kernel"):
        start = time.perf_counter()
        task = self._load(task_id)
        self._machine.apply(task, STATUS_PENDING_CLAIM, actor=actor, reason="published")
        # 准入判定只为记账与背压（平台满 → overflow 排队，任务仍落库不丢弃）
        # 账本与状态同事务：落盘失败时账本回滚，不留「账本已准入/运行」分叉
        with self.scheduler.ledger_transaction():
            self.scheduler.admit(task, request_run=False)
            self._save(task)
        self.scheduler.record_step(time.perf_counter() - start)
        return task

    @_discard_pending_events_on_error
    def claim(self, task_id, worker_id, actor=None, reason="claimed"):
        task = self._load(task_id)
        self._require_active_worker(worker_id)
        return self._start_task(
            task,
            worker_id=worker_id,
            actor=actor or worker_id,
            reason=reason,
        )

    @_discard_pending_events_on_error
    def assign(self, task_id, worker_id, actor="kernel", reason="assigned"):
        task = self._load(task_id)
        self._require_active_worker(worker_id)
        return self._start_task(
            task, worker_id=worker_id, actor=actor, reason=reason
        )

    def _start_task(self, task, worker_id, actor, reason):
        start = time.perf_counter()
        try:
            # 已认领（含因容量上限排队）的任务不允许被第二个 Worker 覆盖执行方
            if (
                task.status == STATUS_PENDING_CLAIM
                and task.assignee is not None
                and task.assignee != worker_id
            ):
                raise TaskError(
                    REASON_WORKER_MISMATCH,
                    "任务已被其他 Worker 认领，不能重复认领：%s" % task.task_id,
                    task_id=task.task_id,
                    assignee=task.assignee,
                    worker_id=worker_id,
                )
            # 先校验状态与依赖（paused→completed 等非法迁移由状态机拒绝）
            context = {
                "worker_id": worker_id,
                "dependencies_status": self._dependency_statuses(task),
            }
            self._machine.check(task, STATUS_RUNNING, context=context)
            with self.scheduler.ledger_transaction():
                decision = self.scheduler.admit(task, request_run=True)
                task.assignee = worker_id
                if decision.get("queued"):
                    self._save(task)
                    return task
                self._machine.apply(
                    task, STATUS_RUNNING, actor=actor, reason=reason, context=context
                )
                self.scheduler.mark_running(task)
                self._save(task)
                return task
        finally:
            self.scheduler.record_step(time.perf_counter() - start)

    # ---- 状态上报 ----

    @_discard_pending_events_on_error
    def report_status(
        self,
        task_id,
        worker_id,
        status=None,
        progress=None,
        detail="",
        artifact_refs=None,
        reason_code=None,
        responsible_department=None,
        actor=None,
    ):
        task = self._load(task_id)
        self._require_active_worker(worker_id)
        if task.assignee is not None and task.assignee != worker_id:
            raise TaskError(
                REASON_WORKER_MISMATCH,
                "状态上报 Worker 与任务执行方不一致",
                task_id=task_id,
                assignee=task.assignee,
                worker_id=worker_id,
            )
        if status == STATUS_COMPLETED:
            return self.complete(
                task_id,
                worker_id=worker_id,
                artifact_refs=artifact_refs,
                actor=actor or worker_id,
            )
        if status == STATUS_FAILED:
            return self.fail(
                task_id,
                reason=detail or reason_code or "failed",
                worker_id=worker_id,
                actor=actor or worker_id,
            )
        if status == STATUS_PAUSED:
            return self.pause(task_id, actor=actor or worker_id)
        if status == STATUS_BLOCKED:
            return self._report_blocked(
                task,
                worker_id,
                progress=progress,
                detail=detail,
                artifact_refs=artifact_refs,
                reason_code=reason_code,
                responsible_department=responsible_department,
                actor=actor or worker_id,
            )
        if status is None or status == STATUS_RUNNING:
            reported_status = status
            if status == STATUS_RUNNING and task.status in (STATUS_PAUSED, STATUS_BLOCKED):
                self.resume(task_id, actor=actor or worker_id)
                task = self._load(task_id)
            elif status == STATUS_RUNNING and task.status == STATUS_PENDING_CLAIM:
                # 待认领（含容量排队）上报 running = 认领并进入运行：
                # 真迁移 + 真占槽；容量仍不足时保持排队，且不落 running 上报
                task = self._start_task(
                    task,
                    worker_id=worker_id,
                    actor=actor or worker_id,
                    reason="reported_running",
                )
                if task.status != STATUS_RUNNING:
                    reported_status = task.status
            elif status == STATUS_RUNNING and task.status != STATUS_RUNNING:
                self._machine.check(task, STATUS_RUNNING)
            elif status is None and task.status in (STATUS_COMPLETED, STATUS_FAILED):
                raise TaskError(
                    REASON_TERMINAL_STATE,
                    "任务处于终态，不接受状态上报",
                    task_id=task_id,
                    status=task.status,
                )
            added_refs = normalize_artifact_refs(artifact_refs)
            now = utc_now()
            if added_refs:
                task.artifact_refs.extend(copy.deepcopy(added_refs))
            if progress is not None:
                task.progress = copy.deepcopy(progress)
            task.reports.append(
                {
                    "at": now,
                    "worker_id": worker_id,
                    "status": reported_status,
                    "progress": copy.deepcopy(progress),
                    "detail": detail,
                    "artifact_refs": copy.deepcopy(added_refs),
                }
            )
            task.updated_at = now
            self._save(task)
            return task
        raise TaskError(
            REASON_ILLEGAL_TRANSITION,
            "不支持的状态上报目标：%r" % (status,),
            source=task.status,
            target=status,
        )

    @_discard_pending_events_on_error
    def block(
        self,
        task_id,
        reason_code=None,
        responsible_department=None,
        worker_id=None,
        actor=None,
        detail="",
        progress=None,
        artifact_refs=None,
        kernel_actor=False,
    ):
        """把任务置为 blocked（NFR-009：必带原因码与责任部门）。

        `kernel_actor=True` 是内核侧阻塞 seam：不解析执行方、不校验执行方身份
        活跃性，直接以内核身份落 blocked。供中断恢复编排在「执行方身份不可用」
        等场景使用（此时 Worker 身份已不可认领，但仍必须把任务标记为阻塞态
        并带原因码与责任部门，任务不丢）。默认行为不变。
        """
        task = self._load(task_id)
        if kernel_actor:
            return self._report_blocked(
                task,
                None,
                progress=progress,
                detail=detail,
                artifact_refs=artifact_refs,
                reason_code=reason_code,
                responsible_department=responsible_department,
                actor=actor or "kernel",
            )
        if worker_id is None and task.assignee is not None:
            worker_id = task.assignee
        if worker_id is not None:
            return self.report_status(
                task_id,
                worker_id,
                status=STATUS_BLOCKED,
                progress=progress,
                detail=detail,
                artifact_refs=artifact_refs,
                reason_code=reason_code,
                responsible_department=responsible_department,
                actor=actor or worker_id,
            )
        return self._report_blocked(
            task,
            None,
            progress=progress,
            detail=detail,
            artifact_refs=artifact_refs,
            reason_code=reason_code,
            responsible_department=responsible_department,
            actor=actor or "kernel",
        )

    def _report_blocked(
        self,
        task,
        worker_id,
        progress=None,
        detail="",
        artifact_refs=None,
        reason_code=None,
        responsible_department=None,
        actor=None,
    ):
        # 阻塞态完整语义在切片 3 实现；先复用状态机守卫
        context = {
            "worker_id": worker_id,
            "reason_code": reason_code,
            "responsible_department": responsible_department,
        }
        self._machine.check(task, STATUS_BLOCKED, context=context)
        entry = self._machine.apply(
            task,
            STATUS_BLOCKED,
            actor=actor or worker_id,
            reason=detail or "blocked",
            context=context,
        )
        added_refs = normalize_artifact_refs(artifact_refs)
        if added_refs:
            task.artifact_refs.extend(copy.deepcopy(added_refs))
        if progress is not None:
            task.progress = copy.deepcopy(progress)
        task.reports.append(
            {
                "at": entry["at"],
                "worker_id": worker_id,
                "status": STATUS_BLOCKED,
                "progress": copy.deepcopy(progress),
                "detail": detail,
                "artifact_refs": copy.deepcopy(added_refs),
                "reason_code": reason_code,
                "responsible_department": responsible_department,
            }
        )
        with self.scheduler.ledger_transaction():
            self.scheduler.release_running_slot(task, STATUS_BLOCKED)
            self._save(task)
        self._promote_queued()
        return task

    # ---- 完成 / 失败 / 暂停 / 恢复 ----

    def _require_assignee_matches(self, task, worker_id):
        """执行方校验：非 assignee 的 Worker 不能完成/失败他人的任务。"""
        if worker_id is None:
            return
        if task.assignee is not None and task.assignee != worker_id:
            raise TaskError(
                REASON_WORKER_MISMATCH,
                "任务执行方与回报 Worker 不一致：%s" % task.task_id,
                task_id=task.task_id,
                assignee=task.assignee,
                worker_id=worker_id,
            )

    @_discard_pending_events_on_error
    def complete(
        self,
        task_id,
        worker_id=None,
        artifact_refs=None,
        actor=None,
        reason="completed",
    ):
        task = self._load(task_id)
        if task.status == STATUS_COMPLETED:
            raise TaskError(
                REASON_DUPLICATE_COMPLETION,
                "任务已完成，拒绝重复完成回报：%s" % task_id,
                task_id=task_id,
            )
        if task.status in (STATUS_COMPLETED, STATUS_FAILED):
            raise TaskError(
                REASON_TERMINAL_STATE,
                "任务已处于终态 %s" % task.status,
                task_id=task_id,
                source=task.status,
                target=STATUS_COMPLETED,
            )
        if worker_id is not None:
            self._require_worker_id(worker_id)
        self._require_assignee_matches(task, worker_id)
        added_refs = normalize_artifact_refs(artifact_refs)
        if self.completion_validator is not None:
            candidate_refs = copy.deepcopy(task.artifact_refs) + copy.deepcopy(
                added_refs
            )
            candidate_task = task.to_dict()
            candidate_task["artifact_refs"] = copy.deepcopy(candidate_refs)
            try:
                self.completion_validator(candidate_task, copy.deepcopy(candidate_refs))
            except TaskError:
                raise
            except Exception as exc:
                # task 模块统一异常契约：门禁拒绝包装为 TaskError（reason 稳定）
                extra = {"cause": getattr(exc, "reason", None)}
                evidence = getattr(exc, "details", None)
                if isinstance(evidence, dict):
                    extra.update(
                        {
                            key: value
                            for key, value in evidence.items()
                            if key not in ("cause", "reason")
                        }
                    )
                raise TaskError(
                    REASON_ARTIFACT_UNBOUND,
                    "完成态产物绑定门禁拒绝：%s"
                    % (getattr(exc, "message", None) or exc),
                    **extra,
                ) from exc
        context = {"worker_id": worker_id} if worker_id else {}
        # 先追加本次产物引用再迁移：迁移事件/检查点快照取的是此时的任务状态，
        # 放到 apply 之后会把本次新增 artifact_refs 漏在该事件之外（NFR-006）。
        if added_refs:
            task.artifact_refs.extend(copy.deepcopy(added_refs))
        self._machine.apply(
            task,
            STATUS_COMPLETED,
            actor=actor or worker_id or "kernel",
            reason=reason,
            context=context,
        )
        with self.scheduler.ledger_transaction():
            self.scheduler.release(task.task_id)
            self._save(task)
        self._promote_queued()
        return task

    @_discard_pending_events_on_error
    def fail(self, task_id, reason="failed", worker_id=None, actor=None):
        task = self._load(task_id)
        if task.status in (STATUS_COMPLETED, STATUS_FAILED):
            raise TaskError(
                REASON_TERMINAL_STATE,
                "任务已处于终态 %s，拒绝再次失败回报" % task.status,
                task_id=task_id,
                source=task.status,
                target=STATUS_FAILED,
            )
        if worker_id is not None:
            self._require_worker_id(worker_id)
        self._require_assignee_matches(task, worker_id)
        context = {"worker_id": worker_id} if worker_id else {}
        self._machine.apply(
            task,
            STATUS_FAILED,
            actor=actor or worker_id or "kernel",
            reason=reason,
            context=context,
        )
        with self.scheduler.ledger_transaction():
            self.scheduler.release(task.task_id)
            self._save(task)
        self._promote_queued()
        return task

    @_discard_pending_events_on_error
    def pause(self, task_id, actor="kernel", reason="paused"):
        task = self._load(task_id)
        context = {}
        self._machine.apply(task, STATUS_PAUSED, actor=actor, reason=reason, context=context)
        with self.scheduler.ledger_transaction():
            self.scheduler.release_running_slot(task, STATUS_PAUSED)
            self._save(task)
        self._promote_queued()
        return task

    @_discard_pending_events_on_error
    def resume(self, task_id, actor="kernel", reason="resumed"):
        start = time.perf_counter()
        try:
            task = self._load(task_id)
            self._machine.check(task, STATUS_RUNNING)
            # 先只读预检平台与项目容量，全部通过后才提交账本与状态，避免账本/状态分叉
            if not self.scheduler.can_admit_object(task):
                # 账本外对象（跨实例恢复）同样受平台 ≤32 对象约束，不静默越限
                self.scheduler.record_backpressure(
                    task, scope="platform", reason=REASON_PLATFORM_CAPACITY
                )
                raise TaskError(
                    REASON_PLATFORM_CAPACITY,
                    "平台任务对象容量已达上限，无法恢复任务：%s" % task_id,
                    task_id=task_id,
                    project=task.project,
                )
            if not self.scheduler.can_acquire_project_slot(task.project):
                self.scheduler.record_backpressure(
                    task, scope="project", reason=REASON_PROJECT_CAPACITY
                )
                raise TaskError(
                    REASON_PROJECT_CAPACITY,
                    "项目运行并发已达上限，无法恢复任务：%s" % task.project,
                    task_id=task_id,
                    project=task.project,
                )
            context = {}
            if task.assignee:
                context["worker_id"] = task.assignee
            self._machine.apply(
                task, STATUS_RUNNING, actor=actor, reason=reason, context=context
            )
            with self.scheduler.ledger_transaction():
                if not self.scheduler.admit_object(task):
                    raise TaskError(
                        REASON_PLATFORM_CAPACITY,
                        "平台任务对象容量已达上限，无法恢复任务：%s" % task_id,
                        task_id=task_id,
                        project=task.project,
                    )
                self.scheduler.acquire_running_slot(task)
                self._save(task)
            return task
        finally:
            self.scheduler.record_step(time.perf_counter() - start)

    def _promote_queued(self):
        """容量释放后提升排队任务（切片 2 接入调度器账本）。

        提交账本前先复验依赖就绪与状态机可迁移；未就绪任务保留在运行队列，
        不阻断释放槽位的调用方（complete/fail/pause/block）。若提交后状态迁移
        意外失败，回滚账本条目，保持账本与 store 状态一致。
        """
        contexts = {}

        def _is_promotable(task_id):
            try:
                task = self._load(task_id)
            except TaskError:
                return False
            if task.status != STATUS_PENDING_CLAIM:
                return False
            context = {"worker_id": task.assignee} if task.assignee else {}
            if task.dependencies:
                context["dependencies_status"] = self._dependency_statuses(task)
            ok, _reason = self._machine.can_transition(
                task, STATUS_RUNNING, context=context
            )
            if ok:
                contexts[task_id] = context
            return ok

        promoted = self.scheduler.promote_available(is_promotable=_is_promotable)
        for task_id in promoted:
            try:
                task = self._load(task_id)
                context = contexts.get(task_id)
                if context is None:
                    context = {"worker_id": task.assignee} if task.assignee else {}
                    if task.dependencies:
                        context["dependencies_status"] = self._dependency_statuses(task)
                self._machine.apply(
                    task,
                    STATUS_RUNNING,
                    actor=task.assignee or "scheduler",
                    reason="capacity_released",
                    context=context,
                )
                self._save(task)
            except TaskError:
                self.scheduler.demote_to_queued(task_id)
            except Exception:
                self.scheduler.demote_to_queued(task_id)
                raise

    # ---- 查询与导出 ----

    def get(self, task_id):
        return self._load(task_id)

    def list(self, project=None, status=None):
        if status is not None and status not in STATUSES:
            raise TaskError(
                REASON_INVALID_TASK, "查询状态非法：%r" % (status,), status=status
            )
        tasks = []
        for task_id in self.store.list_task_ids():
            data = self.store.load(task_id)
            if data is None:
                continue
            if project is not None and data.get("project") != project:
                continue
            if status is not None and data.get("status") != status:
                continue
            tasks.append(Task.from_dict(data))
        tasks.sort(key=lambda t: (-t.priority, t.created_at, t.task_id))
        return tasks

    def list_task_ids(self):
        return self.store.list_task_ids()

    def history(self, task_id):
        task = self._load(task_id)
        return copy.deepcopy(task.transitions)

    def snapshot(self):
        return self.scheduler.snapshot()

    def scheduling_stats(self):
        return self.scheduler.timing_stats()

    def export(self):
        return self.store.export()