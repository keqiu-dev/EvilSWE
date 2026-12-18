"""持久化构件的领域异常与稳定原因码。"""

REASON_STORE_ERROR = "persistence_store_error"
REASON_INVALID_PERSISTENCE_RECORD = "invalid_persistence_record"
REASON_INVALID_ARTIFACT = "invalid_artifact"
REASON_ARTIFACT_UNBOUND = "artifact_unbound"
REASON_CHECKPOINT_CORRUPT = "checkpoint_corrupt"
REASON_INVALID_CHECKPOINT_INTERVAL = "invalid_checkpoint_interval"

REASON_CODES = (
    REASON_STORE_ERROR,
    REASON_INVALID_PERSISTENCE_RECORD,
    REASON_INVALID_ARTIFACT,
    REASON_ARTIFACT_UNBOUND,
    REASON_CHECKPOINT_CORRUPT,
    REASON_INVALID_CHECKPOINT_INTERVAL,
)


class PersistenceError(Exception):
    """持久化构件统一异常，携带稳定原因码与结构化证据。"""

    def __init__(self, reason, message="", **details):
        self.reason = reason
        self.details = details
        self.message = message or reason
        super().__init__("%s: %s" % (reason, self.message))