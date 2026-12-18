"""SOUL 表达与版本演进构件（K-003，M1 出口判据 ① SOUL 部分）。"""

from .catalog import BASELINE_SOUL_FIELDS, SoulFieldCatalog, SoulFieldSpec
from .constants import SOUL_REF_PREFIX, SOUL_SCHEMA_VERSION
from .errors import (
    REASON_CODES,
    SoulCatalogError,
    SoulError,
    SoulStoreError,
)

__all__ = [
    "BASELINE_SOUL_FIELDS",
    "SOUL_REF_PREFIX",
    "SOUL_SCHEMA_VERSION",
    "REASON_CODES",
    "SoulError",
    "SoulCatalogError",
    "SoulStoreError",
    "SoulFieldCatalog",
    "SoulFieldSpec",
]
