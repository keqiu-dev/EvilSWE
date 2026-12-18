"""持久化与检查点构件（K-006，M1 出口判据 ② 落库部分）。"""

from .artifacts import ArtifactCatalog
from .checkpoint import CheckpointManager
from .constants import (
    ARTIFACT_BINDING_FIELDS,
    ARTIFACT_ID_PREFIX,
    CHECKPOINT_ID_PREFIX,
    CHECKPOINT_INTERVAL_SECONDS,
    NAMESPACES,
    SCHEMA_VERSION,
    STATE_FILE_NAME,
    WORK_RECORD_ID_PREFIX,
)
from .errors import (
    PersistenceError,
    REASON_ARTIFACT_UNBOUND,
    REASON_CHECKPOINT_CORRUPT,
    REASON_CODES,
    REASON_INVALID_ARTIFACT,
    REASON_INVALID_CHECKPOINT_INTERVAL,
    REASON_INVALID_PERSISTENCE_RECORD,
    REASON_STORE_ERROR,
)
from .manager import PersistenceManager
from .model import is_bound, validate_artifact_refs, validate_binding
from .store import JsonPersistenceStore
from .task_store import PersistentTaskStore
from .work_records import WorkRecordLog

__all__ = [
    "ARTIFACT_BINDING_FIELDS",
    "ARTIFACT_ID_PREFIX",
    "ArtifactCatalog",
    "CHECKPOINT_ID_PREFIX",
    "CHECKPOINT_INTERVAL_SECONDS",
    "CheckpointManager",
    "JsonPersistenceStore",
    "NAMESPACES",
    "PersistenceError",
    "PersistenceManager",
    "PersistentTaskStore",
    "REASON_ARTIFACT_UNBOUND",
    "REASON_CHECKPOINT_CORRUPT",
    "REASON_CODES",
    "REASON_INVALID_ARTIFACT",
    "REASON_INVALID_CHECKPOINT_INTERVAL",
    "REASON_INVALID_PERSISTENCE_RECORD",
    "REASON_STORE_ERROR",
    "SCHEMA_VERSION",
    "STATE_FILE_NAME",
    "WORK_RECORD_ID_PREFIX",
    "WorkRecordLog",
    "is_bound",
    "validate_artifact_refs",
    "validate_binding",
]