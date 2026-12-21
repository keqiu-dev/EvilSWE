"""成员交接构件的稳定常量（触发类型、包段落、状态机、时限口径）。

触发类型、包段落、流程状态与接手时限由 `config/handover-model.json` 声明
（NFR-004 扩展点）；本文件只保留不随策略变化的闭集与配置缺失时的兜底默认值，
以及跨模块共享的状态名 / 段落名 / 告警码。
"""

import os

from ..task.constants import STATUS_BLOCKED, STATUS_PAUSED, STATUS_RUNNING

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
DEFAULT_CONFIG_PATH = os.path.join(REPO_ROOT, "config", "handover-model.json")

SCHEMA_VERSION = 1

# ---- 交接包标识（ho_ + uuid4 hex）----
HANDOVER_ID_PREFIX = "ho_"
HANDOVER_ID_PATTERN = r"^ho_[0-9a-f]{32}$"

# ---- 离岗触发类型（任务 01 退出 / 暂停 / 调岗）----
TRIGGER_EXITED = "exited"
TRIGGER_PAUSED = "paused"
TRIGGER_REASSIGNED = "reassigned"
TRIGGER_TYPES = (TRIGGER_EXITED, TRIGGER_PAUSED, TRIGGER_REASSIGNED)

# ---- 交接包七类内容项（SRS HR-008 / 任务 11）----
SECTION_DESIGN_DECISIONS = "design_decisions"
SECTION_USER_FEEDBACK = "user_feedback"
SECTION_INTERFACE_CONTRACTS = "interface_contracts"
SECTION_IN_PROGRESS_TASKS = "in_progress_tasks"
SECTION_PERSONAL_MEMORY = "personal_memory"
SECTION_CONTEXT_SUMMARY = "context_summary"
SECTION_PERMISSIONS_TODO = "permissions_todo"

SECTION_NAMES = (
    SECTION_DESIGN_DECISIONS,
    SECTION_USER_FEEDBACK,
    SECTION_INTERFACE_CONTRACTS,
    SECTION_IN_PROGRESS_TASKS,
    SECTION_PERSONAL_MEMORY,
    SECTION_CONTEXT_SUMMARY,
    SECTION_PERMISSIONS_TODO,
)

# ---- 交接流程状态机 ----
STATUS_TRIGGERED = "triggered"
STATUS_PACKED = "packed"
STATUS_INCOMPLETE = "incomplete"
STATUS_BOUND = "bound"
STATUS_TRANSFERRED = "transferred"
STATUS_CONFIRMED = "confirmed"

STATUSES = (
    STATUS_TRIGGERED,
    STATUS_PACKED,
    STATUS_INCOMPLETE,
    STATUS_BOUND,
    STATUS_TRANSFERRED,
    STATUS_CONFIRMED,
)

# 允许迁移的闭集（catalog 配置必须与之一致，防止配置漂移产生不可达状态）
FLOW_TRANSITIONS = {
    STATUS_TRIGGERED: (STATUS_PACKED, STATUS_INCOMPLETE),
    STATUS_PACKED: (STATUS_INCOMPLETE, STATUS_BOUND),
    STATUS_INCOMPLETE: (STATUS_PACKED,),
    STATUS_BOUND: (STATUS_TRANSFERRED, STATUS_INCOMPLETE),
    STATUS_TRANSFERRED: (STATUS_CONFIRMED,),
    STATUS_CONFIRMED: (),
}

# ---- 进行中任务（交接包 in_progress_tasks 采集口径）----
IN_PROGRESS_STATUSES = (STATUS_RUNNING, STATUS_PAUSED, STATUS_BLOCKED)

# ---- 契约文档产物类型（接口约定内容项采集口径）----
INTERFACE_CONTRACT_KINDS = ("spec", "plan", "contract", "interface")

# ---- NFR-010 接手时限（分钟）----
DEFAULT_ACCEPT_LIMIT_MINUTES = 10

# ---- 告警码 ----
ALERT_ZERO_LOSS = "handover_zero_loss"
ALERT_INCOMPLETE = "handover_incomplete_package"
ALERT_TIMEOUT = "handover_accept_timeout"
ALERT_LEGACY_PERMISSION = "handover_legacy_permission_denied"
ALERT_TRANSFER_FAILED = "handover_transfer_failed"

# 配置字段类型闭集（与其它构件同口径）
SUPPORTED_FIELD_TYPES = ("string", "integer", "number", "boolean", "list", "object")