"""任务对象模型：字段校验、序列化往返与状态审计/上报记录。

任务对象是微核任务表的记录单元（ADR-0001：微核持任务表，Worker 认领执行）：
任务 ID、项目、发起方、执行方、状态、依赖列表、优先级、产物引用、阻塞
原因码与责任部门、状态审计历史与 Worker 状态上报记录。
"""

import copy
import re
import uuid

from ..identity.clock import utc_now
from ..identity.constants import WORKER_ID_PATTERN
from .constants import (
    BLOCK_REASON_CODES,
    DEFAULT_PRIORITY,
    SCHEMA_VERSION,
    STATUS_BLOCKED,
    STATUS_CREATED,
    STATUSES,
    TASK_ID_PATTERN,
    TASK_ID_PREFIX,
)
from .errors import (
    REASON_BLOCK_REASON_INVALID,
    REASON_BLOCKED_METADATA_MISSING,
    REASON_DEPENDENCY_CYCLE,
    REASON_DUPLICATE_TASK,
    REASON_INVALID_TASK,
    REASON_INVALID_TASK_ID,
    REASON_INVALID_WORKER_ID,
    TaskError,
)


def require_task_id(task_id):
    if not isinstance(task_id, str) or not re.match(TASK_ID_PATTERN, task_id):
        raise TaskError(
            REASON_INVALID_TASK_ID,
            "非法任务 ID：%r" % (task_id,),
            task_id=task_id,
        )
    return task_id


def _require_text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise TaskError(
            REASON_INVALID_TASK,
            "%s 必须为非空字符串" % field,
            field=field,
            value=value,
        )
    return value


def _normalize_dependencies(dependencies, own_id=None):
    if dependencies is None:
        return []
    if not isinstance(dependencies, (list, tuple)):
        raise TaskError(
            REASON_INVALID_TASK,
            "dependencies 必须为任务 ID 列表",
            dependencies=dependencies,
        )
    normalized = []
    for item in dependencies:
        if not isinstance(item, str) or not re.match(TASK_ID_PATTERN, item):
            raise TaskError(
                REASON_INVALID_TASK,
                "依赖项不是合法任务 ID：%r" % (item,),
                dependency=item,
            )
        if own_id is not None and item == own_id:
            raise TaskError(
                REASON_DEPENDENCY_CYCLE,
                "任务不能依赖自身：%s" % own_id,
                task_id=own_id,
                dependency=item,
            )
        if item not in normalized:
            normalized.append(item)
    return normalized


def normalize_artifact_refs(artifact_refs):
    """产物引用（NFR-006 绑定信息由调用方保证）允许字符串或对象，深拷贝保留。"""
    if artifact_refs is None:
        return []
    if not isinstance(artifact_refs, list):
        raise TaskError(
            REASON_INVALID_TASK,
            "artifact_refs 必须为列表",
            artifact_refs=artifact_refs,
        )
    return copy.deepcopy(artifact_refs)


def validate_assignee(assignee):
    if assignee is None:
        return None
    if not isinstance(assignee, str) or not re.match(WORKER_ID_PATTERN, assignee):
        raise TaskError(
            REASON_INVALID_WORKER_ID,
            "执行方身份 ID 形态非法：%r" % (assignee,),
            assignee=assignee,
        )
    return assignee


def validate_blocked_metadata(reason_code, responsible_department):
    """校验阻塞元数据齐备（NFR-009：阻塞态必带原因码与责任部门）。"""
    missing = []
    if not isinstance(reason_code, str) or not reason_code.strip():
        missing.append("reason_code")
    if not isinstance(responsible_department, str) or not responsible_department.strip():
        missing.append("responsible_department")
    if missing:
        raise TaskError(
            REASON_BLOCKED_METADATA_MISSING,
            "阻塞态缺少必需元数据：%s" % ",".join(missing),
            missing=missing,
            reason_code=reason_code,
            responsible_department=responsible_department,
        )
    reason_code = reason_code.strip()
    if reason_code not in BLOCK_REASON_CODES:
        raise TaskError(
            REASON_BLOCK_REASON_INVALID,
            "阻塞原因码不在闭集内：%r" % (reason_code,),
            reason_code=reason_code,
        )
    return reason_code, responsible_department.strip()


