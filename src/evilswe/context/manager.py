"""上下文管理器门面：组装、裁剪、快照/重建、过期识别与确定性摘要。

流水线：多源取数（记忆召回 top-20 + 黑板事件流 + 任务文档 + 关键决策）
→ 归一化（带结论/判断依据/版本绑定）→ 优先级裁剪（决策硬保留）→
快照（context_snapshots 同库原子写）/重建（checksum 校验，失败回落重新组装）
→ 摘要（确定性模板，无模型参与）。

项目边界（NFR-008）：门面绑定单一 project；召回上下文显式给出其他项目即
抛错拒绝，越权路径不产生部分上下文；他项目快照在 rebuild 时拒绝采用。
"""

import copy

from ..identity.clock import utc_now
from ..blackboard.constants import (
    KIND_DECISION_RECORD,
    KIND_DISCUSSION,
    KIND_KNOWLEDGE_SHARE,
    KIND_PROGRESS_REPORT,
    KIND_RESULT_PUBLICATION,
    KIND_REVIEW_FEEDBACK,
    KIND_TASK_PUBLISHED,
    KIND_USER_PARTICIPATION,
)
from ..blackboard.projection import chat_text
from .catalog import ContextCatalog
from .constants import (
    BLOCK_DECISIONS,
    BLOCK_DOCUMENTS,
    BLOCK_MEMORIES,
    BLOCK_TASK_EVENTS,
    BLOCKS,
    NAMESPACE_CONTEXT_SNAPSHOTS,
    SCHEMA_VERSION,
    SNAPSHOT_ID_PREFIX,
)
from .errors import (
    REASON_CROSS_PROJECT_DENIED,
    REASON_INVALID_CONTEXT,
    ContextError,
)
from .model import (
    context_checksum,
    is_stale,
    validate_snapshot,
    validate_task_context,
)


