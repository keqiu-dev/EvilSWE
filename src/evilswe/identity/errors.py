"""领域异常与稳定原因码。

原因码是可观测性契约（NFR-009：阻塞态必带原因码），调用方与测试按常量引用，
不匹配异常文案。
"""

REASON_ILLEGAL_TRANSITION = "illegal_transition"
REASON_TERMINAL_STATE = "terminal_state"
REASON_INCOMPLETE_PROFILE = "incomplete_profile"
REASON_PENDING_OPERATION = "pending_operation"
REASON_ACTIVE_TASKS_PRESENT = "active_tasks_present"
REASON_HANDOVER_PENDING = "handover_pending"
REASON_IMMUTABLE_ATTRIBUTE = "immutable_attribute"
REASON_WORKER_NOT_FOUND = "worker_not_found"
REASON_DUPLICATE_WORKER = "duplicate_worker"
REASON_INVALID_ATTRIBUTE = "invalid_attribute"
REASON_INVALID_WORKER_ID = "invalid_worker_id"
REASON_CATALOG_INVALID = "catalog_invalid"
REASON_STORE_ERROR = "store_error"

REASON_CODES = (
    REASON_ILLEGAL_TRANSITION,
    REASON_TERMINAL_STATE,
    REASON_INCOMPLETE_PROFILE,
    REASON_PENDING_OPERATION,
    REASON_ACTIVE_TASKS_PRESENT,
    REASON_HANDOVER_PENDING,
    REASON_IMMUTABLE_ATTRIBUTE,
    REASON_WORKER_NOT_FOUND,
    REASON_DUPLICATE_WORKER,
    REASON_INVALID_ATTRIBUTE,
    REASON_INVALID_WORKER_ID,
    REASON_CATALOG_INVALID,
    REASON_STORE_ERROR,
)


class IdentityError(Exception):
    """身份与生命周期构件的统一异常，携带稳定原因码与结构化证据。"""

    def __init__(self, reason, message="", **details):
        self.reason = reason
        self.details = details
        self.message = message or reason
        super().__init__("%s: %s" % (reason, self.message))


class CatalogError(IdentityError):
    """属性目录配置非法。"""

    def __init__(self, message="", **details):
        super().__init__(REASON_CATALOG_INVALID, message, **details)


class StoreError(IdentityError):
    """档案存储读写失败（原子写不产生半写文件）。"""

    def __init__(self, message="", **details):
        super().__init__(REASON_STORE_ERROR, message, **details)