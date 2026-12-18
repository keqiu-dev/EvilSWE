"""PersistentTaskStore：与 InMemoryTaskStore 同形的落盘任务表。

直接复用任务 03 的 store seam：`exists/save/load/list_task_ids/export`，
把任务状态经单库 `tasks` 命名空间原子落盘，不改 TaskRegistry 既有 API。
"""

import copy

from ..task.constants import SCHEMA_VERSION
from ..task.errors import TaskError, TaskStoreError
from ..task.model import Task, require_task_id
from .errors import PersistenceError


class PersistentTaskStore:
    def __init__(self, persistence_store):
        self.persistence_store = persistence_store

    def exists(self, task_id):
        key = require_task_id(task_id)
        try:
            return self.persistence_store.get("tasks", key) is not None
        except PersistenceError as exc:
            raise TaskStoreError("任务存储读取失败：%s" % exc.message, cause=exc.reason)

    def save(self, task):
        if not isinstance(task, dict):
            raise TaskStoreError("任务必须是对象", got=type(task).__name__)
        try:
            Task.from_dict(task)
        except TaskError as exc:
            raise TaskStoreError(
                "任务载荷结构非法：%s" % exc.message,
                task_id=task.get("task_id"),
                cause=exc.reason,
            )
        task_id = task["task_id"]
        try:
            self.persistence_store.put("tasks", task_id, task)
        except PersistenceError as exc:
            raise TaskStoreError(
                "任务落盘失败：%s" % exc.message,
                task_id=task_id,
                cause=exc.reason,
            )
        return task_id

    def load(self, task_id):
        key = require_task_id(task_id)
        try:
            data = self.persistence_store.get("tasks", key)
        except PersistenceError as exc:
            raise TaskStoreError("任务存储读取失败：%s" % exc.message, cause=exc.reason)
        if data is None:
            return None
        if not isinstance(data, dict):
            raise TaskStoreError("任务记录结构非法（非对象）", task_id=key)
        return copy.deepcopy(data)

    def list_task_ids(self):
        try:
            return self.persistence_store.list_keys("tasks")
        except PersistenceError as exc:
            raise TaskStoreError("任务清单读取失败：%s" % exc.message, cause=exc.reason)

    def export(self):
        tasks = []
        for task_id in self.list_task_ids():
            data = self.load(task_id)
            if data is not None:
                tasks.append(data)
        return {
            "schema_version": SCHEMA_VERSION,
            "count": len(tasks),
            "tasks": tasks,
        }