"""五层持久化记忆构件的稳定常量（层级、状态、来源、命名空间）。

层级与命名空间的映射、召回权重与黑板消息沉淀规则由 `config/memory-model.json`
声明（NFR-004 扩展点），本文件只保留不随策略变化的闭集：层名、状态、来源类型、
命名空间前缀与 ID 形态，以及配置缺失时的兜底默认值。
"""

import os

from ..persistence.constants import SCHEMA_VERSION, STATE_FILE_NAME

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
DEFAULT_CONFIG_PATH = os.path.join(REPO_ROOT, "config", "memory-model.json")

# ---- 五层记忆（SRS §5.3）----
LAYER_PERSONAL = "personal"
LAYER_GROUP = "group"
LAYER_DEPARTMENT = "department"
LAYER_PROJECT = "project"
LAYER_ORGANIZATION = "organization"

LAYERS = (
    LAYER_PERSONAL,
    LAYER_GROUP,
    LAYER_DEPARTMENT,
    LAYER_PROJECT,
    LAYER_ORGANIZATION,
)

# ---- 单库多命名空间（ADR-0004 方案 A）：五层各一命名空间 ----
NAMESPACE_PREFIX = "memory_"
NAMESPACE_PERSONAL = "memory_personal"
NAMESPACE_GROUP = "memory_group"
NAMESPACE_DEPARTMENT = "memory_department"
NAMESPACE_PROJECT = "memory_project"
NAMESPACE_ORGANIZATION = "memory_organization"

MEMORY_NAMESPACES = (
    NAMESPACE_PERSONAL,
    NAMESPACE_GROUP,
    NAMESPACE_DEPARTMENT,
    NAMESPACE_PROJECT,
    NAMESPACE_ORGANIZATION,
)

# ---- 有效状态（不物理删除，保留可追溯）----
STATUS_VALID = "valid"
STATUS_EXPIRED = "expired"
STATUS_SUPERSEDED = "superseded"
STATUSES = (STATUS_VALID, STATUS_EXPIRED, STATUS_SUPERSEDED)

# ---- 来源类型（四类写入通道）----
SOURCE_KIND_WORK_RECORD = "work_record"
SOURCE_KIND_BLACKBOARD_DECISION = "blackboard_decision"
SOURCE_KIND_BLACKBOARD_KNOWLEDGE = "blackboard_knowledge"
SOURCE_KIND_BLACKBOARD_RESULT = "blackboard_result"
SOURCE_KIND_ARTIFACT = "artifact"
SOURCE_KIND_ORGANIZATION_REGISTRATION = "organization_registration"

SOURCE_KINDS = (
    SOURCE_KIND_WORK_RECORD,
    SOURCE_KIND_BLACKBOARD_DECISION,
    SOURCE_KIND_BLACKBOARD_KNOWLEDGE,
    SOURCE_KIND_BLACKBOARD_RESULT,
    SOURCE_KIND_ARTIFACT,
    SOURCE_KIND_ORGANIZATION_REGISTRATION,
)

# ---- 范围类型（归属校验：存储层强制，NFR-008）----
SCOPE_KIND_WORKER = "worker"
SCOPE_KIND_GROUP = "group"
SCOPE_KIND_DEPARTMENT = "department"
SCOPE_KIND_PROJECT = "project"
SCOPE_KIND_ORGANIZATION = "organization"
SCOPE_KINDS = (
    SCOPE_KIND_WORKER,
    SCOPE_KIND_GROUP,
    SCOPE_KIND_DEPARTMENT,
    SCOPE_KIND_PROJECT,
    SCOPE_KIND_ORGANIZATION,
)

# ---- ID 与动作 ----
ENTRY_ID_PREFIX = "m_"
ENTRY_ID_PATTERN = r"^m_[0-9a-f]{32}$"

ACTION_CREATE = "create"
ACTION_EXPIRE = "expire"
ACTION_SUPERSEDE = "supersede"
ACTION_CONFLICT_FLAG = "conflict_flag"

# ---- 召回口径（nfr-baseline §4「记忆召回」行：top-20 P95 ≤1.5 s）----
DEFAULT_TOP_K = 20
DEFAULT_RECALL_P95_MS = 1500
DEFAULT_LAYER_WEIGHTS = {
    LAYER_PERSONAL: 5,
    LAYER_GROUP: 4,
    LAYER_DEPARTMENT: 3,
    LAYER_PROJECT: 2,
    LAYER_ORGANIZATION: 1,
}

# 类配置字段类型（与其它构件同口径的最小类型闭集）
SUPPORTED_FIELD_TYPES = ("string", "integer", "number", "boolean", "list", "object")