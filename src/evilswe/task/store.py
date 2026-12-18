"""任务存储 seam：内存实现，接口与 identity.store.JsonFileStore 同形。

本任务（Issue #12）不落盘：`InMemoryTaskStore` 的 `exists / save / load /
list_task_ids` 与 `JsonFileStore` 同形，并额外提供 `export()` 快照契约，
供任务 05 直接替换为落盘实现而不改上层 API。
"""

import copy

from .constants import SCHEMA_VERSION
from .errors import TaskError, TaskStoreError
from .model import Task, require_task_id


class InMemoryTaskStore:
    """内存任务表存储（一个实例等价于一份独立持久化空间）。"""

    def __init__(self):
        self._tasks = {}

    # ---- 公开接口（与 JsonFileStore 同形） ----

    def exists(self, task_id):
        return require_task_id(task_id) in self._tasks

    def save(self, task):
        """写入一个任务（dict）；深拷贝存储，防止外部修改污染。"""
        if not isinstance(task, dict):
            raise TaskStoreError(
                "任务必须是对象", got=type(task).__name__
            )
        try:
            Task.from_dict(task)
        except TaskError as exc:
            raise TaskStoreError(
                "任务载荷结构非法：%s" % exc.message,
                task_id=task.get("task_id"),
                cause=exc.reason,
            )
        task_id = task["task_id"]
        self._tasks[task_id] = copy.deepcopy(task)
        return task_id

    def load(self, task_id):
        """读取一个任务；不存在返回 None；返回深拷贝。"""
        key = require_task_id(task_id)
        data = self._tasks.get(key)
        if data is None:
            return None
        return copy.deepcopy(data)

    def list_task_ids(self):
        """任务清单升序返回。"""
        return sorted(self._tasks)

    # ---- 快照契约（任务 05 落盘替换接口） ----

    def export(self):
        """导出全量任务快照（JSON 可序列化、深拷贝、按 task_id 升序）。"""
        tasks = [copy.deepcopy(self._tasks[task_id]) for task_id in sorted(self._tasks)]
        return {
            "schema_version": SCHEMA_VERSION,
            "count": len(tasks),
            "tasks": tasks,
        }