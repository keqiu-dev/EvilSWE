"""黑板投影：群聊/看板/任务视图由日志重放得到，并统计呈现延迟。

投影不落盘、不缓存事实源：同一条日志在任何时刻重放都得到相同视图，
因此投影口径可以随配置演进；呈现延迟是「消息写入 → 用户可见」的读数差
（nfr-baseline §4）。
"""

import math

from .constants import (
    DECISION_REF_AT,
    DECISION_REF_GIT_SHA,
    DECISION_REF_VERSION,
    KIND_DECISION_RECORD,
    KIND_DISCUSSION,
    KIND_INVITATION_COORDINATION,
    KIND_KNOWLEDGE_SHARE,
    KIND_PROGRESS_REPORT,
    KIND_RESULT_PUBLICATION,
    KIND_REVIEW_FEEDBACK,
    KIND_TASK_CLAIMED,
    KIND_TASK_PUBLISHED,
    KIND_USER_PARTICIPATION,
    ROLE_DECISION_REQUEST,
)
from .model import message_latency_ms, utc_now_iso


class LatencyTracker:
    """滚动窗口的呈现延迟样本（默认窗口来自配置）。"""

    def __init__(self, window=500):
        self.window = int(window)
        self._samples = []

    def record(self, latency_ms):
        value = float(latency_ms)
        self._samples.append(value)
        if len(self._samples) > self.window:
            del self._samples[: len(self._samples) - self.window]
        return value

    def samples(self):
        return list(self._samples)

    def summary(self):
        return _summary(self._samples)

    def reset(self):
        self._samples = []


def _percentile(ordered, fraction):
    if not ordered:
        return 0.0
    rank = max(1, int(math.ceil(fraction * len(ordered))))
    return float(ordered[min(rank, len(ordered)) - 1])


def _summary(values):
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return {
            "count": 0,
            "p50_ms": 0.0,
            "p95_ms": 0.0,
            "max_ms": 0.0,
            "min_ms": 0.0,
        }
    return {
        "count": len(ordered),
        "p50_ms": _percentile(ordered, 0.50),
        "p95_ms": _percentile(ordered, 0.95),
        "max_ms": ordered[-1],
        "min_ms": ordered[0],
    }


def _join_paths(value):
    if isinstance(value, list):
        return "、".join(str(item) for item in value) or "-"
    return str(value)


def chat_text(message):
    """把一条消息渲染成群聊可读文本（十类消息各一条口径）。"""
    payload = message.get("payload") or {}
    refs = message.get("refs") or {}
    kind = message.get("kind")
    if kind == KIND_TASK_PUBLISHED:
        return "任务发布：%s（%s）" % (payload.get("title", "-"), payload.get("task_id", "-"))
    if kind == KIND_TASK_CLAIMED:
        return "任务认领：%s 认领 %s" % (
            payload.get("worker_id", "-"),
            payload.get("task_id", "-"),
        )
    if kind == KIND_PROGRESS_REPORT:
        return "进度汇报：%s 完成 %s%%" % (
            payload.get("task_id", "-"),
            payload.get("progress", 0),
        )
    if kind == KIND_DISCUSSION:
        return "%s：%s" % (payload.get("topic", "-"), payload.get("body", ""))
    if kind == KIND_KNOWLEDGE_SHARE:
        return "知识共享：%s — %s" % (payload.get("title", "-"), payload.get("body", ""))
    if kind == KIND_RESULT_PUBLICATION:
        return "结果发布：%s → %s" % (
            payload.get("task_id", "-"),
            _join_paths(payload.get("artifact_refs")),
        )
    if kind == KIND_INVITATION_COORDINATION:
        return "邀请协同：%s — %s" % (
            payload.get("target_department", "-"),
            payload.get("purpose", ""),
        )
    if kind == KIND_REVIEW_FEEDBACK:
        return "评审反馈：%s 结论 %s" % (
            payload.get("task_id", "-"),
            payload.get("verdict", "-"),
        )
    if kind == KIND_DECISION_RECORD:
        return "决策：%s（doc_version=%s，git_sha=%s，at=%s）" % (
            payload.get("decision", "-"),
            refs.get(DECISION_REF_VERSION, "-"),
            refs.get(DECISION_REF_GIT_SHA, "-"),
            refs.get(DECISION_REF_AT, message.get("at", "-")),
        )
    if kind == KIND_USER_PARTICIPATION:
        if payload.get("role") == ROLE_DECISION_REQUEST:
            return "用户决策请求：%s — %s（阻塞原因：%s；等待对象：%s；已尝试：%s）" % (
                payload.get("user", "-"),
                payload.get("body", ""),
                payload.get("blocked_reason", "-"),
                payload.get("waiting_on", "-"),
                _join_paths(payload.get("attempted_paths")),
            )
        return "用户讨论：%s — %s" % (payload.get("user", "-"), payload.get("body", ""))
    return "%s：%s" % (kind, payload)


class ChatProjection:
    """日志重放投影：群聊、看板、任务视图与延迟统计。"""

    def __init__(self, catalog, clock=None):
        self.catalog = catalog
        self.clock = clock
        self.latency = LatencyTracker(catalog.latency_sample_window)

    # ---- 时间 ----

    def now_iso(self, now=None):
        if now is not None:
            return utc_now_iso(now)
        if self.clock is not None:
            value = self.clock() if callable(self.clock) else self.clock
            return utc_now_iso(value)
        return utc_now_iso()

    # ---- 视图 ----

    def chat_view(self, messages, now=None, record_latency=True):
        """群聊呈现：按日志顺序输出可读文本，并记录呈现延迟。"""
        current = self.now_iso(now)
        entries = []
        for message in messages:
            spec = self.catalog.get_message_kind(message.get("kind"))
            if spec is not None and not spec.chat_visible:
                continue
            latency = message_latency_ms(message, current)
            if record_latency:
                self.latency.record(latency)
            entries.append(
                {
                    "seq": message.get("seq"),
                    "message_id": message.get("message_id"),
                    "space_id": message.get("space_id"),
                    "kind": message.get("kind"),
                    "actor": message.get("actor"),
                    "at": message.get("at"),
                    "text": chat_text(message),
                    "refs": message.get("refs") or {},
                    "presentation_latency_ms": latency,
                }
            )
        return entries

    def board_view(self, messages):
        """看板视图：按消息类型分组，只读重放。"""
        board = {}
        for message in messages:
            kind = message.get("kind")
            board.setdefault(kind, []).append(
                {
                    "seq": message.get("seq"),
                    "actor": message.get("actor"),
                    "at": message.get("at"),
                    "payload": message.get("payload") or {},
                    "refs": message.get("refs") or {},
                }
            )
        return board

    def task_view(self, messages, task_id):
        """任务视图：跨空间汇总一条任务的全部痕迹。"""
        entries = []
        for message in messages:
            payload = message.get("payload") or {}
            refs = message.get("refs") or {}
            if payload.get("task_id") != task_id and refs.get("task_id") != task_id:
                continue
            entries.append(
                {
                    "seq": message.get("seq"),
                    "space_id": message.get("space_id"),
                    "kind": message.get("kind"),
                    "actor": message.get("actor"),
                    "at": message.get("at"),
                    "text": chat_text(message),
                }
            )
        return entries

    # ---- 延迟 ----

    def latency_summary(self):
        return self.latency.summary()

    def reset_latency(self):
        self.latency.reset()