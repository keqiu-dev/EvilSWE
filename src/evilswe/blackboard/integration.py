"""黑板与组织/任务构件的桥接：只组合既有公共 API，微核源码零改动（NFR-004）。

三条桥：
- `OrganizationSpaceSync`：组织快照 → `space_<org_id>`，成员 = 记录成员 ∪ 负责人，
  对象撤销/过期时归档空间（幂等重同步）。
- `TaskBoardSync`：任务事件 → 黑板消息（组合 `event_hook`），黑板消息 → 任务表
  （订阅空间日志），两方向各自去重防回环。
- `DecisionSyncHook`：`decision_record` → 外部同步目标（可插拔，NFR-006）。
"""

from .constants import (
    KIND_DISCUSSION,
    KIND_PROGRESS_REPORT,
    KIND_RESULT_PUBLICATION,
    KIND_REVIEW_FEEDBACK,
    KIND_TASK_CLAIMED,
    KIND_TASK_PUBLISHED,
    SPACE_KIND_CROSS_DEPARTMENT,
    SPACE_KIND_DEPARTMENT,
    SPACE_KIND_GROUP,
    STATUS_ACTIVE,
    SYSTEM_ACTOR,
)
from .errors import BlackboardError, REASON_NOT_AUTHORIZED
from .model import actor_key, space_id_for_object

TASK_STATUS_RUNNING = "running"
TASK_STATUS_BLOCKED = "blocked"
TASK_STATUS_COMPLETED = "completed"
TASK_STATUS_FAILED = "failed"

# 任务事件 → 黑板消息（未列出的迁移只留审计，不广播）
TASK_TRANSITION_KINDS = {
    TASK_STATUS_RUNNING: KIND_TASK_CLAIMED,
    TASK_STATUS_BLOCKED: KIND_DISCUSSION,
    TASK_STATUS_COMPLETED: KIND_RESULT_PUBLICATION,
    TASK_STATUS_FAILED: KIND_REVIEW_FEEDBACK,
}


class OrganizationSpaceSync:
    """把组织对象同步成黑板空间与授权成员。"""

    def __init__(self, manager, organization, include_groups=True):
        self.manager = manager
        self.organization = organization
        self.include_groups = include_groups
        self.sync_errors = []
        self._capability = manager._system_capability

    def members_for(self, record):
        members = list(record.get("members") or [])
        lead = record.get("lead_worker_id")
        if lead and lead not in members:
            members.append(lead)
        return members

    def space_id_for(self, record):
        return space_id_for_object(record["object_id"])

    def space_kind_for(self, record):
        if record.get("kind") == "group":
            return SPACE_KIND_GROUP
        return SPACE_KIND_DEPARTMENT

    def sync(self, archive_missing=True):
        """幂等重同步：新建缺失空间、更新成员变化、归档失去组织来源的空间。

        单个对象异常（非法 ID、非法成员集合、空间读写失败）记入 `sync_errors`
        并继续处理其余对象（方案 §4.3-5 的单对象隔离契约）；`include_groups=False`
        表示调用方本轮不负责小组，被过滤的小组仍计入「存在」，其空间不得被
        `archive_missing` 当作失去组织来源而归档。
        """
        created, updated, unchanged, archived = [], [], [], []
        seen = set()
        for record in self.organization.snapshot():
            kind = record.get("kind")
            if kind not in ("department", "group"):
                continue
            try:
                space_id = self.space_id_for(record)
            except BlackboardError as exc:
                self._record_error(record, exc)
                continue
            if kind == "group" and not self.include_groups:
                seen.add(space_id)  # 跳过 ≠ 撤销：对象仍在组织快照里
                continue
            seen.add(space_id)
            try:
                members = self.members_for(record)
                name = record.get("name") or space_id
                authority = list(record.get("decision_authority") or [])
                if not self.manager.store.exists(space_id):
                    self.manager.create_department_space(
                        record["object_id"],
                        name=name,
                        members=members,
                        decision_authority=authority,
                        space_kind=self.space_kind_for(record),
                    )
                    created.append(space_id)
                    continue
                current = self.manager.get_space(space_id)
                if (
                    set(current.get("members") or []) != set(members)
                    or current.get("name") != name
                    or set(current.get("decision_authority") or []) != set(authority)
                ):
                    self.manager.sync_members(
                        self._capability,
                        space_id,
                        members,
                        name=name,
                        decision_authority=authority,
                    )
                    updated.append(space_id)
                else:
                    unchanged.append(space_id)
            except BlackboardError as exc:
                self._record_error(record, exc)
                continue

        if archive_missing:
            for space in self.manager.spaces():
                source = space.get("source_object_id")
                if not source or space.get("status") != STATUS_ACTIVE:
                    continue
                if space.get("space_kind") == SPACE_KIND_CROSS_DEPARTMENT:
                    continue
                if space["space_id"] in seen:
                    continue
                if space.get("space_kind") == SPACE_KIND_GROUP and not self.include_groups:
                    # 本轮不负责小组：无法区分「已撤销」与「被过滤」，保守不归档
                    continue
                try:
                    self.manager.archive_space(self._capability, space["space_id"])
                    archived.append(space["space_id"])
                except BlackboardError as exc:
                    self._record_error(
                        {"object_id": source, "space_id": space["space_id"]}, exc
                    )
                    continue

        return {
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "archived": archived,
            "errors": list(self.sync_errors),
        }

    def _record_error(self, record, exc):
        """单个对象的同步故障留痕（对象 ID + 稳定原因码），不中断本轮同步。"""
        self.sync_errors.append(
            {
                "object_id": record.get("object_id"),
                "space_id": record.get("space_id"),
                "reason": getattr(exc, "reason", None),
                "error": type(exc).__name__,
                "detail": str(exc),
            }
        )


