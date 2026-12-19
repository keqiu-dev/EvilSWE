"""任务级中断恢复构件的领域异常与稳定原因码。

原因码是可观测性契约（对齐 NFR-009「阻塞态必带原因码」口径），
调用方与测试按常量引用，不匹配异常文案。
"""

REASON_INVALID_RECOVERY_REQUEST = "invalid_recovery_request"
REASON_INVALID_STEP_REQUEST = "invalid_recovery_step_request"
REASON_INVALID_INTERRUPTION_REASON = "invalid_interruption_reason"
REASON_CHECKPOINT_UNAVAILABLE = "recovery_checkpoint_unavailable"
REASON_CHECKPOINT_CORRUPT = "recovery_checkpoint_corrupt"
REASON_IDENTITY_UNAVAILABLE = "recovery_identity_unavailable"
REASON_CAPACITY_EXHAUSTED = "recovery_capacity_exhausted"
REASON_TASK_STATE_INVALID = "recovery_task_state_invalid"
REASON_RECOVERY_NOT_AVAILABLE = "recovery_not_available"

REASON_CODES = (
    REASON_INVALID_RECOVERY_REQUEST,
    REASON_INVALID_STEP_REQUEST,
    REASON_INVALID_INTERRUPTION_REASON,
    REASON_CHECKPOINT_UNAVAILABLE,
    REASON_CHECKPOINT_CORRUPT,
    REASON_IDENTITY_UNAVAILABLE,
    REASON_CAPACITY_EXHAUSTED,
    REASON_TASK_STATE_INVALID,
    REASON_RECOVERY_NOT_AVAILABLE,
)


class RecoveryError(Exception):
    """恢复构件统一异常，携带稳定原因码与结构化证据。"""

    def __init__(self, reason, message="", **details):
        self.reason = reason
        self.details = details
        self.message = message or reason
        super().__init__("%s: %s" % (reason, self.message))

    def to_dict(self):
        return {
            "reason": self.reason,
            "message": self.message,
            "details": dict(self.details),
        }