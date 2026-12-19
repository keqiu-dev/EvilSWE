"""记忆构件的领域异常与稳定原因码。"""

REASON_INVALID_ENTRY = "memory_invalid_entry"
REASON_UNKNOWN_LAYER = "memory_unknown_layer"
REASON_NAMESPACE_MISMATCH = "memory_namespace_mismatch"
REASON_UNBOUND_ENTRY = "memory_unbound_entry"
REASON_INVALID_STATUS = "memory_invalid_status"
REASON_INVALID_SOURCE = "memory_invalid_source"
REASON_INVALID_NAMESPACE = "memory_invalid_namespace"
REASON_SCOPE_DENIED = "memory_scope_denied"
REASON_STORE_ERROR = "memory_store_error"
REASON_CONFIG_ERROR = "memory_config_error"
REASON_INVALID_CONFLICT_TARGET = "memory_invalid_conflict_target"

REASON_CODES = (
    REASON_INVALID_ENTRY,
    REASON_UNKNOWN_LAYER,
    REASON_NAMESPACE_MISMATCH,
    REASON_UNBOUND_ENTRY,
    REASON_INVALID_STATUS,
    REASON_INVALID_SOURCE,
    REASON_INVALID_NAMESPACE,
    REASON_SCOPE_DENIED,
    REASON_STORE_ERROR,
    REASON_CONFIG_ERROR,
    REASON_INVALID_CONFLICT_TARGET,
)


class MemoryError(Exception):
    """记忆构件统一异常，携带稳定原因码与结构化证据。"""

    def __init__(self, reason, message="", **details):
        self.reason = reason
        self.details = details
        self.message = message or reason
        super().__init__("%s: %s" % (reason, self.message))


class MemoryStoreError(MemoryError):
    """记忆存储读写失败（不可读 / 原子写失败）。"""


class MemoryConfigError(MemoryError):
    """记忆模型配置非法（缺失、结构不符、层级/命名空间不一致）。"""