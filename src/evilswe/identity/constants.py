"""身份与生命周期构件的共享常量（唯一来源）。

放在独立模块，使 model / lifecycle / store 之间不产生循环导入。
"""

# 身份标识（唯一标识形态：wkr_ + uuid4 hex）
WORKER_ID_PREFIX = "wkr_"
WORKER_ID_PATTERN = r"^wkr_[0-9a-f]{32}$"

SCHEMA_VERSION = 1

# 六态生命周期状态（K-002：创建、启动、暂停、恢复、退出、回收）
STATUS_CREATED = "created"
STATUS_STARTED = "started"
STATUS_PAUSED = "paused"
STATUS_RESUMED = "resumed"
STATUS_EXITED = "exited"
STATUS_RECLAIMED = "reclaimed"

STATUSES = (
    STATUS_CREATED,
    STATUS_STARTED,
    STATUS_PAUSED,
    STATUS_RESUMED,
    STATUS_EXITED,
    STATUS_RECLAIMED,
)

# 回收是终态：此后任何迁移都被拒绝
TERMINAL_STATES = (STATUS_RECLAIMED,)

# Experience 任务索引条目的状态（明细字段由任务 03 扩展）
TASK_IN_PROGRESS = "in_progress"
TASK_DONE = "done"
TASK_PENDING_HANDOVER = "pending_handover"

TASK_STATUSES = (TASK_IN_PROGRESS, TASK_DONE, TASK_PENDING_HANDOVER)

# 属性目录支持的值类型
SUPPORTED_ATTRIBUTE_TYPES = ("string", "integer", "number", "boolean", "list", "object")