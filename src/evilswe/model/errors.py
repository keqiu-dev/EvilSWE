"""模型调用与权限核验构件的领域异常与稳定原因码。

原因码是可观测性契约：调用方与测试按常量引用，不匹配异常文案。
"""

REASON_MODEL_NOT_FOUND = "model_not_found"
REASON_MODEL_ATTRIBUTE_MISSING = "model_attribute_missing"
REASON_EMPTY_MODEL_LIST = "empty_model_list"
REASON_MODEL_NOT_GRANTED = "model_not_granted"

REASON_EMPTY_PERMISSION = "empty_permission"
REASON_INVALID_PERMISSION = "invalid_permission"
REASON_OPERATION_NOT_AUTHORIZED = "operation_not_authorized"
REASON_MODEL_NOT_AUTHORIZED = "model_not_authorized"
REASON_PROJECT_SCOPE_REQUIRED = "project_scope_required"
REASON_PROJECT_SCOPE_DENIED = "project_scope_denied"
REASON_TASK_SCOPE_REQUIRED = "task_scope_required"
REASON_TASK_SCOPE_DENIED = "task_scope_denied"

REASON_MODEL_CATALOG_INVALID = "model_catalog_invalid"
REASON_INVALID_INVOCATION = "invalid_invocation"

REASON_CREDENTIAL_INVALID = "credential_invalid"
REASON_CREDENTIAL_EXPIRED = "credential_expired"
REASON_CREDENTIAL_SCOPE_DENIED = "credential_scope_denied"
REASON_CREDENTIAL_WORKER_MISMATCH = "credential_worker_mismatch"
REASON_CREDENTIAL_REUSE = "credential_reuse"

REASON_PROVIDER_ERROR = "provider_error"
REASON_PROVIDER_TIMEOUT = "provider_timeout"

REASON_WORKER_NOT_FOUND = "worker_not_found"
REASON_MODEL_LEDGER_ERROR = "model_ledger_error"
REASON_LEDGER_ERROR = REASON_MODEL_LEDGER_ERROR

REASON_CODES = (
    REASON_MODEL_NOT_FOUND,
    REASON_MODEL_ATTRIBUTE_MISSING,
    REASON_EMPTY_MODEL_LIST,
    REASON_MODEL_NOT_GRANTED,
    REASON_EMPTY_PERMISSION,
    REASON_INVALID_PERMISSION,
    REASON_OPERATION_NOT_AUTHORIZED,
    REASON_MODEL_NOT_AUTHORIZED,
    REASON_PROJECT_SCOPE_REQUIRED,
    REASON_PROJECT_SCOPE_DENIED,
    REASON_TASK_SCOPE_REQUIRED,
    REASON_TASK_SCOPE_DENIED,
    REASON_MODEL_CATALOG_INVALID,
    REASON_INVALID_INVOCATION,
    REASON_CREDENTIAL_INVALID,
    REASON_CREDENTIAL_EXPIRED,
    REASON_CREDENTIAL_SCOPE_DENIED,
    REASON_CREDENTIAL_WORKER_MISMATCH,
    REASON_CREDENTIAL_REUSE,
    REASON_PROVIDER_ERROR,
    REASON_PROVIDER_TIMEOUT,
    REASON_WORKER_NOT_FOUND,
    REASON_MODEL_LEDGER_ERROR,
)

DENIAL_REASON_CODES = (
    REASON_MODEL_ATTRIBUTE_MISSING,
    REASON_EMPTY_MODEL_LIST,
    REASON_MODEL_NOT_GRANTED,
    REASON_EMPTY_PERMISSION,
    REASON_OPERATION_NOT_AUTHORIZED,
    REASON_MODEL_NOT_AUTHORIZED,
    REASON_PROJECT_SCOPE_REQUIRED,
    REASON_PROJECT_SCOPE_DENIED,
    REASON_TASK_SCOPE_REQUIRED,
    REASON_TASK_SCOPE_DENIED,
    REASON_CREDENTIAL_INVALID,
    REASON_CREDENTIAL_EXPIRED,
    REASON_CREDENTIAL_SCOPE_DENIED,
    REASON_CREDENTIAL_WORKER_MISMATCH,
    REASON_CREDENTIAL_REUSE,
)


class ModelError(Exception):
    """模型调用与权限核验构件的统一异常，携带稳定原因码与结构化证据。"""

    def __init__(self, reason, message="", **details):
        self.reason = reason
        self.message = message or reason
        self.details = dict(details)
        super().__init__("%s: %s" % (reason, self.message))


class ModelCatalogError(ModelError):
    """模型目录配置非法。"""

    def __init__(self, message="", **details):
        super().__init__(REASON_MODEL_CATALOG_INVALID, message, **details)


class ModelPermissionDenied(ModelError):
    """权限/模型授权核验拒绝（默认拒绝），已写入拒绝留证。"""


class ModelCredentialError(ModelError):
    """短期凭据核验拒绝（过期/越界/复用/非法），已写入拒绝留证。"""


class ModelLedgerError(ModelError):
    """调用记账 / 拒绝留证载荷非法或存储失败。"""

    def __init__(self, message="", **details):
        super().__init__(REASON_MODEL_LEDGER_ERROR, message, **details)