"""面向任务的上下文管理构件（Issue #26 / ADR-0005 方案 A 落地）。

按任务聚合「记忆召回 top-20 + 黑板事件流 + 任务文档 + 关键决策」四区块，
裁剪压力下决策硬保留（丢失 0）；快照随检查点通道写入 `context_snapshots`
命名空间（与持久化构件同一库文件、同一原子写纪律），跨会话凭快照重建
（checksum 校验失败回落重新组装）；失效/被取代记忆与绑定落后文档标记
obsolete 并默认排除；跨项目请求抛错拒绝（NFR-008，无部分上下文）；
新成员摘要为确定性模板渲染（无模型参与）。既有微核模块零改动（NFR-004）。
"""

from .catalog import ContextCatalog
from .constants import (
    BLOCKS,
    BLOCK_DECISIONS,
    BLOCK_DOCUMENTS,
    BLOCK_MEMORIES,
    BLOCK_TASK_EVENTS,
    DEFAULT_BUDGET_TOTAL_ENTRIES,
    DEFAULT_CONFIG_PATH,
    DEFAULT_DOCUMENT_KINDS,
    DEFAULT_PRUNING_ORDER,
    DEFAULT_TOP_K,
    NAMESPACE_CONTEXT_SNAPSHOTS,
    OBSOLETE_FLAG,
    SCHEMA_VERSION,
    SNAPSHOT_ID_PATTERN,
    SNAPSHOT_ID_PREFIX,
    SUMMARY_SECTIONS,
)
from .errors import (
    REASON_CODES,
    REASON_CONFIG_ERROR,
    REASON_CROSS_PROJECT_DENIED,
    REASON_INVALID_CONTEXT,
    REASON_INVALID_TASK,
    REASON_SNAPSHOT_CORRUPT,
    REASON_STORE_ERROR,
    ContextConfigError,
    ContextError,
    ContextStoreError,
)
from .manager import ContextManager
from .model import (
    context_checksum,
    is_stale,
    validate_binding_fields,
    validate_snapshot,
    validate_task_context,
)
from .store import ContextSnapshotStore

__all__ = [
    "BLOCKS",
    "BLOCK_DECISIONS",
    "BLOCK_DOCUMENTS",
    "BLOCK_MEMORIES",
    "BLOCK_TASK_EVENTS",
    "ContextCatalog",
    "ContextConfigError",
    "ContextError",
    "ContextManager",
    "ContextSnapshotStore",
    "ContextStoreError",
    "DEFAULT_BUDGET_TOTAL_ENTRIES",
    "DEFAULT_CONFIG_PATH",
    "DEFAULT_DOCUMENT_KINDS",
    "DEFAULT_PRUNING_ORDER",
    "DEFAULT_TOP_K",
    "NAMESPACE_CONTEXT_SNAPSHOTS",
    "OBSOLETE_FLAG",
    "REASON_CODES",
    "REASON_CONFIG_ERROR",
    "REASON_CROSS_PROJECT_DENIED",
    "REASON_INVALID_CONTEXT",
    "REASON_INVALID_TASK",
    "REASON_SNAPSHOT_CORRUPT",
    "REASON_STORE_ERROR",
    "SCHEMA_VERSION",
    "SNAPSHOT_ID_PATTERN",
    "SNAPSHOT_ID_PREFIX",
    "SUMMARY_SECTIONS",
    "context_checksum",
    "is_stale",
    "validate_binding_fields",
    "validate_snapshot",
    "validate_task_context",
]
