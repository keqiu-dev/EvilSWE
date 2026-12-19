"""任务管理与调度构件的共享常量（唯一来源）。

放在独立模块，使 model / lifecycle / scheduler / store 之间不产生循环导入。
数值容量上限引用 docs/nfr-baseline.md §1 口径（单项目并行 Worker ≤8、
平台并行任务上限 ≤32 含排队中与运行中的任务对象）。
"""

# 任务标识形态：tsk_ + uuid4 hex
TASK_ID_PREFIX = "tsk_"
TASK_ID_PATTERN = r"^tsk_[0-9a-f]{32}$"

SCHEMA_VERSION = 1

# 七态生命周期：创建 / 待认领 / 执行中 / 暂停 / 阻塞 / 完成 / 失败
STATUS_CREATED = "created"
STATUS_PENDING_CLAIM = "pending_claim"
STATUS_RUNNING = "running"
STATUS_PAUSED = "paused"
STATUS_BLOCKED = "blocked"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"

STATUSES = (
    STATUS_CREATED,
    STATUS_PENDING_CLAIM,
    STATUS_RUNNING,
    STATUS_PAUSED,
    STATUS_BLOCKED,
    STATUS_COMPLETED,
    STATUS_FAILED,
)

# 终态：completed / failed 之后任何迁移都被拒绝
TERMINAL_STATES = (STATUS_COMPLETED, STATUS_FAILED)

# 活动任务对象状态：计入平台任务对象容量（含排队与运行中）
ACTIVE_OBJECT_STATES = (
    STATUS_PENDING_CLAIM,
    STATUS_RUNNING,
    STATUS_PAUSED,
    STATUS_BLOCKED,
)

DEFAULT_PRIORITY = 0

# 容量上限（NFR 基线 §1；实现按常量引用，不复制数值到文档）
MAX_PROJECT_RUNNING = 8
MAX_PLATFORM_OBJECTS = 32

# 阻塞原因码闭集（NFR-009：阻塞态必带原因码与责任部门）
BLOCK_REASON_WAITING_DEPENDENCY = "waiting_dependency"
BLOCK_REASON_AWAITING_HUMAN_DECISION = "awaiting_human_decision"
BLOCK_REASON_RESOURCE_EXHAUSTED = "resource_exhausted"
BLOCK_REASON_TOOL_FAILURE = "tool_failure"
BLOCK_REASON_EXTERNAL_DEPENDENCY = "external_dependency"
BLOCK_REASON_PERMISSION_REQUIRED = "permission_required"
BLOCK_REASON_IDENTITY_UNAVAILABLE = "identity_unavailable"
# 任务级中断恢复（任务 06 / Issue #18）：恢复编排无法继续时的稳定原因码
BLOCK_REASON_INTERRUPTION_RECOVERY = "interruption_recovery"
BLOCK_REASON_CHECKPOINT_UNAVAILABLE = "checkpoint_unavailable"

BLOCK_REASON_CODES = (
    BLOCK_REASON_WAITING_DEPENDENCY,
    BLOCK_REASON_AWAITING_HUMAN_DECISION,
    BLOCK_REASON_RESOURCE_EXHAUSTED,
    BLOCK_REASON_TOOL_FAILURE,
    BLOCK_REASON_EXTERNAL_DEPENDENCY,
    BLOCK_REASON_PERMISSION_REQUIRED,
    BLOCK_REASON_IDENTITY_UNAVAILABLE,
    BLOCK_REASON_INTERRUPTION_RECOVERY,
    BLOCK_REASON_CHECKPOINT_UNAVAILABLE,
)

# 原因码 → 责任部门映射（constants 单一来源）
REASON_DEPARTMENTS = {
    BLOCK_REASON_WAITING_DEPENDENCY: "project",
    BLOCK_REASON_AWAITING_HUMAN_DECISION: "project",
    BLOCK_REASON_RESOURCE_EXHAUSTED: "operations",
    BLOCK_REASON_TOOL_FAILURE: "operations",
    BLOCK_REASON_EXTERNAL_DEPENDENCY: "operations",
    BLOCK_REASON_PERMISSION_REQUIRED: "operations",
    BLOCK_REASON_IDENTITY_UNAVAILABLE: "hr",
    BLOCK_REASON_INTERRUPTION_RECOVERY: "operations",
    BLOCK_REASON_CHECKPOINT_UNAVAILABLE: "operations",
}

# 调度背压事件原因
BACKPRESSURE_PROJECT_LIMIT = "project_capacity_exceeded"
BACKPRESSURE_PLATFORM_LIMIT = "platform_capacity_exceeded"