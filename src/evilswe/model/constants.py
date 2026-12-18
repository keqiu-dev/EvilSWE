"""模型调用与权限核验构件的共享常量（唯一来源）。"""

SCHEMA_VERSION = 1

CALL_ID_PREFIX = "mcl_"
CALL_ID_PATTERN = r"^mcl_[0-9a-f]{32}$"

DENIAL_ID_PREFIX = "dnl_"
DENIAL_ID_PATTERN = r"^dnl_[0-9a-f]{32}$"

EVIDENCE_ID_PREFIX = "evd_"
EVIDENCE_ID_PATTERN = r"^evd_[0-9a-f]{32}$"

CREDENTIAL_PREFIX = "cred_"

MODEL_ID_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,63}$"
SCOPE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"

DEFAULT_OPERATION = "invoke"
DEFAULT_CREDENTIAL_TTL_SECONDS = 300.0
CALL_WINDOW_SECONDS = 300.0

PRICE_UNIT = "per_1k_tokens"
COST_PRECISION = 6

STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
CALL_STATUSES = (STATUS_COMPLETED, STATUS_FAILED)

# NFR-007 成本台账核算粒度字段（每次调用必须齐全）
NFR_007_FIELDS = (
    "input_tokens",
    "output_tokens",
    "model",
    "input_price",
    "output_price",
    "duration_ms",
    "task_id",
    "worker_id",
    "project",
)

CALL_RECORD_FIELDS = (
    "call_id",
    "at",
    "status",
    "model",
    "provider",
    "input_tokens",
    "output_tokens",
    "input_price",
    "output_price",
    "unit",
    "cost",
    "duration_ms",
    "task_id",
    "worker_id",
    "project",
    "evidence_ref",
)

DENIAL_RECORD_FIELDS = (
    "denial_id",
    "at",
    "reason",
    "object",
    "requested_scope",
    "basis",
    "evidence_ref",
    "worker_id",
    "task_id",
    "project",
)