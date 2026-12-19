"""黑板构件异常与稳定原因码（NFR-009 可观测性口径）。"""

REASON_INVALID_MESSAGE = "invalid_message"
REASON_INVALID_PAYLOAD = "invalid_payload"
REASON_INVALID_SPACE = "invalid_space"
REASON_INVALID_ACTOR = "invalid_actor"
REASON_UNKNOWN_KIND = "unknown_kind"
REASON_SPACE_NOT_FOUND = "space_not_found"
REASON_DUPLICATE_SPACE = "duplicate_space"
REASON_NOT_AUTHORIZED = "not_authorized"
REASON_SPACE_ARCHIVED = "space_archived"
REASON_INVALID_CONFIG = "invalid_config"
REASON_STORE_ERROR = "store_error"
REASON_SYNC_FAILED = "sync_failed"

REASON_CODES = (
    REASON_INVALID_MESSAGE,
    REASON_INVALID_PAYLOAD,
    REASON_INVALID_SPACE,
    REASON_INVALID_ACTOR,
    REASON_UNKNOWN_KIND,
    REASON_SPACE_NOT_FOUND,
    REASON_DUPLICATE_SPACE,
    REASON_NOT_AUTHORIZED,
    REASON_SPACE_ARCHIVED,
    REASON_INVALID_CONFIG,
    REASON_STORE_ERROR,
    REASON_SYNC_FAILED,
)


class BlackboardError(Exception):
    """黑板构件统一异常，携带稳定原因码与结构化证据。"""

    def __init__(self, reason, message="", **details):
        self.reason = reason
        self.details = details
        self.message = message or reason
        super().__init__("%s: %s" % (reason, self.message))


class BlackboardConfigError(BlackboardError):
    """黑板模型配置非法。"""

    def __init__(self, message="", **details):
        super().__init__(REASON_INVALID_CONFIG, message, **details)


class BlackboardStoreError(BlackboardError):
    """空间元数据或消息日志读写失败（原子写不产生半写文件）。"""

    def __init__(self, message="", **details):
        super().__init__(REASON_STORE_ERROR, message, **details)