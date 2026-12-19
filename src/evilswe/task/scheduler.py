"""任务调度器（K-004）：依赖就绪判定、容量准入账本、背压事件与调度开销计时。

容量口径对齐 `docs/nfr-baseline.md §1`：
- 单项目并行 Worker ≤8（只计 `running`），第 9 个并行任务进入运行队列并记
  `project_capacity_exceeded` 背压事件；
- 平台并行任务上限 ≤32（含排队中与运行中的任务对象），已准入活动对象
  `pending_claim + running + paused + blocked` 计入 `total`；第 33 个对象不丢弃，
  保持 `pending_claim` 登记到 overflow 背压队列并记 `platform_capacity_exceeded` 事件。

不抢占：释放槽位后按 `(priority 降序, 序号升序)` 提升排队任务，不打断运行中任务。
调度开销只计依赖判定 + 准入 + 记账，不含模型/工具执行时间。
"""

import contextlib
import copy

from ..identity.clock import utc_now
from .constants import (
    ACTIVE_OBJECT_STATES,
    BACKPRESSURE_PLATFORM_LIMIT,
    BACKPRESSURE_PROJECT_LIMIT,
    MAX_PLATFORM_OBJECTS,
    MAX_PROJECT_RUNNING,
    STATUS_BLOCKED,
    STATUS_COMPLETED,
    STATUS_PAUSED,
    STATUS_PENDING_CLAIM,
    STATUS_RUNNING,
)

_MAX_RETAINED_EVENTS = 100


