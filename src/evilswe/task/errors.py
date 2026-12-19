"""任务管理与调度构件的领域异常与稳定原因码。

原因码是可观测性契约（对齐 NFR-009「阻塞态必带原因码」口径），
调用方与测试按常量引用，不匹配异常文案。
"""

REASON_ILLEGAL_TRANSITION = "illegal_transition"
REASON_TERMINAL_STATE = "terminal_state"
REASON_DUPLICATE_COMPLETION = "duplicate_completion"
REASON_TASK_NOT_FOUND = "task_not_found"
REASON_DUPLICATE_TASK = "duplicate_task"
REASON_INVALID_TASK_ID = "invalid_task_id"
REASON_INVALID_TASK = "invalid_task"
REASON_DEPENDENCY_NOT_READY = "dependency_not_ready"
REASON_DEPENDENCY_NOT_FOUND = "dependency_not_found"
REASON_DEPENDENCY_CYCLE = "dependency_cycle"
REASON_WORKER_NOT_FOUND = "worker_not_found"
REASON_IDENTITY_NOT_ACTIVE = "identity_not_active"
REASON_INVALID_WORKER_ID = "invalid_worker_id"
REASON_WORKER_MISMATCH = "worker_mismatch"
REASON_BLOCKED_METADATA_MISSING = "blocked_metadata_missing"
REASON_BLOCK_REASON_INVALID = "block_reason_invalid"
REASON_PROJECT_CAPACITY = "project_capacity_exceeded"
REASON_PLATFORM_CAPACITY = "platform_capacity_exceeded"
REASON_TASK_STORE_ERROR = "task_store_error"
REASON_ARTIFACT_UNBOUND = "artifact_unbound"

REASON_CODES = (
    REASON_ILLEGAL_TRANSITION,
    REASON_TERMINAL_STATE,
    REASON_DUPLICATE_COMPLETION,
    REASON_TASK_NOT_FOUND,
    REASON_DUPLICATE_TASK,
    REASON_INVALID_TASK_ID,
    REASON_INVALID_TASK,
    REASON_DEPENDENCY_NOT_READY,
    REASON_DEPENDENCY_NOT_FOUND,
    REASON_DEPENDENCY_CYCLE,
    REASON_WORKER_NOT_FOUND,
    REASON_IDENTITY_NOT_ACTIVE,
    REASON_INVALID_WORKER_ID,
    REASON_WORKER_MISMATCH,
    REASON_BLOCKED_METADATA_MISSING,
    REASON_BLOCK_REASON_INVALID,
    REASON_PROJECT_CAPACITY,
    REASON_PLATFORM_CAPACITY,
    REASON_TASK_STORE_ERROR,
    REASON_ARTIFACT_UNBOUND,
)


class TaskError(Exception):
    """任务构件统一异常，携带稳定原因码与结构化证据。"""

    def __init__(self, reason, message="", **details):
        self.reason = reason
        self.details = details
        self.message = message or reason
        super().__init__("%s: %s" % (reason, self.message))


class TaskStoreError(TaskError):
    """任务存储读写失败。"""

    def __init__(self, message="", **details):
        super().__init__(REASON_TASK_STORE_ERROR, message, **details)