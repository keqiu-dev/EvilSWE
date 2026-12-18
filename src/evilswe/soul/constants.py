"""SOUL 构件共享常量（唯一来源）。

类型口径与身份属性目录共用同一来源（`identity.constants`），
保证「配置声明类型」在两个目录间不漂移。
"""

from ..identity.constants import SUPPORTED_ATTRIBUTE_TYPES

# 配置字段支持的值类型（与身份属性目录同口径）
SUPPORTED_FIELD_TYPES = SUPPORTED_ATTRIBUTE_TYPES

# SOUL 统一资源引用前缀（身份档案 soul.ref / 对黑板与记忆体系发布的版本号标识）
SOUL_REF_PREFIX = "soul://"

SOUL_SCHEMA_VERSION = 1

# SRS v1.0 §4.3 八要素基线字段：配置可新增字段，但不可删除这八项
BASELINE_SOUL_FIELDS = (
    "who_am_i",
    "professional_capabilities",
    "job_responsibilities",
    "accountable_outcomes",
    "work_standards",
    "completion_criteria",
    "help_channels",
    "escalation_items",
)

# git sha 解析链的环境变量兜底（显式参数 > 环境变量 > git rev-parse）
GIT_SHA_ENV_VAR = "EVILSWE_GIT_SHA"
