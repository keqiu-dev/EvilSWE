"""Worker 身份与生命周期管理构件（K-001/K-002，M1 出口判据 ① 身份部分）。"""

from .catalog import BASELINE_ATTRIBUTES, AttributeCatalog, AttributeSpec
from .constants import (
    STATUSES,
    STATUS_CREATED,
    STATUS_EXITED,
    STATUS_PAUSED,
    STATUS_RECLAIMED,
    STATUS_RESUMED,
    STATUS_STARTED,
    TASK_DONE,
    TASK_IN_PROGRESS,
    TASK_PENDING_HANDOVER,
)
from .errors import IdentityError, REASON_CODES
from .lifecycle import TRANSITION_TABLE, LifecycleMachine
from .model import WorkerIdentity
from .registry import IdentityRegistry
from .store import JsonFileStore

__all__ = [
    "BASELINE_ATTRIBUTES",
    "AttributeCatalog",
    "AttributeSpec",
    "IdentityError",
    "REASON_CODES",
    "STATUSES",
    "STATUS_CREATED",
    "STATUS_STARTED",
    "STATUS_PAUSED",
    "STATUS_RESUMED",
    "STATUS_EXITED",
    "STATUS_RECLAIMED",
    "TASK_DONE",
    "TASK_IN_PROGRESS",
    "TASK_PENDING_HANDOVER",
    "TRANSITION_TABLE",
    "LifecycleMachine",
    "WorkerIdentity",
    "IdentityRegistry",
    "JsonFileStore",
]