"""统一时间源（UTC ISO-8601）。

独立成模块以避免 model 与 lifecycle 之间的循环导入。
"""

from datetime import datetime, timezone


def utc_now():
    """返回秒级精度的 UTC ISO-8601 时间戳。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")