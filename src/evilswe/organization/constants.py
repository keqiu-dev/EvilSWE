"""组织构件的稳定常量（状态、对象类型、原因码、默认上限）。"""

import os

REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
DEFAULT_CONFIG_PATH = os.path.join(REPO_ROOT, "config", "organization-model.json")

KIND_DEPARTMENT = "department"
KIND_GROUP = "group"
KINDS = (KIND_DEPARTMENT, KIND_GROUP)

STATUS_ACTIVE = "active"
STATUS_REVOKED = "revoked"
STATUSES = (STATUS_ACTIVE, STATUS_REVOKED)

ACTION_CREATE = "create"
ACTION_ADJUST = "adjust"
ACTION_REVOKE = "revoke"
ACTION_ASSIGN_LEAD = "assign_lead"
ACTION_EXPIRE = "expire"

# identity 的 department/role 为单值属性（NFR-004 不可改核），多组织并存时按策略处置：
CONFLICT_OVERWRITE = "overwrite"   # 最后写入者生效，冲突记入操作日志 conflicts 并可由 attribute_conflicts() 查询
CONFLICT_REJECT = "reject"         # 检测到并存占用即拒绝，原因码 identity_attribute_conflict
CONFLICT_POLICIES = (CONFLICT_OVERWRITE, CONFLICT_REJECT)

REASON_EXPIRED = "expired"

DEFAULT_MEMBER_LIMIT = 8
DEFAULT_ACTOR = "kernel"
SYSTEM_ACTOR = "organization"

# 通用且路径安全的 ID 形态：<kind 前缀>_<slug>。类型前缀的合法集合由 catalog
# （config/organization-model.json）声明，避免 constants 与配置双源真值。
OBJECT_ID_PATTERN = r"^[a-z][a-z0-9]*_[a-z0-9][a-z0-9_-]*$"
SUPPORTED_FIELD_TYPES = ("string", "integer", "number", "boolean", "list", "object")