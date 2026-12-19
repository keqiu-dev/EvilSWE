"""公司组织可配置化构件：部门/工作小组、负责人机制、操作日志与临时小组到期撤销。

NFR-004：组织字段与初始清单由 `config/organization-model.json` 声明，
新增部门/小组只改配置并调用本构件 API，既有微核模块源码零改动。
"""

from .catalog import FieldSpec, KindSpec, OrganizationCatalog
from .constants import (
    ACTION_ADJUST,
    ACTION_ASSIGN_LEAD,
    ACTION_CREATE,
    ACTION_EXPIRE,
    ACTION_REVOKE,
    DEFAULT_CONFIG_PATH,
    DEFAULT_MEMBER_LIMIT,
    KIND_DEPARTMENT,
    KIND_GROUP,
    KINDS,
    REASON_EXPIRED,
    STATUS_ACTIVE,
    STATUS_REVOKED,
    STATUSES,
)
from .errors import (
    OrganizationConfigError,
    OrganizationError,
    OrganizationStoreError,
    REASON_CODES,
)
from .manager import OrganizationManager
from .model import OrganizationRecord, validate_record
from .store import JsonOrganizationStore, OrganizationStore

__all__ = [
    "ACTION_ADJUST",
    "ACTION_ASSIGN_LEAD",
    "ACTION_CREATE",
    "ACTION_EXPIRE",
    "ACTION_REVOKE",
    "DEFAULT_CONFIG_PATH",
    "DEFAULT_MEMBER_LIMIT",
    "FieldSpec",
    "JsonOrganizationStore",
    "KIND_DEPARTMENT",
    "KIND_GROUP",
    "KINDS",
    "KindSpec",
    "OrganizationCatalog",
    "OrganizationConfigError",
    "OrganizationError",
    "OrganizationManager",
    "OrganizationRecord",
    "OrganizationStore",
    "OrganizationStoreError",
    "REASON_CODES",
    "REASON_EXPIRED",
    "STATUS_ACTIVE",
    "STATUS_REVOKED",
    "STATUSES",
    "validate_record",
]