class TaskScheduler:
    """任务调度器：容量账本、背压事件与调度计时（无执行器，不操作状态机）。"""

    def __init__(
        self,
        max_project_running=MAX_PROJECT_RUNNING,
        max_platform_objects=MAX_PLATFORM_OBJECTS,
        store=None,
        max_retained_events=_MAX_RETAINED_EVENTS,
    ):
        self.max_project_running = max_project_running
        self.max_platform_objects = max_platform_objects
        self.store = store
        self.max_retained_events = max_retained_events
        # 已准入活动任务对象：task_id -> {project, priority, seq, status}
        self._entries = {}
        # 因项目运行并发上限等待运行的任务（已认领/分派，状态 pending_claim）
        self._run_queue = []
        # 平台容量超限未准入对象：task_id -> {project, priority, seq, run_requested}
        self._overflow = {}
        self._running_by_project = {}
        self._seq = 0
        self._backpressure_events = []
        self._backpressure_count = 0
        self._step_timings = []

    def attach_store(self, store):
        self.store = store

    # ---- 账本事务 ----

    @contextlib.contextmanager
    def ledger_transaction(self):
        """账本事务：块内异常时回滚全部账本变更（条目/队列/溢出/计数/背压/序号）。

        调用方用其保证「账本提交不先于 store.save 成功」：落盘失败时账本回到
        调用前状态，避免出现账本 running 而 store 仍 paused/running 的分叉。
        """
        snapshot = {
            "entries": copy.deepcopy(self._entries),
            "run_queue": list(self._run_queue),
            "overflow": copy.deepcopy(self._overflow),
            "running_by_project": dict(self._running_by_project),
            "seq": self._seq,
            "backpressure_events": copy.deepcopy(self._backpressure_events),
            "backpressure_count": self._backpressure_count,
        }
        try:
            yield
        except BaseException:
            self._entries = snapshot["entries"]
            self._run_queue = snapshot["run_queue"]
            self._overflow = snapshot["overflow"]
            self._running_by_project = snapshot["running_by_project"]
            self._seq = snapshot["seq"]
            self._backpressure_events = snapshot["backpressure_events"]
            self._backpressure_count = snapshot["backpressure_count"]
            raise

    # ---- 内部工具 ----

    def _next_seq(self):
        self._seq += 1
        return self._seq

    def _task_parts(self, task):
        if isinstance(task, str):
            data = self.store.load(task) if self.store is not None else None
            if data is None:
                return task, None, 0
            return data.get("task_id", task), data.get("project"), data.get("priority", 0)
        if isinstance(task, dict):
            return task.get("task_id"), task.get("project"), task.get("priority", 0)
        return task.task_id, task.project, task.priority

    def _record_backpressure(self, task, scope, reason):
        task_id, project, _priority = self._task_parts(task)
        self._backpressure_count += 1
        event = {
            "seq": self._backpressure_count,
            "at": utc_now(),
            "task_id": task_id,
            "project": project,
            "scope": scope,
            "reason": reason,
            "queued_depth": self._queued_count(),
            "running": self._running_count(),
            "overflow_depth": len(self._overflow),
        }
        self._backpressure_events.append(event)
        if len(self._backpressure_events) > self.max_retained_events:
            self._backpressure_events.pop(0)
        return event

    def record_backpressure(self, task, scope, reason):
        """记录一次容量背压事件（供注册表在恢复无槽位等场景调用）。"""
        return self._record_backpressure(task, scope, reason)

    def _queued_count(self):
        return sum(
            1 for entry in self._entries.values() if entry["status"] == STATUS_PENDING_CLAIM
        )

    def _running_count(self):
        return sum(
            1 for entry in self._entries.values() if entry["status"] == STATUS_RUNNING
        )

    def _admitted_count(self):
        return len(self._entries)

    # ---- 依赖就绪 ----

    def ready(self, task):
        """依赖全部 `completed` 才就绪；任一依赖缺失/未完成均不就绪。"""
        if isinstance(task, str):
            data = self.store.load(task) if self.store is not None else None
            if data is None:
                return False
            dependencies = data.get("dependencies") or []
        else:
            dependencies = task.dependencies
        if not dependencies:
            return True
        if self.store is None:
            return False
        for dep_id in dependencies:
            data = self.store.load(dep_id)
            if data is None or data.get("status") != STATUS_COMPLETED:
                return False
        return True

    # ---- 准入与容量记账 ----

    def admit(self, task, request_run=False):
        """容量判定：平台 ≤32 对象；request_run 时项目 ≤8 运行。

        返回决策字典 `{admitted, queued, scope, reason}`，并记录背压事件。
        """
        task_id, project, priority = self._task_parts(task)
        if task_id is None or project is None:
            raise ValueError("admit() 需要完整的 task_id/project")
        if task_id in self._overflow:
            if request_run:
                self._overflow[task_id]["run_requested"] = True
                self._record_backpressure(
                    task, scope="platform", reason=BACKPRESSURE_PLATFORM_LIMIT
                )
            return {
                "admitted": False,
                "queued": True,
                "scope": "platform",
                "reason": BACKPRESSURE_PLATFORM_LIMIT,
            }
        if task_id not in self._entries:
            if self._admitted_count() >= self.max_platform_objects:
                self._overflow[task_id] = {
                    "project": project,
                    "priority": priority,
                    "seq": self._next_seq(),
                    "run_requested": bool(request_run),
                }
                self._record_backpressure(
                    task, scope="platform", reason=BACKPRESSURE_PLATFORM_LIMIT
                )
                return {
                    "admitted": False,
                    "queued": True,
                    "scope": "platform",
                    "reason": BACKPRESSURE_PLATFORM_LIMIT,
                }
            self._entries[task_id] = {
                "project": project,
                "priority": priority,
                "seq": self._next_seq(),
                "status": STATUS_PENDING_CLAIM,
            }
        entry = self._entries[task_id]
        if not request_run:
            return {
                "admitted": True,
                "queued": entry["status"] == STATUS_PENDING_CLAIM,
                "scope": None,
                "reason": None,
            }
        if entry["status"] == STATUS_RUNNING:
            return {
                "admitted": True,
                "queued": False,
                "scope": None,
                "reason": None,
            }
        if self._running_by_project.get(project, 0) >= self.max_project_running:
            if task_id not in self._run_queue:
                self._run_queue.append(task_id)
            self._record_backpressure(
                task, scope="project", reason=BACKPRESSURE_PROJECT_LIMIT
            )
            return {
                "admitted": True,
                "queued": True,
                "scope": "project",
                "reason": BACKPRESSURE_PROJECT_LIMIT,
            }
        return {
            "admitted": True,
            "queued": False,
            "scope": None,
            "reason": None,
        }

    def mark_running(self, task):
        """记录任务进入 running（调用方已完成状态机迁移）。"""
        task_id, project, priority = self._task_parts(task)
        entry = self._entries.get(task_id)
        if entry is None:
            entry = {
                "project": project,
                "priority": priority,
                "seq": self._next_seq(),
                "status": STATUS_PENDING_CLAIM,
            }
            self._entries[task_id] = entry
        if task_id in self._run_queue:
            self._run_queue.remove(task_id)
        if entry["status"] == STATUS_RUNNING:
            return
        entry["status"] = STATUS_RUNNING
        self._running_by_project[project] = (
            self._running_by_project.get(project, 0) + 1
        )

    def release_running_slot(self, task, new_status):
        """释放运行槽但保留平台对象（暂停/阻塞）。"""
        task_id = task.task_id if not isinstance(task, str) else task
        entry = self._entries.get(task_id)
        if entry is None:
            return
        if task_id in self._run_queue:
            self._run_queue.remove(task_id)
        if entry["status"] == STATUS_RUNNING:
            project = entry["project"]
            current = self._running_by_project.get(project, 0)
            if current > 0:
                self._running_by_project[project] = current - 1
        entry["status"] = new_status

    def can_acquire_project_slot(self, project):
        return self._running_by_project.get(project, 0) < self.max_project_running

    def can_admit_object(self, task):
        """只读判定账本外对象能否获得平台准入（不修改账本）。

        供 `resume()` 在提交状态与账本前预检平台容量：容量不足时可直接拒绝，
        避免先写入账本后因其它容量校验失败而留下与 store 分叉的条目。
        """
        task_id, project, _priority = self._task_parts(task)
        if task_id is None or project is None:
            raise ValueError("can_admit_object() 需要完整的 task_id/project")
        if task_id in self._entries:
            return True
        return self._admitted_count() < self.max_platform_objects

    def admit_object(self, task):
        """账本外对象的平台准入（幂等）：已在账本内直接放行，否则按 ≤32 对象判定。

        供 `resume()` 恢复跨实例（落盘还原）的 paused/blocked 对象时使用：
        容量不足返回 False（调用方记 `platform_capacity_exceeded` 背压事件并拒绝），
        避免绕过平台容量上限把 total 推过 32。
        """
        task_id, project, priority = self._task_parts(task)
        if task_id is None or project is None:
            raise ValueError("admit_object() 需要完整的 task_id/project")
        if task_id in self._entries:
            return True
        if not self.can_admit_object(task):
            return False
        # overflow 对象补准入时同步移出，避免同一对象被 overflow 与账本重复计数
        self._overflow.pop(task_id, None)
        self._entries[task_id] = {
            "project": project,
            "priority": priority,
            "seq": self._next_seq(),
            "status": STATUS_PENDING_CLAIM,
        }
        return True

    def demote_to_queued(self, task_id):
        """提升回滚：把已由 `promote_available` 记为 running 的条目恢复为排队。"""
        entry = self._entries.get(task_id)
        if entry is None:
            return
        if entry["status"] == STATUS_RUNNING:
            project = entry["project"]
            current = self._running_by_project.get(project, 0)
            if current > 0:
                self._running_by_project[project] = current - 1
        entry["status"] = STATUS_PENDING_CLAIM
        if task_id not in self._run_queue:
            self._run_queue.append(task_id)

    def acquire_running_slot(self, task):
        """恢复任务时占用项目运行槽。"""
        task_id, project, priority = self._task_parts(task)
        entry = self._entries.get(task_id)
        if entry is None:
            entry = {
                "project": project,
                "priority": priority,
                "seq": self._next_seq(),
                "status": STATUS_PENDING_CLAIM,
            }
            self._entries[task_id] = entry
        if task_id in self._run_queue:
            self._run_queue.remove(task_id)
        if entry["status"] == STATUS_RUNNING:
            return
        entry["status"] = STATUS_RUNNING
        self._running_by_project[project] = (
            self._running_by_project.get(project, 0) + 1
        )

    def release(self, task_id):
        """任务终态：释放平台对象与运行槽（幂等）。"""
        if task_id in self._overflow:
            del self._overflow[task_id]
        if task_id in self._run_queue:
            self._run_queue.remove(task_id)
        entry = self._entries.pop(task_id, None)
        if entry is not None and entry["status"] == STATUS_RUNNING:
            project = entry["project"]
            current = self._running_by_project.get(project, 0)
            if current > 0:
                self._running_by_project[project] = current - 1

    @staticmethod
    def _ordered(ids, entries):
        return sorted(ids, key=lambda tid: (-entries[tid]["priority"], entries[tid]["seq"]))

    def promote_available(self, is_promotable=None):
        """平台容量释放后准入 overflow，再提升项目槽可用的排队任务。

        `is_promotable` 可选谓词 `task_id -> bool`：调用方在提交账本前复验依赖/状态机；
        未通过的任务保留在运行队列（跳过，不提升也不抛异常）。
        返回本次可转入 running 的 task_id 列表（调用方负责状态机迁移与落库）。
        """
        # 1) 平台容量释放 → overflow 按优先级+FIFO 获准入
        while self._overflow and self._admitted_count() < self.max_platform_objects:
            best_id = self._ordered(list(self._overflow), self._overflow)[0]
            overflow_entry = self._overflow.pop(best_id)
            self._entries[best_id] = {
                "project": overflow_entry["project"],
                "priority": overflow_entry["priority"],
                "seq": overflow_entry["seq"],
                "status": STATUS_PENDING_CLAIM,
            }
            if overflow_entry.get("run_requested") and best_id not in self._run_queue:
                self._run_queue.append(best_id)
        # 2) 项目运行槽可用 → 提升排队任务（不抢占运行中任务）
        promoted = []
        while self._run_queue:
            candidate = None
            for task_id in self._ordered(list(self._run_queue), self._entries):
                if is_promotable is not None and not is_promotable(task_id):
                    continue
                project = self._entries[task_id]["project"]
                if self._running_by_project.get(project, 0) < self.max_project_running:
                    candidate = task_id
                    break
            if candidate is None:
                break
            self._run_queue.remove(candidate)
            entry = self._entries[candidate]
            entry["status"] = STATUS_RUNNING
            project = entry["project"]
            self._running_by_project[project] = (
                self._running_by_project.get(project, 0) + 1
            )
            promoted.append(candidate)
        return promoted

    # ---- 调度开销计时 ----

    def record_step(self, seconds):
        """记录一次调度步骤耗时（秒；只计依赖判定+准入+记账）。"""
        self._step_timings.append(max(0.0, float(seconds)))
        return seconds

    def timing_stats(self):
        timings = sorted(self._step_timings)
        if not timings:
            return {
                "count": 0,
                "min_ms": 0.0,
                "p50_ms": 0.0,
                "p95_ms": 0.0,
                "max_ms": 0.0,
            }
        index95 = max(0, int(0.95 * len(timings) + 0.999999) - 1)
        index50 = max(0, int(0.50 * len(timings) + 0.999999) - 1)
        return {
            "count": len(timings),
            "min_ms": round(timings[0] * 1000.0, 4),
            "p50_ms": round(timings[min(index50, len(timings) - 1)] * 1000.0, 4),
            "p95_ms": round(timings[min(index95, len(timings) - 1)] * 1000.0, 4),
            "max_ms": round(timings[-1] * 1000.0, 4),
        }

    def _blocked_tasks(self):
        """阻塞任务列表（查询输出必含 reason_code 与 responsible_department）。"""
        blocked = []
        for task_id, entry in self._entries.items():
            if entry["status"] != STATUS_BLOCKED:
                continue
            info = {
                "task_id": task_id,
                "project": entry["project"],
                "reason_code": None,
                "responsible_department": None,
            }
            if self.store is not None:
                data = self.store.load(task_id) or {}
                info["reason_code"] = data.get("reason_code")
                info["responsible_department"] = data.get("responsible_department")
            blocked.append(info)
        blocked.sort(key=lambda item: item["task_id"])
        return blocked

    # ---- 快照 ----

    def snapshot(self):
        """容量账本快照：queued/running/total 分列 + 背压事件与队列可见。"""
        counts = {status: 0 for status in ACTIVE_OBJECT_STATES}
        projects = {}
        for entry in self._entries.values():
            status = entry["status"]
            counts[status] = counts.get(status, 0) + 1
            project = entry["project"]
            p = projects.setdefault(
                project,
                {
                    "queued": 0,
                    "running": 0,
                    "paused": 0,
                    "blocked": 0,
                    "total": 0,
                    "overflow": 0,
                },
            )
            if status == STATUS_PENDING_CLAIM:
                p["queued"] += 1
            elif status == STATUS_RUNNING:
                p["running"] += 1
            elif status == STATUS_PAUSED:
                p["paused"] += 1
            elif status == STATUS_BLOCKED:
                p["blocked"] += 1
            p["total"] = p["queued"] + p["running"] + p["paused"] + p["blocked"]
        for overflow_entry in self._overflow.values():
            project = overflow_entry["project"]
            p = projects.setdefault(
                project,
                {
                    "queued": 0,
                    "running": 0,
                    "paused": 0,
                    "blocked": 0,
                    "total": 0,
                    "overflow": 0,
                },
            )
            p["overflow"] += 1
        queued = counts.get(STATUS_PENDING_CLAIM, 0)
        running = counts.get(STATUS_RUNNING, 0)
        paused = counts.get(STATUS_PAUSED, 0)
        blocked = counts.get(STATUS_BLOCKED, 0)
        total = queued + running + paused + blocked
        overflow = len(self._overflow)
        platform = {
            "queued": queued,
            "running": running,
            "paused": paused,
            "blocked": blocked,
            "total": total,
            "overflow": overflow,
            "pending_claim": queued + overflow,
            "capacity": self.max_platform_objects,
            "max_project_running": self.max_project_running,
        }
        snapshot = {
            "queued": queued,
            "running": running,
            "paused": paused,
            "blocked": blocked,
            "total": total,
            "overflow": overflow,
            "pending_claim": queued + overflow,
            "capacity": self.max_platform_objects,
            "max_project_running": self.max_project_running,
            "platform": platform,
            "projects": projects,
            "queue": self._ordered(list(self._run_queue), self._entries),
            "overflow_task_ids": self._ordered(list(self._overflow), self._overflow),
            "blocked_tasks": self._blocked_tasks(),
            "backpressure_count": self._backpressure_count,
            "backpressure_events": copy.deepcopy(self._backpressure_events),
        }
        snapshot["backpressure"] = {
            "count": self._backpressure_count,
            "events": copy.deepcopy(self._backpressure_events),
        }
        return snapshot