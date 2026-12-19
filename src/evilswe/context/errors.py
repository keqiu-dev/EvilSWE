"""上下文构件的领域异常与稳定原因码。"""

REASON_CROSS_PROJECT_DENIED = "context_cross_project_denied"
REASON_INVALID_CONTEXT = "context_invalid_context"
REASON_INVALID_TASK = "context_invalid_task"
REASON_SNAPSHOT_CORRUPT = "context_snapshot_corrupt"
REASON_STORE_ERROR = "context_store_error"
REASON_CONFIG_ERROR = "context_config_error"

REASON_CODES = (
    REASON_CROSS_PROJECT_DENIED,
    REASON_INVALID_CONTEXT,
    REASON_INVALID_TASK,
    REASON_SNAPSHOT_CORRUPT,
    REASON_STORE_ERROR,
    REASON_CONFIG_ERROR,
)


class ContextError(Exception):
    """上下文构件统一异常，携带稳定原因码与结构化证据。"""

    def __init__(self, reason, message="", **details):
        self.reason = reason
        self.details = details
        self.message = message or reason
        super().__init__("%s: %s" % (reason, self.message))


class ContextConfigError(ContextError):
    """上下文模型配置非法（缺失、结构不符、区块/裁剪声明不一致）。"""


class ContextStoreError(ContextError):
    """上下文快照存储读写失败（不可读 / 原子写失败）。"""
