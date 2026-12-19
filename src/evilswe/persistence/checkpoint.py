"""检查点管理：固定间隔快照、已完成步骤标记、恢复加载与完整性校验。"""

import copy
import hashlib
import json
import re
import time
from datetime import datetime, timezone

from ..task.errors import TaskError
from ..task.model import Task
from .constants import (
    CHECKPOINT_ID_PATTERN,
    CHECKPOINT_ID_PREFIX,
    CHECKPOINT_INTERVAL_SECONDS,
    SCHEMA_VERSION,
)
from .errors import (
    REASON_CHECKPOINT_CORRUPT,
    REASON_INVALID_CHECKPOINT_INTERVAL,
    REASON_INVALID_PERSISTENCE_RECORD,
    PersistenceError,
)


def _iso_from_ts(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(
        timespec="seconds"
    )


def _checksum(task, completed_steps, artifact_refs=None):
    payload = {
        "artifact_refs": list(artifact_refs or []),
        "completed_steps": list(completed_steps),
        "task": task,
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class CheckpointManager:
    """检查点容器；间隔默认且上限 ≤60 s（NFR-001），损坏检查点拒绝加载。"""

    def __init__(
        self,
        store,
        interval_seconds=CHECKPOINT_INTERVAL_SECONDS,
        now_fn=None,
        max_checkpoints=None,
    ):
        if (
            isinstance(interval_seconds, bool)
            or not isinstance(interval_seconds, (int, float))
            or interval_seconds <= 0
            or interval_seconds > CHECKPOINT_INTERVAL_SECONDS
        ):
            raise PersistenceError(
                REASON_INVALID_CHECKPOINT_INTERVAL,
                "检查点间隔必须在 (0, %s] 秒内：%r"
                % (CHECKPOINT_INTERVAL_SECONDS, interval_seconds),
                interval_seconds=interval_seconds,
            )
        if max_checkpoints is not None and (
            isinstance(max_checkpoints, bool)
            or not isinstance(max_checkpoints, int)
            or max_checkpoints <= 0
        ):
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD,
                "检查点最大保留数必须为正整数：%r" % (max_checkpoints,),
                max_checkpoints=max_checkpoints,
            )
        self.store = store
        self.interval_seconds = interval_seconds
        self._now_fn = now_fn or time.time
        self.max_checkpoints = max_checkpoints
        self._steps = {}

    # ---- 步骤标记 ----

    def mark_step(self, task_id, step_id):
        if not isinstance(task_id, str) or not task_id.strip():
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD,
                "步骤标记必须关联 task_id",
                task_id=task_id,
            )
        if not isinstance(step_id, str) or not step_id.strip():
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD,
                "step_id 必须为非空字符串",
                step_id=step_id,
            )
        self._steps.setdefault(task_id, set()).add(step_id)
        return step_id

    def completed_steps(self, task_id):
        return sorted(self._steps.get(task_id, set()))

    # ---- 写入 ----

    @staticmethod
    def _task_dict(task_or_dict):
        if isinstance(task_or_dict, dict):
            data = copy.deepcopy(task_or_dict)
        elif hasattr(task_or_dict, "to_dict"):
            data = copy.deepcopy(task_or_dict.to_dict())
        else:
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD,
                "检查点任务必须为任务对象或字典",
            )
        try:
            Task.from_dict(data)
        except TaskError as exc:
            raise PersistenceError(
                REASON_INVALID_PERSISTENCE_RECORD,
                "检查点任务结构非法：%s" % exc.message,
                cause=exc.reason,
            )
        return data

    def _next_seq(self):
        highest = 0
        for entry in self.store.list_values("checkpoints"):
            seq = entry.get("seq") if isinstance(entry, dict) else None
            if isinstance(seq, int) and not isinstance(seq, bool) and seq > highest:
                highest = seq
        return highest + 1

    def write_checkpoint(self, task_or_dict, now=None):
        task = self._task_dict(task_or_dict)
        task_id = task["task_id"]
        seq = self._next_seq()
        timestamp = float(now if now is not None else self._now_fn())
        steps = self.completed_steps(task_id)
        refs = copy.deepcopy(task.get("artifact_refs") or [])
        checkpoint = {
            "schema_version": SCHEMA_VERSION,
            "checkpoint_id": CHECKPOINT_ID_PREFIX + ("%012d" % seq),
            "seq": seq,
            "task_id": task_id,
            "at": _iso_from_ts(timestamp),
            "timestamp": timestamp,
            "interval_seconds": self.interval_seconds,
            "completed_steps": steps,
            "task": task,
            "artifact_refs": refs,
            "checksum": _checksum(task, steps, refs),
        }
        self.store.put("checkpoints", checkpoint["checkpoint_id"], checkpoint)
        self._prune_checkpoints(task_id)
        return copy.deepcopy(checkpoint)

    def _prune_checkpoints(self, task_id):
        """按 max_checkpoints 逐任务保留最新检查点，清理更早的序号。"""
        if self.max_checkpoints is None:
            return
        entries = self.list_checkpoints(task_id)
        excess = len(entries) - self.max_checkpoints
        for entry in entries[: max(0, excess)]:
            checkpoint_id = entry.get("checkpoint_id")
            if isinstance(checkpoint_id, str):
                self.store.delete("checkpoints", checkpoint_id)

    def maybe_checkpoint(self, task_or_dict, now=None):
        task = self._task_dict(task_or_dict)
        task_id = task["task_id"]
        latest = self.load_latest(task_id)
        timestamp = float(now if now is not None else self._now_fn())
        if latest is not None:
            elapsed = timestamp - float(latest["timestamp"])
            if elapsed < float(self.interval_seconds):
                return None
        return self.write_checkpoint(task, now=timestamp)

    # ---- 读取 / 校验 / 恢复 ----

    def list_checkpoints(self, task_id=None):
        try:
            entries = self.store.list_values("checkpoints")
        except PersistenceError as exc:
            raise PersistenceError(
                REASON_CHECKPOINT_CORRUPT,
                "检查点读取失败：%s" % exc.message,
                cause=exc.reason,
            )
        if task_id is not None:
            entries = [
                entry
                for entry in entries
                if isinstance(entry, dict) and entry.get("task_id") == task_id
            ]
        entries.sort(key=lambda entry: entry.get("seq", 0))
        return entries

    def _validate_checkpoint(self, checkpoint, expected_task_id=None):
        if not isinstance(checkpoint, dict):
            raise PersistenceError(REASON_CHECKPOINT_CORRUPT, "检查点非对象")
        if checkpoint.get("schema_version") != SCHEMA_VERSION:
            raise PersistenceError(
                REASON_CHECKPOINT_CORRUPT,
                "检查点 schema_version 非法",
                schema_version=checkpoint.get("schema_version"),
            )
        checkpoint_id = checkpoint.get("checkpoint_id")
        if not isinstance(checkpoint_id, str) or not re.match(
            CHECKPOINT_ID_PATTERN, checkpoint_id
        ):
            raise PersistenceError(
                REASON_CHECKPOINT_CORRUPT, "检查点 ID 非法", checkpoint_id=checkpoint_id
            )
        seq = checkpoint.get("seq")
        if (
            not isinstance(seq, int)
            or isinstance(seq, bool)
            or seq <= 0
            or checkpoint_id != "%s%012d" % (CHECKPOINT_ID_PREFIX, seq)
        ):
            raise PersistenceError(
                REASON_CHECKPOINT_CORRUPT, "检查点序号非法", seq=seq
            )
        task_id = checkpoint.get("task_id")
        if not isinstance(task_id, str) or not task_id.strip():
            raise PersistenceError(REASON_CHECKPOINT_CORRUPT, "检查点缺少 task_id")
        if expected_task_id is not None and task_id != expected_task_id:
            raise PersistenceError(
                REASON_CHECKPOINT_CORRUPT,
                "检查点任务 ID 与请求不一致",
                task_id=task_id,
                expected=expected_task_id,
            )
        timestamp = checkpoint.get("timestamp")
        if (
            isinstance(timestamp, bool)
            or not isinstance(timestamp, (int, float))
        ):
            raise PersistenceError(REASON_CHECKPOINT_CORRUPT, "检查点时间戳非法")
        interval = checkpoint.get("interval_seconds")
        if (
            isinstance(interval, bool)
            or not isinstance(interval, (int, float))
            or interval <= 0
            or interval > CHECKPOINT_INTERVAL_SECONDS
        ):
            raise PersistenceError(REASON_CHECKPOINT_CORRUPT, "检查点间隔字段非法")
        steps = checkpoint.get("completed_steps")
        if not isinstance(steps, list) or not all(
            isinstance(step, str) and step.strip() for step in steps
        ):
            raise PersistenceError(REASON_CHECKPOINT_CORRUPT, "检查点步骤标记非法")
        task = checkpoint.get("task")
        if not isinstance(task, dict):
            raise PersistenceError(REASON_CHECKPOINT_CORRUPT, "检查点任务快照非对象")
        try:
            Task.from_dict(task)
        except TaskError as exc:
            raise PersistenceError(
                REASON_CHECKPOINT_CORRUPT,
                "检查点任务快照结构非法：%s" % exc.message,
                cause=exc.reason,
            )
        if task.get("task_id") != task_id:
            raise PersistenceError(
                REASON_CHECKPOINT_CORRUPT, "检查点 task_id 与任务快照不一致"
            )
        refs = checkpoint.get("artifact_refs")
        if not isinstance(refs, list):
            raise PersistenceError(REASON_CHECKPOINT_CORRUPT, "检查点产物引用非法")
        checksum = checkpoint.get("checksum")
        if not isinstance(checksum, str) or checksum != _checksum(
            task, steps, refs
        ):
            raise PersistenceError(
                REASON_CHECKPOINT_CORRUPT,
                "检查点完整性校验失败（损坏或半写）",
                checkpoint_id=checkpoint_id,
            )
        return checkpoint

    def load_latest(self, task_id=None):
        entries = self.list_checkpoints(task_id)
        if not entries:
            return None
        latest = max(entries, key=lambda entry: entry.get("seq", 0))
        self._validate_checkpoint(latest, expected_task_id=task_id)
        return copy.deepcopy(latest)

    def recover(self, task_id=None):
        checkpoint = self.load_latest(task_id)
        if checkpoint is None:
            return None
        task_id = checkpoint["task_id"]
        # 恢复到最近检查点：任务表写回检查点中的快照，并回灌已完成步骤标记，
        # 保证重启后继续运行写出的新检查点不丢失已完成步骤（FR-2.5）
        self.store.put("tasks", task_id, checkpoint["task"])
        self._steps[task_id] = set(checkpoint["completed_steps"])
        return {
            "checkpoint_id": checkpoint["checkpoint_id"],
            "seq": checkpoint["seq"],
            "task_id": task_id,
            "at": checkpoint["at"],
            "timestamp": checkpoint["timestamp"],
            "interval_seconds": checkpoint["interval_seconds"],
            "task": copy.deepcopy(checkpoint["task"]),
            "completed_steps": list(checkpoint["completed_steps"]),
            "artifact_refs": copy.deepcopy(checkpoint["artifact_refs"]),
        }