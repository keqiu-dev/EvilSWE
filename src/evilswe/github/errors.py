"""GitHub 网关构件的领域异常与稳定原因码（NFR-003：附原因码与依据）。"""

REASON_CONFIG_ERROR = "github_config_error"
REASON_INVALID_REQUEST = "github_invalid_request"
REASON_INVALID_RECORD = "github_invalid_record"
REASON_PERMISSION_DENIED = "github_permission_denied"
REASON_EMPTY_PERMISSION = "github_empty_permission"
REASON_WRITE_FORBIDDEN = "github_write_forbidden"
REASON_SCOPE_NOT_ALLOWED = "github_scope_not_allowed"
REASON_CREDENTIAL_INVALID = "github_credential_invalid"
REASON_CREDENTIAL_REQUIRED = "github_credential_required"
REASON_CREDENTIAL_EXPIRED = "github_credential_expired"
REASON_CREDENTIAL_REVOKED = "github_credential_revoked"
REASON_REPO_NOT_BOUND = "github_repo_not_bound"
REASON_REPO_ALREADY_BOUND = "github_repo_already_bound"
REASON_BINDING_UNBOUND = "github_binding_unbound"
REASON_NOT_FOUND = "github_not_found"
REASON_API_ERROR = "github_api_error"
REASON_GATEWAY_UNAVAILABLE = "github_gateway_unavailable"
REASON_EVIDENCE_UNBOUND = "github_evidence_unbound"
REASON_EVIDENCE_CORRUPT = "github_evidence_corrupt"
REASON_STORE_ERROR = "github_store_error"

REASON_CODES = (
    REASON_CONFIG_ERROR,
    REASON_INVALID_REQUEST,
    REASON_INVALID_RECORD,
    REASON_PERMISSION_DENIED,
    REASON_EMPTY_PERMISSION,
    REASON_WRITE_FORBIDDEN,
    REASON_SCOPE_NOT_ALLOWED,
    REASON_CREDENTIAL_INVALID,
    REASON_CREDENTIAL_REQUIRED,
    REASON_CREDENTIAL_EXPIRED,
    REASON_CREDENTIAL_REVOKED,
    REASON_REPO_NOT_BOUND,
    REASON_REPO_ALREADY_BOUND,
    REASON_BINDING_UNBOUND,
    REASON_NOT_FOUND,
    REASON_API_ERROR,
    REASON_GATEWAY_UNAVAILABLE,
    REASON_EVIDENCE_UNBOUND,
    REASON_EVIDENCE_CORRUPT,
    REASON_STORE_ERROR,
)


class GithubError(Exception):
    """GitHub 网关统一异常：稳定原因码 + 结构化依据（NFR-003）。"""

    def __init__(self, reason, message="", **details):
        self.reason = reason
        self.details = details
        self.message = message or reason
        super().__init__("%s: %s" % (reason, self.message))


class GithubConfigError(GithubError):
    """网关配置非法（缺失、结构不符、只读纪律被破）。"""


class GithubStoreError(GithubError):
    """绑定/凭据/留证存储读写失败（不可读或原子写失败）。"""


__all__ = [
    "GithubConfigError",
    "GithubError",
    "GithubStoreError",
    "REASON_API_ERROR",
    "REASON_BINDING_UNBOUND",
    "REASON_CODES",
    "REASON_CONFIG_ERROR",
    "REASON_CREDENTIAL_EXPIRED",
    "REASON_CREDENTIAL_INVALID",
    "REASON_CREDENTIAL_REQUIRED",
    "REASON_CREDENTIAL_REVOKED",
    "REASON_EMPTY_PERMISSION",
    "REASON_EVIDENCE_CORRUPT",
    "REASON_EVIDENCE_UNBOUND",
    "REASON_GATEWAY_UNAVAILABLE",
    "REASON_INVALID_RECORD",
    "REASON_INVALID_REQUEST",
    "REASON_NOT_FOUND",
    "REASON_PERMISSION_DENIED",
    "REASON_REPO_ALREADY_BOUND",
    "REASON_REPO_NOT_BOUND",
    "REASON_SCOPE_NOT_ALLOWED",
    "REASON_STORE_ERROR",
    "REASON_WRITE_FORBIDDEN",
]