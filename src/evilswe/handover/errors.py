"""成员交接构件的领域异常与稳定原因码。"""

REASON_INVALID_TRIGGER = "handover_invalid_trigger"
REASON_INVALID_STATE = "handover_invalid_state"
REASON_INCOMPLETE = "handover_incomplete"
REASON_UNBOUND = "handover_unbound"
REASON_INVALID_PACKAGE = "handover_invalid_package"
REASON_CHECKSUM_MISMATCH = "handover_checksum_mismatch"
REASON_CONFIG_ERROR = "handover_config_error"
REASON_STORE_ERROR = "handover_store_error"
REASON_PERMISSION_DENIED = "handover_permission_denied"
REASON_INVALID_WORKER = "handover_invalid_worker"
REASON_TIMING_UNAVAILABLE = "handover_timing_unavailable"
REASON_NOT_FOUND = "handover_not_found"
REASON_IDENTITY_UNAVAILABLE = "handover_identity_unavailable"
REASON_ORGANIZATION_SYNC_FAILED = "handover_organization_sync_failed"
REASON_TRANSFER_FAILED = "handover_transfer_failed"

REASON_CODES = (
    REASON_INVALID_TRIGGER,
    REASON_INVALID_STATE,
    REASON_INCOMPLETE,
    REASON_UNBOUND,
    REASON_INVALID_PACKAGE,
    REASON_CHECKSUM_MISMATCH,
    REASON_CONFIG_ERROR,
    REASON_STORE_ERROR,
    REASON_PERMISSION_DENIED,
    REASON_INVALID_WORKER,
    REASON_TIMING_UNAVAILABLE,
    REASON_NOT_FOUND,
    REASON_IDENTITY_UNAVAILABLE,
    REASON_ORGANIZATION_SYNC_FAILED,
    REASON_TRANSFER_FAILED,
)


class HandoverError(Exception):
    """成员交接构件统一异常，携带稳定原因码与结构化证据。"""

    def __init__(self, reason, message="", **details):
        self.reason = reason
        self.details = details
        self.message = message or reason
        super().__init__("%s: %s" % (reason, self.message))


class HandoverStoreError(HandoverError):
    """交接包存储读写失败（不可读 / 原子写失败 / 校验失败）。"""


class HandoverConfigError(HandoverError):
    """交接模型配置非法（缺字段、闭集不一致、时限非法）。"""