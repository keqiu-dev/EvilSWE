"""黑板构件的稳定常量（十类消息、空间类型、原因码、性能目标）。

消息类型的必填载荷由 `config/blackboard-model.json` 声明（NFR-004 扩展点），
本文件只保留不随策略变化的闭集：类型名、状态、原因码形态与 ID 形态。
"""

import os

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
DEFAULT_CONFIG_PATH = os.path.join(REPO_ROOT, "config", "blackboard-model.json")

# ---- 十类消息（SRS §5.1）----
KIND_TASK_PUBLISHED = "task_published"
KIND_TASK_CLAIMED = "task_claimed"
KIND_PROGRESS_REPORT = "progress_report"
KIND_DISCUSSION = "discussion"
KIND_KNOWLEDGE_SHARE = "knowledge_share"
KIND_RESULT_PUBLICATION = "result_publication"
KIND_INVITATION_COORDINATION = "invitation_coordination"
KIND_REVIEW_FEEDBACK = "review_feedback"
KIND_DECISION_RECORD = "decision_record"
KIND_USER_PARTICIPATION = "user_participation"

MESSAGE_KINDS = (
    KIND_TASK_PUBLISHED,
    KIND_TASK_CLAIMED,
    KIND_PROGRESS_REPORT,
    KIND_DISCUSSION,
    KIND_KNOWLEDGE_SHARE,
    KIND_RESULT_PUBLICATION,
    KIND_INVITATION_COORDINATION,
    KIND_REVIEW_FEEDBACK,
    KIND_DECISION_RECORD,
    KIND_USER_PARTICIPATION,
)

# ---- 空间类型 ----
SPACE_KIND_DEPARTMENT = "department"
SPACE_KIND_GROUP = "group"
SPACE_KIND_CROSS_DEPARTMENT = "cross_department"
SPACE_KINDS = (SPACE_KIND_DEPARTMENT, SPACE_KIND_GROUP, SPACE_KIND_CROSS_DEPARTMENT)

STATUS_ACTIVE = "active"
STATUS_ARCHIVED = "archived"
STATUSES = (STATUS_ACTIVE, STATUS_ARCHIVED)

# ---- 用户参与（NFR-009）----
ROLE_DISCUSSION = "discussion"
ROLE_DECISION_REQUEST = "decision_request"
USER_PARTICIPATION_ROLES = (ROLE_DISCUSSION, ROLE_DECISION_REQUEST)
USER_ACTOR_PREFIX = "user:"

# ---- 决策版本绑定（NFR-006）----
DECISION_REF_VERSION = "doc_version"
DECISION_REF_GIT_SHA = "git_sha"
DECISION_REF_AT = "at"
DECISION_REF_FIELDS = (DECISION_REF_VERSION, DECISION_REF_GIT_SHA, DECISION_REF_AT)

# ---- 用户决策请求三要素（NFR-009）----
DECISION_REQUEST_BLOCKED_REASON = "blocked_reason"
DECISION_REQUEST_WAITING_ON = "waiting_on"
DECISION_REQUEST_ATTEMPTED_PATHS = "attempted_paths"
DECISION_REQUEST_FIELDS = (
    DECISION_REQUEST_BLOCKED_REASON,
    DECISION_REQUEST_WAITING_ON,
    DECISION_REQUEST_ATTEMPTED_PATHS,
)

REVIEW_VERDICTS = ("pass", "reject", "needs_work")
PROGRESS_MIN = 0
PROGRESS_MAX = 100

# ---- 身份与 ID ----
SYSTEM_ACTOR = "blackboard"
DEFAULT_ACTOR = "kernel"

# `space_<org_id>`：部门/小组/协商空间同一形态，路径安全且可直接落文件
SPACE_ID_PATTERN = r"^space_[a-z0-9][a-z0-9_-]*$"
MESSAGE_ID_PATTERN = r"^msg_[0-9a-f]{32}$"
EVENT_ID_PATTERN = r"^event_[0-9a-f]{32}$"
OBJECT_ID_PATTERN = r"^[a-z][a-z0-9]*_[a-z0-9][a-z0-9_-]*$"

# ---- 存储布局（自持目录，不扩展 persistence 命名空间）----
SPACES_DIRNAME = "spaces"
JOURNAL_SUFFIX = ".jsonl"
METADATA_SUFFIX = ".json"
JOURNAL_LOCK_SUFFIX = ".lock"

# ---- 性能目标默认值（config/blackboard-model.json 可覆盖）----
DEFAULT_THROUGHPUT_TARGET = 50
DEFAULT_PRESENTATION_LATENCY_P95_MS = 2000
DEFAULT_LATENCY_SAMPLE_WINDOW = 500

SUPPORTED_FIELD_TYPES = ("string", "integer", "list", "object", "boolean")