"""黑板协作构件（Issue #22 / ADR-0005 方案 A）。

追加式事件日志是唯一事实来源：发布即追加一条不可变消息，群聊/看板/任务视图
全部由日志重放得到。既有微核零改动 —— 组织空间与任务表经公共 API 与组合钩子桥接。
"""

from .catalog import BlackboardCatalog, MessageKindSpec, SpaceKindSpec
from .constants import (
    DECISION_REF_FIELDS,
    DECISION_REQUEST_FIELDS,
    KIND_DECISION_RECORD,
    KIND_DISCUSSION,
    KIND_INVITATION_COORDINATION,
    KIND_KNOWLEDGE_SHARE,
    KIND_PROGRESS_REPORT,
    KIND_RESULT_PUBLICATION,
    KIND_REVIEW_FEEDBACK,
    KIND_TASK_CLAIMED,
    KIND_TASK_PUBLISHED,
    KIND_USER_PARTICIPATION,
    MESSAGE_KINDS,
    ROLE_DECISION_REQUEST,
    ROLE_DISCUSSION,
    SPACE_KINDS,
    SPACE_KIND_CROSS_DEPARTMENT,
    SPACE_KIND_DEPARTMENT,
    SPACE_KIND_GROUP,
    STATUS_ACTIVE,
    STATUS_ARCHIVED,
    USER_ACTOR_PREFIX,
)
from .errors import (
    BlackboardConfigError,
    BlackboardError,
    BlackboardStoreError,
    REASON_CODES,
)
from .model import (
    message_latency_ms,
    new_event_id,
    new_message_id,
    normalize_timestamp,
    parse_timestamp,
    space_id_for_object,
    utc_now_iso,
    validate_message,
    validate_space,
)
from .manager import BlackboardManager
from .integration import DecisionSyncHook, OrganizationSpaceSync, TaskBoardSync
from .projection import ChatProjection, LatencyTracker, chat_text
from .store import BlackboardStore

__all__ = [
    "BlackboardCatalog",
    "BlackboardStore",
    "BlackboardManager",
    "OrganizationSpaceSync",
    "TaskBoardSync",
    "DecisionSyncHook",
    "ChatProjection",
    "LatencyTracker",
    "chat_text",
    "MessageKindSpec",
    "SpaceKindSpec",
    "BlackboardError",
    "BlackboardConfigError",
    "BlackboardStoreError",
    "REASON_CODES",
    "MESSAGE_KINDS",
    "SPACE_KINDS",
    "SPACE_KIND_DEPARTMENT",
    "SPACE_KIND_GROUP",
    "SPACE_KIND_CROSS_DEPARTMENT",
    "STATUS_ACTIVE",
    "STATUS_ARCHIVED",
    "KIND_TASK_PUBLISHED",
    "KIND_TASK_CLAIMED",
    "KIND_PROGRESS_REPORT",
    "KIND_DISCUSSION",
    "KIND_KNOWLEDGE_SHARE",
    "KIND_RESULT_PUBLICATION",
    "KIND_INVITATION_COORDINATION",
    "KIND_REVIEW_FEEDBACK",
    "KIND_DECISION_RECORD",
    "KIND_USER_PARTICIPATION",
    "ROLE_DISCUSSION",
    "ROLE_DECISION_REQUEST",
    "USER_ACTOR_PREFIX",
    "DECISION_REF_FIELDS",
    "DECISION_REQUEST_FIELDS",
    "validate_message",
    "validate_space",
    "space_id_for_object",
    "new_message_id",
    "new_event_id",
    "normalize_timestamp",
    "parse_timestamp",
    "utc_now_iso",
    "message_latency_ms",
]