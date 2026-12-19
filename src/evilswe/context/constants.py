"""面向任务的上下文构件的稳定常量（区块、快照 ID、命名空间、默认预算）。

区块来源、预算配比、优先级权重、裁剪顺序、过期判据与项目隔离开关由
`config/context-model.json` 声明（NFR-004 扩展点），本文件只保留不随策略
变化的闭集：区块名、快照命名空间与 ID 形态，以及配置缺失时的兜底默认值。
"""

import os

from ..persistence.constants import STATE_FILE_NAME

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
DEFAULT_CONFIG_PATH = os.path.join(REPO_ROOT, "config", "context-model.json")

# ---- 四区块（SRS §5.4：按任务获取相关知识 = 记忆 + 黑板事件 + 任务文档 + 关键决策）----
BLOCK_DECISIONS = "decisions"
BLOCK_TASK_EVENTS = "task_events"
BLOCK_MEMORIES = "memories"
BLOCK_DOCUMENTS = "documents"

BLOCKS = (BLOCK_DECISIONS, BLOCK_TASK_EVENTS, BLOCK_DOCUMENTS, BLOCK_MEMORIES)

# ---- 快照命名空间（ADR-0004 方案 A：与 checkpoints 同库，自带存储承载）----
NAMESPACE_CONTEXT_SNAPSHOTS = "context_snapshots"

# ---- 过期标记 ----
OBSOLETE_FLAG = "obsolete"

# ---- 快照 ID 形态 ----
SNAPSHOT_ID_PREFIX = "ctxsnap_"
SNAPSHOT_ID_PATTERN = r"^ctxsnap_[0-9]{12}$"

# ---- 召回口径（消费任务 09 recall top-20）----
DEFAULT_TOP_K = 20

# ---- 裁剪与预算默认值 ----
DEFAULT_BUDGET_TOTAL_ENTRIES = 40
DEFAULT_PRUNING_ORDER = (BLOCK_MEMORIES, BLOCK_TASK_EVENTS, BLOCK_DOCUMENTS)

# ---- 文档类闭集兜底（文档区块只聚合文档类产物）----
DEFAULT_DOCUMENT_KINDS = ("spec", "plan", "task", "doc", "design")

# ---- 摘要五段（SRS §5.4 ⑤：新成员快速了解已有工作）----
SUMMARY_SECTIONS = ("目标", "进展", "关键决策", "待办", "未决问题")

SCHEMA_VERSION = 1
