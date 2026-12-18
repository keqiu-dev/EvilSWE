"""任务调度器（K-004）：依赖就绪判定、容量准入账本、背压事件与调度开销计时。

切片 1 基础占位实现：完整容量账本（单项目 ≤8 运行 / 平台 ≤32 对象含排队 /
overflow 背压队列 / 优先级+FIFO 提升 / 调度计时）在切片 2 落位。
"""

import time

from .constants import MAX_PLATFORM_OBJECTS, MAX_PROJECT_RUNNING


class TaskScheduler:
    """任务调度器：容量账本与背压事件（无执行器，不操作任务状态机）。"""

    def __init__(
        self,
        max_project_running=MAX_PROJECT_RUNNING,
        max_platform_objects=MAX_PLATFORM_OBJECTS,
        store=None,
    ):
        self.max_project_running = max_project_running
        self.max_platform_objects = max_platform_objects
        self.store = store
        self._step_timings = []

    def attach_store(self, store):
        self.store = store

    def ready(self, task):
        """依赖就绪判定（切片 2 完整实现）。"""
        return True

    def admit(self, task, request_run=False):
        """准入判定（占位：默认准入）。"""
        return {
            "admitted": True,
            "queued": False,
            "scope": None,
            "reason": None,
        }

    def mark_running(self, task):
        return None

    def release_running_slot(self, task, new_status):
        return None

    def record_backpressure(self, task, scope, reason):
        return None

    def can_acquire_project_slot(self, project):
        return True

    def acquire_running_slot(self, task):
        return None

    def release(self, task_id):
        return None

    def promote_available(self):
        return []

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

    def snapshot(self):
        """容量账本快照（切片 2 完整实现）。"""
        return {
            "queued": 0,
            "running": 0,
            "total": 0,
            "paused": 0,
            "blocked": 0,
            "overflow": 0,
            "capacity": self.max_platform_objects,
            "projects": {},
            "backpressure_events": [],
            "backpressure_count": 0,
        }