"""GitHub 只读网关的稳定常量（操作闭集、命名空间、ID 形态、状态闭集）。

操作闭集、凭据窗口、API 口径与留证规则由 `config/github-gateway.json` 声明
（NFR-004 扩展点）；本文件只保留不随策略变化的闭集：命名空间、ID 形态、
状态与 ref 类型，以及配置缺失时的兜底默认值。
"""

import os

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
DEFAULT_CONFIG_PATH = os.path.join(REPO_ROOT, "config", "github-gateway.json")

# ---- 命名空间（与持久化构件同库，自带存储承载；NFR-006 原子写纪律）----
NAMESPACE_GITHUB_GRANTS = "github_credentials"
NAMESPACE_GITHUB_BINDINGS = "github_bindings"
NAMESPACE_GITHUB_EVIDENCE = "github_read_evidence"

GITHUB_NAMESPACES = (
    NAMESPACE_GITHUB_GRANTS,
    NAMESPACE_GITHUB_BINDINGS,
    NAMESPACE_GITHUB_EVIDENCE,
)

# ---- 操作闭集（GH-001~GH-003 只读四类；写操作在本任务恒拒）----
OP_READ_FILE = "read_file"
OP_READ_TREE = "read_tree"
OP_READ_COMMIT = "read_commit"

READ_OPERATIONS = (OP_READ_FILE, OP_READ_TREE, OP_READ_COMMIT)

OP_BRANCH_WRITE = "branch_write"
OP_PULL_REQUEST = "pull_request"
OP_MERGE = "merge"

FORBIDDEN_WRITE_OPERATIONS = (OP_BRANCH_WRITE, OP_PULL_REQUEST, OP_MERGE)

# ---- 凭据范围（NFR-008：绑定仓只读起步）----
SCOPE_READ = "repo:read"
SCOPE_WRITE = "repo:write"
ALLOWED_SCOPES = (SCOPE_READ,)

DEFAULT_TTL_SECONDS = 900
MAX_TTL_SECONDS = 3600

# ---- 绑定状态闭集 ----
STATUS_ACTIVE = "active"
STATUS_UNBOUND = "unbound"
BINDING_STATUSES = (STATUS_ACTIVE, STATUS_UNBOUND)

# ---- ref 类型（GH-003：指定 commit 与分支/标签读取区分留证）----
REF_KIND_COMMIT = "commit"
REF_KIND_BRANCH = "branch"
REF_KINDS = (REF_KIND_COMMIT, REF_KIND_BRANCH)

# ---- ID 形态 ----
GRANT_ID_PREFIX = "ghgrant_"
GRANT_ID_PATTERN = r"^ghgrant_[0-9a-f]{32}$"
BINDING_ID_PREFIX = "ghbind_"
BINDING_ID_PATTERN = r"^ghbind_[0-9a-f]{32}$"
EVIDENCE_ID_PREFIX = "ghread_"
EVIDENCE_ID_PATTERN = r"^ghread_[0-9a-f]{32}$"

# ---- 留证抽样（验收：抽样 ≥20 条可查）----
DEFAULT_SAMPLE_SIZE = 20
DEFAULT_MAX_TREE_ENTRIES = 1000
DEFAULT_MEMORY_LAYER = "project"
DEFAULT_MEMORY_SOURCE_KIND = "artifact"

SCHEMA_VERSION = 1