class Task:
    """一个可认领、执行、暂停/阻塞与完成的持久任务记录。"""

    def __init__(
        self,
        task_id,
        project,
        title="",
        initiator="",
        status=STATUS_CREATED,
        assignee=None,
        dependencies=None,
        priority=DEFAULT_PRIORITY,
        description="",
        artifact_refs=None,
        reason_code=None,
        responsible_department=None,
        progress=None,
        transitions=None,
        reports=None,
        created_at="",
        updated_at="",
        schema_version=SCHEMA_VERSION,
    ):
        require_task_id(task_id)
        if schema_version != SCHEMA_VERSION:
            raise TaskError(
                REASON_INVALID_TASK,
                "不支持的 schema_version：%r" % (schema_version,),
                schema_version=schema_version,
            )
        self.schema_version = schema_version
        self.task_id = task_id
        self.project = _require_text(project, "project")
        self.title = _require_text(title, "title")
        self.initiator = _require_text(initiator, "initiator")
        if status not in STATUSES:
            raise TaskError(
                REASON_INVALID_TASK,
                "任务状态非法：%r" % (status,),
                status=status,
            )
        self.status = status
        self.assignee = validate_assignee(assignee)
        self.dependencies = _normalize_dependencies(dependencies, own_id=task_id)
        if not isinstance(priority, int) or isinstance(priority, bool):
            raise TaskError(
                REASON_INVALID_TASK,
                "priority 必须为整数：%r" % (priority,),
                priority=priority,
            )
        self.priority = priority
        if not isinstance(description, str):
            raise TaskError(REASON_INVALID_TASK, "description 必须为字符串")
        self.description = description
        self.artifact_refs = normalize_artifact_refs(artifact_refs)
        if reason_code is not None and not isinstance(reason_code, str):
            raise TaskError(REASON_INVALID_TASK, "reason_code 必须为字符串或 None")
        if responsible_department is not None and not isinstance(
            responsible_department, str
        ):
            raise TaskError(REASON_INVALID_TASK, "responsible_department 必须为字符串或 None")
        self.reason_code = reason_code
        self.responsible_department = responsible_department
        if status == STATUS_BLOCKED:
            code, dept = validate_blocked_metadata(reason_code, responsible_department)
            self.reason_code = code
            self.responsible_department = dept
        self.progress = copy.deepcopy(progress)
        self.transitions = self._normalize_entries(transitions, "transitions")
        self.reports = self._normalize_entries(reports, "reports")
        self.created_at = created_at
        self.updated_at = updated_at

    @staticmethod
    def _normalize_entries(entries, field):
        if entries is None:
            return []
        if not isinstance(entries, list) or not all(
            isinstance(entry, dict) for entry in entries
        ):
            raise TaskError(
                REASON_INVALID_TASK,
                "%s 必须为对象列表" % field,
                field=field,
            )
        return copy.deepcopy(entries)

    # ---- 构造 ----

    @classmethod
    def create(
        cls,
        title=None,
        project=None,
        initiator=None,
        project_id=None,
        created_by=None,
        dependencies=None,
        priority=DEFAULT_PRIORITY,
        description="",
        artifact_refs=None,
        task_id=None,
        actor="kernel",
    ):
        project = project if project is not None else project_id
        initiator = initiator if initiator is not None else created_by
        task_id = require_task_id(task_id or (TASK_ID_PREFIX + uuid.uuid4().hex))
        now = utc_now()
        transitions = [
            {
                "from": None,
                "to": STATUS_CREATED,
                "at": now,
                "actor": actor,
                "reason": "created",
            }
        ]
        return cls(
            task_id=task_id,
            project=project,
            title=title,
            initiator=initiator,
            status=STATUS_CREATED,
            assignee=None,
            dependencies=dependencies,
            priority=priority,
            description=description,
            artifact_refs=artifact_refs,
            transitions=transitions,
            reports=[],
            created_at=now,
            updated_at=now,
        )

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise TaskError(REASON_INVALID_TASK, "任务结构非法（非对象）")
        for field in ("task_id", "project", "title", "initiator", "status"):
            if field not in data:
                raise TaskError(
                    REASON_INVALID_TASK,
                    "任务缺少必需字段：%s" % field,
                    field=field,
                )
        return cls(
            task_id=data["task_id"],
            project=data["project"],
            title=data["title"],
            initiator=data["initiator"],
            status=data["status"],
            assignee=data.get("assignee"),
            dependencies=data.get("dependencies"),
            priority=data.get("priority", DEFAULT_PRIORITY),
            description=data.get("description", ""),
            artifact_refs=data.get("artifact_refs"),
            reason_code=data.get("reason_code"),
            responsible_department=data.get("responsible_department"),
            progress=data.get("progress"),
            transitions=data.get("transitions"),
            reports=data.get("reports"),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
            schema_version=data.get("schema_version", SCHEMA_VERSION),
        )

    def to_dict(self):
        return {
            "schema_version": self.schema_version,
            "task_id": self.task_id,
            "project": self.project,
            "title": self.title,
            "initiator": self.initiator,
            "assignee": self.assignee,
            "status": self.status,
            "dependencies": copy.deepcopy(self.dependencies),
            "priority": self.priority,
            "description": self.description,
            "artifact_refs": copy.deepcopy(self.artifact_refs),
            "reason_code": self.reason_code,
            "responsible_department": self.responsible_department,
            "progress": copy.deepcopy(self.progress),
            "transitions": copy.deepcopy(self.transitions),
            "reports": copy.deepcopy(self.reports),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    # ---- 别名字段（便于调用方按不同命名口径读取） ----

    @property
    def project_id(self):
        return self.project

    @property
    def created_by(self):
        return self.initiator

    @property
    def blocked_reason_code(self):
        return self.reason_code

    def __repr__(self):
        return "Task(%r, project=%r, status=%r)" % (
            self.task_id,
            self.project,
            self.status,
        )