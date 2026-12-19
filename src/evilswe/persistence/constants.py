"""持久化与检查点构件的共享常量（唯一来源）。"""

# 单库多命名空间（ADR-0004 方案 A）的库文件与 schema 版本
STATE_FILE_NAME = "evilswe-state.json"
SCHEMA_VERSION = 1

NAMESPACES = ("tasks", "artifacts", "work_records", "checkpoints")

# 检查点默认间隔与上限（docs/nfr-baseline.md NFR-001：检查点间隔 ≤60 s）
CHECKPOINT_INTERVAL_SECONDS = 60

# 产物绑定字段（NFR-006：git sha + 文档版本）
ARTIFACT_BINDING_FIELDS = ("git_sha", "doc_version")
GIT_SHA_PATTERN = r"^[0-9a-fA-F]{40}$"

ARTIFACT_ID_PREFIX = "art_"
WORK_RECORD_ID_PREFIX = "wr_"
CHECKPOINT_ID_PREFIX = "cp_"
CHECKPOINT_ID_PATTERN = r"^cp_[0-9]{12}$"