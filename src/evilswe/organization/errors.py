"""组织构件异常与稳定原因码（NFR-009 可观测性口径）。"""

REASON_INVALID_OBJECT = "invalid_object"
REASON_INVALID_FIELD = "invalid_field"
REASON_DUPLICATE_OBJECT = "duplicate_object"
REASON_OBJECT_NOT_FOUND = "object_not_found"
REASON_ALREADY_REVOKED = "already_revoked"
REASON_HAS_ACTIVE_CHILDREN = "has_active_children"
REASON_LEAD_NOT_MEMBER = "lead_not_member"
REASON_MEMBER_NOT_FOUND = "member_not_found"
REASON_IDENTITY_SYNC_FAILED = "identity_sync_failed"
REASON_IDENTITY_ATTRIBUTE_CONFLICT = "identity_attribute_conflict"
REASON_INVALID_CONFIG = "invalid_config"
REASON_STORE_ERROR = "store_error"

REASON_CODES = (
    REASON_INVALID_OBJECT,
    REASON_INVALID_FIELD,
    REASON_DUPLICATE_OBJECT,
    REASON_OBJECT_NOT_FOUND,
    REASON_ALREADY_REVOKED,
    REASON_HAS_ACTIVE_CHILDREN,
    REASON_LEAD_NOT_MEMBER,
    REASON_MEMBER_NOT_FOUND,
    REASON_IDENTITY_SYNC_FAILED,
    REASON_IDENTITY_ATTRIBUTE_CONFLICT,
    REASON_INVALID_CONFIG,
    REASON_STORE_ERROR,
)


class OrganizationError(Exception):
    """组织构件统一异常，携带稳定原因码与结构化证据。"""

    def __init__(self, reason, message="", **details):
        self.reason = reason
        self.details = details
        self.message = message or reason
        super().__init__("%s: %s" % (reason, self.message))


class OrganizationConfigError(OrganizationError):
    """组织模型配置非法。"""

    def __init__(self, message="", **details):
        super().__init__(REASON_INVALID_CONFIG, message, **details)


class OrganizationStoreError(OrganizationError):
    """组织记录或操作日志读写失败（原子写不产生半写文件）。"""

    def __init__(self, message="", **details):
        super().__init__(REASON_STORE_ERROR, message, **details)