class TaskBoardSync:
    """任务表与黑板的双向同步（去重 + 异常隔离 + 防回环）。"""

    def __init__(self, manager, space_id=None, space_resolver=None, task_registry=None):
        self.manager = manager
        self.space_id = space_id
        self.space_resolver = space_resolver
        self.registry = task_registry
        self.seen_events = set()
        self.seen_messages = set()
        self.event_errors = []
        self.sync_errors = []
        self.stats = {"task_to_board": 0, "board_to_task": 0, "duplicates": 0}
        self._capability = manager._system_capability
        self._suppress_task_events = 0

    # ---- 任务 → 黑板 ----

    def space_for_task(self, task_dict):
        if self.space_resolver is not None:
            return self.space_resolver(task_dict)
        return self.space_id

    def event_hook(self, event_type, task_dict, payload):
        """TaskRegistry 事件钩子：把任务事件映射成黑板消息。"""
        if self._suppress_task_events:
            return None  # 黑板→任务写回触发的回声事件不回写黑板（防回环）
        task_dict = task_dict or {}
        payload = payload or {}
        task_id = task_dict.get("task_id")
        if not task_id:
            return None
        kind, message_payload = self._map_event(event_type, task_dict, payload)
        if kind is None:
            return None
        key = "event:%s:%s:%s:%s" % (
            task_id,
            event_type,
            payload.get("to") or payload.get("reason") or "created",
            payload.get("at") or task_dict.get("updated_at") or "",
        )
        if key in self.seen_events:
            self.stats["duplicates"] += 1
            return None
        space_id = self.space_for_task(task_dict)
        if not space_id:
            return None
        try:
            stored = self.manager.publish_internal(
                self._capability,
                space_id,
                kind,
                payload=message_payload,
                refs={
                    "task_id": task_id,
                    "event_key": key,
                    "origin": "task_sync",
                    "project": task_dict.get("project") or "blackboard",
                },
            )
            self.stats["task_to_board"] += 1
            self.seen_events.add(key)  # 落盘成功后才记账：失败的事件重投可重试
            return stored
        except BlackboardError as exc:
            self.sync_errors.append(
                {
                    "direction": "task_to_board",
                    "task_id": task_id,
                    "space_id": space_id,
                    "error": type(exc).__name__,
                    "reason": exc.reason,
                    "detail": str(exc),
                }
            )
            return None

    @staticmethod
    def _map_event(event_type, task_dict, payload):
        task_id = task_dict.get("task_id")
        if event_type == "created":
            return KIND_TASK_PUBLISHED, {
                "task_id": task_id,
                "title": task_dict.get("title") or task_id,
            }
        if event_type != "transition":
            return None, None
        target = payload.get("to")
        kind = TASK_TRANSITION_KINDS.get(target)
        if kind is None:
            return None, None
        if kind == KIND_TASK_CLAIMED:
            return kind, {
                "task_id": task_id,
                "worker_id": task_dict.get("assignee") or payload.get("actor") or SYSTEM_ACTOR,
            }
        if kind == KIND_RESULT_PUBLICATION:
            return kind, {
                "task_id": task_id,
                "artifact_refs": list(task_dict.get("artifact_refs") or []) or ["task:%s" % task_id],
            }
        if kind == KIND_DISCUSSION:
            return kind, {
                "topic": "任务阻塞：%s" % task_id,
                "body": "reason_code=%s，责任部门=%s，actor=%s"
                % (
                    payload.get("reason_code") or "-",
                    payload.get("responsible_department") or "-",
                    payload.get("actor") or "-",
                ),
            }
        return kind, {
            "task_id": task_id,
            "verdict": "reject",
            "comment": payload.get("reason") or "任务失败",
        }

    def attach(self, registry, chain=None):
        """把本钩子追加进既有 event_hook 链（不替换、不回退既有同步）。

        幂等：同一同步实例重复 `attach` 不重复包装既有链（否则链上钩子被
        重复调用，事件被重复投递）。
        """
        if getattr(registry.event_hook, "_blackboard_task_sync", None) is self:
            self.registry = registry
            return registry.event_hook
        chain = list(chain or [])
        if registry.event_hook is not None:
            chain.append(registry.event_hook)
        self.registry = registry

        def composed(event_type, task_dict, payload):
            for hook in chain:
                try:
                    hook(event_type, task_dict, payload)
                except Exception as exc:  # 链上其它钩子故障不影响黑板同步
                    self.event_errors.append(
                        {
                            "hook": getattr(hook, "__name__", repr(hook)),
                            "event_type": event_type,
                            "error": type(exc).__name__,
                            "detail": str(exc),
                        }
                    )
            self.event_hook(event_type, task_dict, payload)

        composed._blackboard_task_sync = self  # 挂载标记：支撑 attach 幂等
        registry.event_hook = composed
        return composed

    # ---- 黑板 → 任务 ----

    def subscribe(self, space_id=None):
        space_id = space_id or self.space_id
        self.manager.register_subscriber(space_id, self.on_message)
        return space_id

    def on_message(self, message):
        refs = message.get("refs") or {}
        if refs.get("origin") == "task_sync" or message.get("actor") == SYSTEM_ACTOR:
            return None  # 任务同步自身发布的消息不写回任务表（防回环）
        message_id = message.get("message_id")
        if message_id in self.seen_messages:
            self.stats["duplicates"] += 1
            return None
        self.seen_messages.add(message_id)
        if self.registry is None:
            return None
        kind = message.get("kind")
        payload = message.get("payload") or {}
        task_id = payload.get("task_id")
        if not task_id:
            return None
        try:
            self._suppress_task_events += 1
            try:
                self._write_back(
                    kind, task_id, payload, message.get("refs") or {}, message.get("actor")
                )
            finally:
                self._suppress_task_events -= 1
            self.stats["board_to_task"] += 1
            return task_id
        except Exception as exc:  # 任务侧拒绝不应阻断黑板广播
            self.sync_errors.append(
                {
                    "direction": "board_to_task",
                    "message_id": message_id,
                    "task_id": task_id,
                    "kind": kind,
                    "reason": getattr(exc, "reason", None),
                    "error": type(exc).__name__,
                    "detail": str(exc),
                }
            )
            return None

    def _write_back(self, kind, task_id, payload, refs=None, actor=None):
        registry = self.registry
        refs = refs or {}
        self._require_payload_subject(actor, payload)
        if kind == KIND_TASK_PUBLISHED:
            registry.create(
                title=payload.get("title") or task_id,
                project=refs.get("project") or "blackboard",
                initiator=SYSTEM_ACTOR,
                task_id=task_id,
                description="blackboard:%s" % payload.get("title", ""),
                actor=SYSTEM_ACTOR,
            )
            return registry.publish(task_id, actor=SYSTEM_ACTOR)
        if kind == KIND_TASK_CLAIMED:
            return registry.claim(task_id, payload.get("worker_id") or SYSTEM_ACTOR)
        if kind == KIND_PROGRESS_REPORT:
            worker_id = self._worker_for(task_id, payload)
            return registry.report_status(
                task_id,
                worker_id,
                progress=payload.get("progress"),
                detail=payload.get("note") or "",
                actor=SYSTEM_ACTOR,
            )
        if kind == KIND_RESULT_PUBLICATION:
            worker_id = self._worker_for(task_id, payload)
            return registry.complete(
                task_id,
                worker_id=worker_id,
                artifact_refs=list(payload.get("artifact_refs") or []),
                actor=SYSTEM_ACTOR,
            )
        return None

    @staticmethod
    def _require_payload_subject(actor, payload):
        """载荷里的 worker_id 必须与署名主体一致：否则等于替他人认领/汇报。"""
        worker_id = (payload or {}).get("worker_id")
        if worker_id is None:
            return
        if actor_key(worker_id) != actor_key(actor):
            raise BlackboardError(
                REASON_NOT_AUTHORIZED,
                "载荷 worker_id %r 与署名主体 %r 不一致" % (worker_id, actor),
                actor=actor,
                worker_id=worker_id,
            )

    def _worker_for(self, task_id, payload):
        worker_id = payload.get("worker_id")
        if worker_id:
            return worker_id
        task = self.registry.get(task_id)
        return task.assignee or SYSTEM_ACTOR

    # ---- 视图 ----

    def summary(self):
        return {
            "stats": dict(self.stats),
            "event_errors": list(self.event_errors),
            "sync_errors": list(self.sync_errors),
        }


class DecisionSyncHook:
    """可插拔决策同步钩子：决策落盘后同步到外部目标并留痕。"""

    def __init__(self, target=None):
        self.target = target
        self.synced = []

    def __call__(self, message, space):
        refs = message.get("refs") or {}
        entry = {
            "space_id": space.get("space_id"),
            "message_id": message.get("message_id"),
            "decision": (message.get("payload") or {}).get("decision"),
            "doc_version": refs.get("doc_version"),
            "git_sha": refs.get("git_sha"),
            "at": refs.get("at") or message.get("at"),
        }
        self.synced.append(entry)
        if self.target is not None:
            self.target(message, space)
        return entry

    def __len__(self):
        return len(self.synced)