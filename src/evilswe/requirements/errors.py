"""需求分析构件的领域异常与稳定原因码（NFR-003：异常附原因码与依据）。"""

REASON_CONFIG_ERROR = "requirements_config_error"
REASON_EMPTY_INPUT = "requirements_empty_input"
REASON_NO_EXPLICIT_ITEM = "requirements_no_explicit_item"
REASON_MISSING_BASIS = "requirements_missing_basis"
REASON_DIALOGUE_UNAVAILABLE = "requirements_dialogue_unavailable"
REASON_EMPTY_ANSWER = "requirements_empty_answer"
REASON_UNKNOWN_ISSUE = "requirements_unknown_issue"
REASON_INVALID_RECORD = "requirements_invalid_record"
REASON_NOT_FOUND = "requirements_not_found"
REASON_STORE_ERROR = "requirements_store_error"

REASON_CODES = (
    REASON_CONFIG_ERROR,
    REASON_EMPTY_INPUT,
    REASON_NO_EXPLICIT_ITEM,
    REASON_MISSING_BASIS,
    REASON_DIALOGUE_UNAVAILABLE,
    REASON_EMPTY_ANSWER,
    REASON_UNKNOWN_ISSUE,
    REASON_INVALID_RECORD,
    REASON_NOT_FOUND,
    REASON_STORE_ERROR,
)


class RequirementsError(Exception):
    """需求分析统一异常：稳定原因码 + 结构化依据（NFR-003）。"""

    def __init__(self, reason, message="", **details):
        self.reason = reason
        self.details = details
        self.message = message or reason
        super().__init__("%s: %s" % (reason, self.message))

    def to_dict(self):
        payload = {"reason": self.reason, "message": self.message}
        payload.update(self.details)
        return payload


class RequirementsConfigError(RequirementsError):
    """规则目录非法（缺失、结构不符、必需段为空、正则不可编译）。"""


class RequirementsStoreError(RequirementsError):
    """需求文档/对话/修订记录存储读写失败（不可读或原子写失败）。"""


__all__ = [
    "REASON_CODES",
    "REASON_CONFIG_ERROR",
    "REASON_DIALOGUE_UNAVAILABLE",
    "REASON_EMPTY_ANSWER",
    "REASON_EMPTY_INPUT",
    "REASON_INVALID_RECORD",
    "REASON_MISSING_BASIS",
    "REASON_NOT_FOUND",
    "REASON_NO_EXPLICIT_ITEM",
    "REASON_STORE_ERROR",
    "REASON_UNKNOWN_ISSUE",
    "RequirementsConfigError",
    "RequirementsError",
    "RequirementsStoreError",
]