class ContextManager:
    """面向任务的上下文门面；组装按任务聚合四区块并守住项目边界。"""

    def __init__(
        self,
        memory,
        blackboard,
        artifacts,
        store,
        catalog=None,
        project=None,
        now_fn=None,
        git_sha=None,
        default_doc_version="v1.0",
        task_registry=None,
        task_lookup=None,
    ):
        if memory is None or blackboard is None or artifacts is None:
            raise ContextError(
                REASON_INVALID_CONTEXT,
                "ContextManager 必须装配记忆/黑板/产物三个既有构件门面",
            )
        if store is None:
            raise ContextError(
                REASON_INVALID_CONTEXT, "ContextManager 必须装配快照存储"
            )
        self.memory = memory
        self.blackboard = blackboard
        self.artifacts = artifacts
        self.store = store
        self.catalog = catalog or ContextCatalog.load()
        self.project = project
        self._now_fn = now_fn or utc_now
        self._git_sha = git_sha or (lambda: "0" * 40)
        self.default_doc_version = default_doc_version
        self.task_registry = task_registry
        if task_lookup is None and task_registry is not None:
            task_lookup = getattr(task_registry, "get", None)
        self._task_lookup = task_lookup

    # ---- 基础 ----

    def _now(self):
        return self._now_fn()

    def _binding(self, git_sha=None, doc_version=None):
        value = git_sha if git_sha is not None else self._git_sha()
        return {
            "git_sha": value,
            "doc_version": doc_version or self.default_doc_version,
        }

    def _require_project(self):
        if not isinstance(self.project, str) or not self.project.strip():
            raise ContextError(
                REASON_CROSS_PROJECT_DENIED,
                "ContextManager 未绑定项目边界（project 必填，NFR-008）",
            )
        return self.project

    def _task_project(self, task_id):
        """查询任务归属项目；缺失/不可解析一律 fail-closed（NFR-008）。"""
        if not callable(self._task_lookup):
            raise ContextError(
                REASON_CROSS_PROJECT_DENIED,
                "未装配任务归属查询，无法校验任务项目边界（NFR-008）",
                task_id=task_id,
            )
        try:
            task = self._task_lookup(task_id)
        except Exception as exc:
            raise ContextError(
                REASON_CROSS_PROJECT_DENIED,
                "任务归属不可确认，拒绝上下文请求（NFR-008）：%s"
                % type(exc).__name__,
                task_id=task_id,
            ) from exc
        if task is None:
            raise ContextError(
                REASON_CROSS_PROJECT_DENIED,
                "任务不存在或无法确认归属项目（NFR-008）：%r" % (task_id,),
                task_id=task_id,
            )
        if isinstance(task, dict):
            task_project = task.get("project")
        else:
            task_project = getattr(task, "project", None)
        if not isinstance(task_project, str) or not task_project.strip():
            raise ContextError(
                REASON_CROSS_PROJECT_DENIED,
                "任务缺少归属项目，拒绝上下文请求（NFR-008）",
                task_id=task_id,
                project=task_project,
            )
        return task_project.strip()

    def _require_task_ownership(self, task_id, project):
        """组装取数前校验任务归属项目，阻断跨项目任务上下文（NFR-008）。"""
        task_project = self._task_project(task_id)
        if task_project != project:
            raise ContextError(
                REASON_CROSS_PROJECT_DENIED,
                "跨项目任务上下文请求被拒绝（NFR-008）：任务 %r 归属 %r，会话绑定 %r"
                % (task_id, task_project, project),
                task_id=task_id,
                project=task_project,
                expected=project,
            )
        return task_project

    def _normalized_recall_context(self, recall_context):
        """召回上下文归一：project 缺省补绑定值；显式不一致即拒绝。"""
        project = self._require_project()
        if recall_context is None:
            return {"project": project}
        if not isinstance(recall_context, dict):
            raise ContextError(
                REASON_INVALID_CONTEXT,
                "召回上下文必须是对象",
                recall_context=recall_context,
            )
        given = recall_context.get("project")
        if given is not None and given != project:
            raise ContextError(
                REASON_CROSS_PROJECT_DENIED,
                "跨项目上下文请求被拒绝（NFR-008）：请求 %r，会话绑定 %r"
                % (given, project),
                project=given,
                expected=project,
            )
        normalized = dict(recall_context)
        normalized["project"] = project
        return normalized

    def record_decision(
        self, task_id, space_id, actor, decision, doc_version=None, git_sha=None
    ):
        """经黑板正式决策 API 写入任务关联决策（refs.task_id 进入任务决策区）。"""
        if not isinstance(task_id, str) or not task_id.strip():
            raise ContextError(
                REASON_INVALID_CONTEXT,
                "任务关联决策必须带 task_id",
                task_id=task_id,
            )
        project = self._require_project()
        self._require_task_ownership(task_id, project)
        binding = self._binding(git_sha, doc_version)
        return self.blackboard.record_decision(
            space_id,
            actor,
            decision,
            binding["doc_version"],
            binding["git_sha"],
            task_id=task_id,
        )

    # ---- 黑板取数 ----

    def _space_ids(self):
        return [space["space_id"] for space in self.blackboard.spaces()]

    def _raw_messages(self):
        """全部空间的原始消息（payload/refs 完整），供任务关联与结构化提取。"""
        messages = []
        for space_id in self._space_ids():
            messages.extend(self.blackboard.messages(space_id))
        return messages

    def _task_related(self, message, task_id):
        payload = message.get("payload") or {}
        refs = message.get("refs") or {}
        return (
            payload.get("task_id") == task_id or refs.get("task_id") == task_id
        )

    def _task_event_entries(self, task_id, raw_messages):
        """事件区块：用单次取数结果回放任务视图，再补结构化载荷（摘要用）。"""
        entries = self.blackboard.projection.task_view(raw_messages, task_id)
        raw = {
            (message["space_id"], message["seq"]): message
            for message in raw_messages
        }
        enriched = []
        for entry in entries:
            message = raw.get((entry["space_id"], entry["seq"])) or {}
            item = dict(entry)
            item["payload"] = copy.deepcopy(message.get("payload") or {})
            item["refs"] = copy.deepcopy(message.get("refs") or {})
            enriched.append(item)
        return enriched

    def _decision_entries(self, task_id, raw_messages):
        """决策区块：复用单次取数结果导出正式决策，按任务关联过滤并补判断依据。"""
        by_space = {}
        for message in raw_messages:
            by_space.setdefault(message["space_id"], []).append(message)
        decisions = []
        for message in raw_messages:
            if message.get("kind") != KIND_DECISION_RECORD:
                continue
            if not self._task_related(message, task_id):
                continue
            space_id = message["space_id"]
            payload = message.get("payload") or {}
            refs = message.get("refs") or {}
            basis = self._decision_basis(
                space_id, message.get("seq"), by_space.get(space_id, [])
            )
            decisions.append(
                {
                    "space_id": space_id,
                    "message_id": message.get("message_id"),
                    "seq": message.get("seq"),
                    "actor": message.get("actor"),
                    "at": message.get("at"),
                    "decision": payload.get("decision"),
                    "basis": basis,
                    "doc_version": refs.get("doc_version"),
                    "git_sha": refs.get("git_sha"),
                    "task_id": task_id,
                }
            )
        decisions.sort(
            key=lambda item: (item["space_id"], item["seq"] or 0)
        )
        return decisions

    @staticmethod
    def _decision_basis(space_id, decision_seq, space_messages):
        """判断依据：决策前同空间最近一条讨论/知识共享的渲染文本（确定性重放）。"""
        candidates = [
            message
            for message in space_messages
            if message.get("kind") in (KIND_DISCUSSION, KIND_KNOWLEDGE_SHARE)
            and (decision_seq is None or message["seq"] < decision_seq)
        ]
        if not candidates:
            return "-"
        return chat_text(candidates[-1])

    # ---- 产物取数 ----

    def _document_entries(self, task_id, binding):
        """文档区块：任务文档产物；绑定落后于当前基线标记 obsolete 并排除。"""
        documents = []
        stale = []
        for record in self.artifacts.list(task_id):
            if record.get("kind") not in self.catalog.document_kinds:
                continue
            item = {
                "artifact_id": record.get("artifact_id"),
                "task_id": record.get("task_id"),
                "name": record.get("name"),
                "kind": record.get("kind"),
                "path": record.get("path") or "",
                "git_sha": record.get("git_sha"),
                "doc_version": record.get("doc_version"),
                "created_at": record.get("created_at"),
            }
            if self.catalog.exclude_stale_document and is_stale(record, binding):
                stale.append(
                    {
                        "artifact_id": item["artifact_id"],
                        "name": item["name"],
                        "doc_version": item["doc_version"],
                        "git_sha": item["git_sha"],
                        "flag": "obsolete",
                    }
                )
                continue
            documents.append(item)
        return documents, stale

    # ---- 记忆取数 ----

    def _memory_entries(self, recall_context):
        """记忆区块：消费任务 09 recall top-20（按配置决定是否排除非 valid）。"""
        exclude_invalid = self.catalog.exclude_invalid_memory
        recalled = self.memory.recall(
            recall_context,
            top_k=self.catalog.top_k,
            include_invalid=not exclude_invalid,
        )
        if not exclude_invalid:
            return recalled, []
        total_entries = sum(self.memory.counts().values())
        audit = self.memory.recall(
            recall_context,
            top_k=max(total_entries, 1),
            include_invalid=True,
        )
        invalid = [
            {
                "entry_id": entry["entry_id"],
                "layer": entry["layer"],
                "content": entry["content"],
                "status": entry["status"],
                "flag": "obsolete",
            }
            for entry in audit["entries"]
            if entry.get("status") != "valid"
        ]
        return recalled, invalid

    # ---- 裁剪 ----

    def _prune(self, blocks):
        """预算裁剪：按配置顺序裁其他区块，decisions 硬保留（丢失 0）。"""
        pruned = {}
        budget = self.catalog.budget_total_entries
        total = sum(len(blocks[name]) for name in BLOCKS)
        if total <= budget:
            return pruned
        for name in self.catalog.pruning_order:
            if total <= budget:
                break
            excess = min(len(blocks[name]), total - budget)
            if excess > 0:
                pruned[name] = excess
                del blocks[name][len(blocks[name]) - excess:]
                total -= excess
        return pruned

    # ---- 组装 ----

    def assemble(self, task_id, recall_context=None, git_sha=None, doc_version=None):
        """按任务聚合四区块形成任务工作上下文（含过期识别与裁剪）。"""
        if not isinstance(task_id, str) or not task_id.strip():
            raise ContextError(
                REASON_INVALID_CONTEXT,
                "组装必须关联 task_id",
                task_id=task_id,
            )
        normalized_context = self._normalized_recall_context(recall_context)
        project = normalized_context["project"]
        self._require_task_ownership(task_id, project)
        binding = self._binding(git_sha, doc_version)

        recalled, invalid = self._memory_entries(normalized_context)
        memories = copy.deepcopy(recalled["entries"])
        raw_messages = self._raw_messages()
        task_events = self._task_event_entries(task_id, raw_messages)
        decisions = self._decision_entries(task_id, raw_messages)
        documents, stale = self._document_entries(task_id, binding)

        blocks = {
            BLOCK_MEMORIES: memories,
            BLOCK_TASK_EVENTS: task_events,
            BLOCK_DECISIONS: decisions,
            BLOCK_DOCUMENTS: documents,
        }
        pruned = self._prune(blocks)

        context = {
            "schema_version": SCHEMA_VERSION,
            "task_id": task_id,
            "project": project,
            "generated_at": self._now(),
            "binding": binding,
            "blocks": blocks,
            "obsolete": {
                "invalid_memories": invalid,
                "stale_documents": stale,
            },
            "stats": {
                "recall_top_k": recalled["top_k"],
                "recall_count": recalled["count"],
                "recall_candidates": recalled["candidates"],
                "task_events_count": len(task_events),
                "decisions_count": len(decisions),
                "documents_count": len(documents),
                "budget": self.catalog.budget_total_entries,
                "pruned": pruned,
                "obsolete": {
                    "invalid_memories": len(invalid),
                    "stale_documents": len(stale),
                },
            },
        }
        context["checksum"] = context_checksum(context)
        return context

    # ---- 快照 / 重建 ----

    def _require_checkpoint_link(self, task_id, checkpoint_id):
        """校验快照引用的检查点存在且归属同一任务（任务 05 通道引用完整性）。"""
        if checkpoint_id is None:
            return ""
        if not isinstance(checkpoint_id, str) or not checkpoint_id.strip():
            raise ContextError(
                REASON_INVALID_CONTEXT,
                "checkpoint_id 必须为非空字符串：%r" % (checkpoint_id,),
                checkpoint_id=checkpoint_id,
            )
        checkpoint_id = checkpoint_id.strip()
        record = self.store.checkpoint_record(checkpoint_id)
        if record is None:
            raise ContextError(
                REASON_INVALID_CONTEXT,
                "上下文快照引用的检查点不存在：%r" % (checkpoint_id,),
                checkpoint_id=checkpoint_id,
            )
        if record.get("task_id") != task_id:
            raise ContextError(
                REASON_INVALID_CONTEXT,
                "上下文快照引用的检查点归属任务不一致：%r"
                % (record.get("task_id"),),
                checkpoint_id=checkpoint_id,
                task_id=task_id,
                expected=task_id,
            )
        return checkpoint_id

    def snapshot(self, task_id, checkpoint_id=None, recall_context=None,
                 git_sha=None, doc_version=None):
        """组装并随检查点通道落快照（context_snapshots 命名空间）。"""
        context = self.assemble(
            task_id, recall_context=recall_context, git_sha=git_sha,
            doc_version=doc_version,
        )
        validate_task_context(context)
        checkpoint_id = self._require_checkpoint_link(task_id, checkpoint_id)
        seq = self.store.next_seq()
        record = {
            "schema_version": SCHEMA_VERSION,
            "snapshot_id": SNAPSHOT_ID_PREFIX + ("%012d" % seq),
            "seq": seq,
            "task_id": task_id,
            "checkpoint_id": checkpoint_id,
            "project": context["project"],
            "binding": context["binding"],
            "checksum": context["checksum"],
            "context": context,
            "created_at": self._now(),
        }
        validate_snapshot(record)
        return self.store.put(NAMESPACE_CONTEXT_SNAPSHOTS, record["snapshot_id"], record)

    def rebuild(self, task_id, recall_context=None, git_sha=None, doc_version=None):
        """跨会话重建：优先最新快照；缺快照或校验失败回落重新组装。"""
        project = self._require_project()
        normalized_context = self._normalized_recall_context(recall_context)
        self._require_task_ownership(task_id, project)
        record = self.store.latest(task_id)
        if record is None:
            return {
                "source": "reassembled",
                "snapshot_id": None,
                "context": self.assemble(
                    task_id, recall_context=normalized_context,
                    git_sha=git_sha, doc_version=doc_version,
                ),
            }
        if isinstance(record.get("project"), str) and record["project"] != project:
            raise ContextError(
                REASON_CROSS_PROJECT_DENIED,
                "跨项目快照拒绝采用（NFR-008）：快照 %r，会话绑定 %r"
                % (record["project"], project),
                project=record["project"],
                expected=project,
                snapshot_id=record.get("snapshot_id"),
            )
        try:
            validate_snapshot(
                record, expected_task_id=task_id, expected_project=project
            )
        except ContextError as exc:
            if exc.reason == REASON_CROSS_PROJECT_DENIED:
                raise
            # checksum 漂移/半写：回落重新组装（可观测）
            return {
                "source": "reassembled",
                "snapshot_id": None,
                "fallback_reason": exc.reason,
                "context": self.assemble(
                    task_id, recall_context=normalized_context,
                    git_sha=git_sha, doc_version=doc_version,
                ),
            }
        return {
            "source": "snapshot",
            "snapshot_id": record["snapshot_id"],
            "context": copy.deepcopy(record["context"]),
        }

    # ---- 摘要 ----

    def _latest_event(self, context, kind):
        entries = [
            entry
            for entry in context["blocks"][BLOCK_TASK_EVENTS]
            if entry.get("kind") == kind
        ]
        return entries[-1] if entries else None

    def _section_goal(self, context):
        entry = next(
            (
                item
                for item in context["blocks"][BLOCK_TASK_EVENTS]
                if item.get("kind") == KIND_TASK_PUBLISHED
            ),
            None,
        )
        if entry is None:
            return "（黑板未见任务发布消息）"
        payload = entry.get("payload") or {}
        return "%s（task_id=%s）" % (
            payload.get("title", entry.get("text", "-")),
            context["task_id"],
        )

    def _section_progress(self, context):
        entry = self._latest_event(context, KIND_PROGRESS_REPORT)
        if entry is None:
            return "（尚无进度汇报）"
        payload = entry.get("payload") or {}
        note = payload.get("note")
        if note:
            return "最新进度 %s%%：%s" % (payload.get("progress", 0), note)
        return "最新进度 %s%%。" % payload.get("progress", 0)

    def _section_decisions(self, context):
        decisions = context["blocks"][BLOCK_DECISIONS]
        if not decisions:
            return "（暂无正式决策记录）"
        lines = []
        for entry in decisions:
            lines.append(
                "- %s（doc_version=%s，git_sha=%s，依据：%s）"
                % (
                    entry["decision"],
                    entry["doc_version"],
                    entry["git_sha"],
                    entry["basis"],
                )
            )
        return "\n".join(lines)

    def _section_todo(self, context):
        events = context["blocks"][BLOCK_TASK_EVENTS]
        published = any(
            entry.get("kind") == KIND_RESULT_PUBLICATION for entry in events
        )
        if not published:
            return "成果未发布，任务进行中。"
        review = self._latest_event(context, KIND_REVIEW_FEEDBACK)
        if review is None:
            return "成果已发布，尚无评审结论。"
        payload = review.get("payload") or {}
        comment = payload.get("comment")
        if comment:
            return "成果已发布；最近评审结论 %s：%s" % (
                payload.get("verdict", "-"), comment,
            )
        return "成果已发布；最近评审结论 %s。" % payload.get("verdict", "-")

    def _section_pending(self, context):
        requests = [
            entry
            for entry in context["blocks"][BLOCK_TASK_EVENTS]
            if entry.get("kind") == KIND_USER_PARTICIPATION
            and (entry.get("payload") or {}).get("role") == "decision_request"
        ]
        if not requests:
            return "（暂无未决的用户决策请求）"
        lines = []
        for entry in requests:
            payload = entry.get("payload") or {}
            attempted = "、".join(
                str(item) for item in payload.get("attempted_paths") or []
            ) or "-"
            lines.append(
                "- 用户 %s 等待 %s（阻塞：%s；已尝试：%s）"
                % (
                    payload.get("user", "-"),
                    payload.get("waiting_on", "-"),
                    payload.get("blocked_reason", "-"),
                    attempted,
                )
            )
        return "\n".join(lines)

    def summarize(self, context=None, task_id=None, recall_context=None):
        """确定性模板渲染新成员摘要（无模型参与，可复算）。"""
        if context is None:
            if not (isinstance(task_id, str) and task_id.strip()):
                raise ContextError(
                    REASON_INVALID_CONTEXT, "摘要需要已组装上下文或 task_id"
                )
            context = self.assemble(task_id, recall_context=recall_context)
        sections = {
            "目标": self._section_goal(context),
            "进展": self._section_progress(context),
            "关键决策": self._section_decisions(context),
            "待办": self._section_todo(context),
            "未决问题": self._section_pending(context),
        }
        text_parts = ["任务现状摘要（新成员接手用）：task_id=%s" % context["task_id"]]
        for name in self.catalog.summary_sections:
            text_parts.append("\n## %s\n%s" % (name, sections[name]))
        return {
            "task_id": context["task_id"],
            "sections": sections,
            "text": "\n".join(text_parts),
        }
