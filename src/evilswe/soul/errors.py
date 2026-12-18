"""SOUL 构件领域异常与稳定原因码。

原因码是可观测性契约（对齐 NFR-009「阻塞态必带原因码」口径），
调用方与测试按常量引用，不匹配异常文案。
"""

REASON_SOUL_CATALOG_INVALID = "soul_catalog_invalid"
REASON_SOUL_STORE_ERROR = "soul_store_error"
REASON_INVALID_SOUL_FIELD = "invalid_soul_field"
REASON_INVALID_SOUL_DOCUMENT = "invalid_soul_document"
REASON_INVALID_WORKER_ID = "invalid_worker_id"
REASON_SOUL_NOT_FOUND = "soul_not_found"
REASON_DUPLICATE_SOUL = "duplicate_soul"
REASON_ANONYMOUS_OVERWRITE = "anonymous_overwrite"
REASON_MISSING_REVISION_META = "missing_revision_meta"
REASON_MISSING_GIT_SHA = "missing_git_sha"
REASON_SOUL_VERSION_NOT_FOUND = "soul_version_not_found"
REASON_SOUL_REF_MISMATCH = "soul_ref_mismatch"

REASON_CODES = (
    REASON_SOUL_CATALOG_INVALID,
    REASON_SOUL_STORE_ERROR,
    REASON_INVALID_SOUL_FIELD,
    REASON_INVALID_SOUL_DOCUMENT,
    REASON_INVALID_WORKER_ID,
    REASON_SOUL_NOT_FOUND,
    REASON_DUPLICATE_SOUL,
    REASON_ANONYMOUS_OVERWRITE,
    REASON_MISSING_REVISION_META,
    REASON_MISSING_GIT_SHA,
    REASON_SOUL_VERSION_NOT_FOUND,
    REASON_SOUL_REF_MISMATCH,
)


class SoulError(Exception):
    """SOUL 构件统一异常，携带稳定原因码与结构化证据。"""

    def __init__(self, reason, message="", **details):
        self.reason = reason
        self.details = details
        self.message = message or reason
        super().__init__("%s: %s" % (reason, self.message))


class SoulCatalogError(SoulError):
    """SOUL 字段目录配置非法。"""

    def __init__(self, message="", **details):
        super().__init__(REASON_SOUL_CATALOG_INVALID, message, **details)


class SoulStoreError(SoulError):
    """SOUL 版本链存储读写失败（原子写不产生半写文件）。"""

    def __init__(self, message="", **details):
        super().__init__(REASON_SOUL_STORE_ERROR, message, **details)
