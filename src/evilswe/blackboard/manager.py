"""黑板管理器：空间生命周期、十类消息发布订阅、群聊呈现、决策与用户参与。

授权口径：空间成员（组织空间由组织记录同步而来）；演讲行为一律先鉴权再校验
载荷，未鉴权消息不落盘。发布即追加一条不可变消息，订阅者与决策钩子的异常
被隔离记录（`dispatch_errors` / `decision_hook_errors`），不阻断已落盘的事实。
"""

from .catalog import BlackboardCatalog
from .constants import (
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
    ROLE_DISCUSSION,
    SPACE_KIND_CROSS_DEPARTMENT,
    SPACE_KIND_DEPARTMENT,
    STATUS_ACTIVE,
    SYSTEM_ACTOR,
    USER_ACTOR_PREFIX,
)
from .errors import (
    BlackboardError,
    REASON_DUPLICATE_SPACE,
    REASON_INVALID_ACTOR,
    REASON_INVALID_PAYLOAD,
    REASON_INVALID_SPACE,
    REASON_NOT_AUTHORIZED,
    REASON_SPACE_ARCHIVED,
    REASON_SPACE_NOT_FOUND,
)
from .model import (
    actor_key,
    space_id_for_object,
    utc_now_iso,
    validate_message,
    validate_space,
)
from .projection import ChatProjection


class _SystemCapability:
    """内部桥接写入凭证：按对象身份校验，不能由消息里的字符串伪造。"""

    __slots__ = ("manager",)

    def __init__(self, manager):
        self.manager = manager


class _Subscription:
    """空间消息订阅游标（轮询取增量）。"""

    def __init__(self, manager, space_id, cursor=0):
        self.manager = manager
        self.space_id = space_id
        self.cursor = int(cursor or 0)

    def poll(self, limit=None):
        messages = self.manager.store.read_messages(
            self.space_id, since_seq=self.cursor, limit=limit
        )
        if messages:
            self.cursor = messages[-1]["seq"]
        return messages

    def seek(self, seq):
        self.cursor = max(0, int(seq))
        return self.cursor


class BlackboardManager:
    """部门/小组与跨部门协商空间的协作入口。"""

    def __init__(self, store, catalog=None, clock=None):
        self.store = store
        self.catalog = catalog or BlackboardCatalog.load()
        self.clock = clock
        self.projection = ChatProjection(self.catalog, clock=clock)
        self.subscribers = {}
        self.decision_hooks = []
        self.dispatch_errors = []
        self.decision_hook_errors = []
        self._system_capability = _SystemCapability(self)

    # ---- 时钟 ----

    def _now(self):
        if self.clock is None:
            return utc_now_iso()
        value = self.clock() if callable(self.clock) else self.clock
        return utc_now_iso(value)

    # ---- 空间生命周期 ----

    def create_space(
        self,
        space_id,
        space_kind,
        name,
        members=None,
        decision_authority=None,
        source_object_id=None,
        status=STATUS_ACTIVE,
        departments=None,
    ):
        spec = self.catalog.get_space_kind(space_kind)
        if spec is None:
            raise BlackboardError(
                REASON_INVALID_SPACE, "未声明的空间类型：%r" % (space_kind,), space_kind=space_kind
            )
        if not isinstance(space_id, str) or not space_id.startswith(spec.id_prefix):
            raise BlackboardError(
                REASON_INVALID_SPACE,
                "空间 ID 必须以 %s 开头" % spec.id_prefix,
                space_id=space_id,
                expected_prefix=spec.id_prefix,
            )
        if self.store.exists(space_id):
            raise BlackboardError(
                REASON_DUPLICATE_SPACE, "空间已存在：%s" % space_id, space_id=space_id
            )
        now = self._now()
        record = validate_space(
            {
                "space_id": space_id,
                "space_kind": space_kind,
                "source_object_id": source_object_id,
                "name": name,
                "members": list(members or []),
                "decision_authority": list(decision_authority or []),
                "departments": list(departments or []),
                "status": status,
                "version": 1,
                "created_at": now,
                "updated_at": now,
            },
            self.catalog,
        )
        self.store.save_space(record)
        return record

    def create_department_space(
        self, object_id, name, members=None, decision_authority=None, space_kind=None
    ):
        """按组织对象建立空间：`space_<org_id>`（部门/小组共用）。"""
        kind = space_kind or SPACE_KIND_DEPARTMENT
        spec = self.catalog.get_space_kind(kind)
        if spec is None:
            raise BlackboardError(
                REASON_INVALID_SPACE, "未声明的空间类型：%r" % (kind,), space_kind=kind
            )
        space_id = space_id_for_object(object_id)
        if not space_id.startswith(spec.id_prefix):
            space_id = spec.id_prefix + space_id[len("space_") :]
        return self.create_space(
            space_id=space_id,
            space_kind=kind,
            name=name,
            members=members,
            decision_authority=decision_authority,
            source_object_id=object_id,
        )

    def open_negotiation_space(
        self, slug, name, departments=None, members=None, decision_authority=None
    ):
        """开启跨部门协商空间：`space_negotiation_<slug>`。"""
        spec = self.catalog.get_space_kind(SPACE_KIND_CROSS_DEPARTMENT)
        if not isinstance(slug, str) or not slug:
            raise BlackboardError(REASON_INVALID_SPACE, "协商空间 slug 不能为空", slug=slug)
        space_id = spec.id_prefix + slug
        return self.create_space(
            space_id=space_id,
            space_kind=SPACE_KIND_CROSS_DEPARTMENT,
            name=name,
            members=members,
            decision_authority=decision_authority,
            departments=departments,
        )

    def get_space(self, space_id):
        record = self.store.load_space(space_id)
        if record is None:
            raise BlackboardError(
                REASON_SPACE_NOT_FOUND, "空间不存在：%s" % space_id, space_id=space_id
            )
        return record

    def spaces(self):
        return [self.get_space(space_id) for space_id in self.store.list_space_ids()]

    def sync_members(self, capability, space_id, members, name=None, decision_authority=None):
        """把授权成员同步成给定集合（组织变更后的幂等重同步入口）。

        授权面写操作必须携带管理器签发的对象凭证（与 `publish_internal` 同口径）：
        成员集合决定谁能发布消息，任意调用方即可自行扩员的入口一律不开。
        """
        self._require_internal_capability(capability, space_id)
        record = self.get_space(space_id)
        updated = dict(record)
        updated["members"] = list(members)
        if name is not None:
            updated["name"] = name
        if decision_authority is not None:
            updated["decision_authority"] = list(decision_authority)
        updated["version"] = int(record.get("version", 1)) + 1
        updated["updated_at"] = self._now()
        normalized = validate_space(updated, self.catalog)
        self.store.save_space(normalized)
        return normalized

    def archive_space(self, capability, space_id):
        """归档空间（内部凭证）：归档后空间只读，不再接收新消息。"""
        self._require_internal_capability(capability, space_id)
        record = self.get_space(space_id)
        updated = dict(record)
        updated["status"] = "archived"
        updated["version"] = int(record.get("version", 1)) + 1
        updated["updated_at"] = self._now()
        normalized = validate_space(updated, self.catalog)
        self.store.save_space(normalized)
        return normalized

    def is_member(self, space_id_or_record, actor):
        space = (
            space_id_or_record
            if isinstance(space_id_or_record, dict)
            else self.get_space(space_id_or_record)
        )
        if not isinstance(actor, str) or not actor.strip():
            return False
        key = actor_key(actor.strip())
        return any(actor_key(member) == key for member in space.get("members", []))

    def _require_active(self, space_id):
        space = self.get_space(space_id)
        if space.get("status") != STATUS_ACTIVE:
            raise BlackboardError(
                REASON_SPACE_ARCHIVED,
                "空间已归档，只读：%s" % space_id,
                space_id=space_id,
                status=space.get("status"),
            )
        return space

    def _require_internal_capability(self, capability, space_id=None):
        """内部写凭证：按对象身份校验（字符串 actor 或伪造对象一律拒绝）。"""
        if capability is not self._system_capability:
            raise BlackboardError(
                REASON_NOT_AUTHORIZED,
                "缺少内部写入凭证：%s" % (space_id or "-"),
                space_id=space_id,
                actor=SYSTEM_ACTOR,
            )

    def authorize(self, space_id, actor):
        """鉴权：空间存在、未归档、发言人属授权成员。"""
        space = self._require_active(space_id)
        if not self.is_member(space, actor):
            raise BlackboardError(
                REASON_NOT_AUTHORIZED,
                "%s 不是空间 %s 的授权成员" % (actor, space_id),
                space_id=space_id,
                actor=actor,
            )
        return space

    # ---- 发布 ----

    def publish(self, space_id, kind, actor, payload=None, refs=None):
        space = self.authorize(space_id, actor)
        return self._append(space, kind, actor, payload, refs)

    def publish_internal(self, capability, space_id, kind, payload=None, refs=None):
        """内部桥接专用写入（组织/任务同步）：必须携带管理器签发的对象凭证。"""
        self._require_internal_capability(capability, space_id)
        space = self._require_active(space_id)
        return self._append(space, kind, SYSTEM_ACTOR, payload, refs)

    def _append(self, space, kind, actor, payload=None, refs=None):
        space_id = space["space_id"]
        message = validate_message(
            {
                "space_id": space_id,
                "kind": kind,
                "actor": actor,
                "at": self._now(),
                "payload": payload or {},
                "refs": refs or {},
            },
            self.catalog,
        )
        stored = self.store.append_message(message)
        self._dispatch(stored, space)
        return stored

    def post_discussion(self, space_id, actor, topic, body):
        return self.publish(
            space_id, KIND_DISCUSSION, actor=actor, payload={"topic": topic, "body": body}
        )

    def share_knowledge(self, space_id, actor, title, body):
        return self.publish(
            space_id, KIND_KNOWLEDGE_SHARE, actor=actor, payload={"title": title, "body": body}
        )

    def publish_task(self, space_id, actor, task_id, title, refs=None):
        return self.publish(
            space_id,
            KIND_TASK_PUBLISHED,
            actor=actor,
            payload={"task_id": task_id, "title": title},
            refs=refs,
        )

    def claim_task(self, space_id, actor, task_id, worker_id=None):
        """认领广播：`worker_id` 必须与署名主体一致（不允许替他人认领）。"""
        worker_id = worker_id or actor
        if actor_key(worker_id) != actor_key(actor):
            raise BlackboardError(
                REASON_NOT_AUTHORIZED,
                "认领主体 %r 与署名 %r 不一致" % (worker_id, actor),
                space_id=space_id,
                actor=actor,
                worker_id=worker_id,
            )
        return self.publish(
            space_id,
            KIND_TASK_CLAIMED,
            actor=actor,
            payload={"task_id": task_id, "worker_id": worker_id},
        )

    def report_progress(self, space_id, actor, task_id, progress, note=None):
        payload = {"task_id": task_id, "progress": int(progress)}
        if note:
            payload["note"] = note
        return self.publish(space_id, KIND_PROGRESS_REPORT, actor=actor, payload=payload)

    def publish_result(self, space_id, actor, task_id, artifact_refs):
        return self.publish(
            space_id,
            KIND_RESULT_PUBLICATION,
            actor=actor,
            payload={"task_id": task_id, "artifact_refs": list(artifact_refs)},
        )

    def submit_review(self, space_id, actor, task_id, verdict, comment=None):
        payload = {"task_id": task_id, "verdict": verdict}
        if comment:
            payload["comment"] = comment
        return self.publish(space_id, KIND_REVIEW_FEEDBACK, actor=actor, payload=payload)

    def request_invitation(self, space_id, actor, target_department, purpose):
        return self.publish(
            space_id,
            KIND_INVITATION_COORDINATION,
            actor=actor,
            payload={"target_department": target_department, "purpose": purpose},
        )

    # ---- 订阅 ----

    def register_subscriber(self, space_id, callback):
        """注册推送式订阅者（异常被隔离，不影响发布结果）。"""
        self.get_space(space_id)
        self.subscribers.setdefault(space_id, []).append(callback)
        return callback

    def unregister_subscriber(self, space_id, callback):
        handlers = self.subscribers.get(space_id, [])
        if callback in handlers:
            handlers.remove(callback)
        return callback

    def subscribe(self, space_id, cursor=0):
        self.get_space(space_id)
        return _Subscription(self, space_id, cursor)

    def _dispatch(self, message, space):
        for callback in list(self.subscribers.get(message["space_id"], [])):
            try:
                callback(message)
            except Exception as exc:  # 订阅者故障不得回滚已落盘消息
                self.dispatch_errors.append(
                    {
                        "space_id": message["space_id"],
                        "message_id": message.get("message_id"),
                        "kind": message.get("kind"),
                        "error": type(exc).__name__,
                        "detail": str(exc),
                    }
                )

    # ---- 读侧视图 ----

    def messages(self, space_id, since_seq=0, limit=None):
        return self.store.read_messages(space_id, since_seq=since_seq, limit=limit)

    def chat_view(self, space_id, since_seq=0, limit=None, now=None):
        self.get_space(space_id)
        return self.projection.chat_view(
            self.store.read_messages(space_id, since_seq=since_seq, limit=limit), now=now
        )

    def board_view(self, space_id, since_seq=0):
        self.get_space(space_id)
        return self.projection.board_view(
            self.store.read_messages(space_id, since_seq=since_seq)
        )

    def task_view(self, task_id, space_ids=None):
        space_ids = space_ids or self.store.list_space_ids()
        messages = []
        for space_id in space_ids:
            messages.extend(self.store.read_messages(space_id))
        return self.projection.task_view(messages, task_id)

    def latency_summary(self):
        return self.projection.latency_summary()

    # ---- 决策（NFR-006）----

    def record_decision(
        self, space_id, actor, decision, doc_version, git_sha, task_id=None
    ):
        space = self.authorize(space_id, actor)
        at = self._now()
        refs = {"doc_version": doc_version, "git_sha": git_sha, "at": at}
        if task_id is not None:
            if not isinstance(task_id, str) or not task_id.strip():
                raise BlackboardError(
                    REASON_INVALID_PAYLOAD,
                    "任务关联决策的 task_id 必须为非空字符串：%r" % (task_id,),
                    space_id=space_id,
                    field="task_id",
                )
            refs["task_id"] = task_id.strip()
        stored = self.publish(
            space_id,
            KIND_DECISION_RECORD,
            actor=actor,
            payload={"decision": decision},
            refs=refs,
        )
        for hook in list(self.decision_hooks):
            try:
                hook(stored, space)
            except Exception as exc:  # 同步目标故障不得回滚已记录决策
                self.decision_hook_errors.append(
                    {
                        "space_id": space_id,
                        "message_id": stored.get("message_id"),
                        "hook": getattr(hook, "__name__", repr(hook)),
                        "error": type(exc).__name__,
                        "detail": str(exc),
                    }
                )
        return stored

    def register_decision_hook(self, hook):
        self.decision_hooks.append(hook)
        return hook

    def unregister_decision_hook(self, hook):
        if hook in self.decision_hooks:
            self.decision_hooks.remove(hook)
        return hook

    def export_decisions(self, space_ids=None):
        """导出正式决策：每条带 doc_version / git_sha / UTC 时间戳，可复核。"""
        space_ids = space_ids if space_ids is not None else self.store.list_space_ids()
        decisions = []
        for space_id in space_ids:
            for message in self.store.read_messages(space_id):
                if message.get("kind") != KIND_DECISION_RECORD:
                    continue
                refs = message.get("refs") or {}
                decisions.append(
                    {
                        "space_id": space_id,
                        "message_id": message.get("message_id"),
                        "seq": message.get("seq"),
                        "actor": message.get("actor"),
                        "at": message.get("at"),
                        "decision": (message.get("payload") or {}).get("decision"),
                        "doc_version": refs.get("doc_version"),
                        "git_sha": refs.get("git_sha"),
                        "task_id": refs.get("task_id"),
                    }
                )
        decisions.sort(key=lambda item: (item["space_id"], item["seq"] or 0))
        return {
            "generated_at": self._now(),
            "count": len(decisions),
            "decisions": decisions,
        }

    # ---- 用户参与（NFR-009）----

    def add_user_discussion(self, space_id, user, body, actor=None):
        """用户讨论：署名主体与 `user` 必须是同一主体（不允许替他人署名）。"""
        return self._publish_user_participation(
            space_id,
            user,
            actor,
            {"user": user, "role": ROLE_DISCUSSION, "body": body},
        )

    def request_user_decision(
        self, space_id, user, body, blocked_reason, waiting_on, attempted_paths, actor=None
    ):
        """用户决策请求：三要素由 model 校验，署名主体与 `user` 必须一致。"""
        return self._publish_user_participation(
            space_id,
            user,
            actor,
            {
                "user": user,
                "role": ROLE_DECISION_REQUEST,
                "body": body,
                "blocked_reason": blocked_reason,
                "waiting_on": waiting_on,
                "attempted_paths": list(attempted_paths),
            },
        )

    def _publish_user_participation(self, space_id, user, actor, payload):
        if not isinstance(user, str) or not user.strip():
            raise BlackboardError(
                REASON_INVALID_ACTOR,
                "用户参与的主体不能为空：%r" % (user,),
                space_id=space_id,
                field="user",
            )
        subject = USER_ACTOR_PREFIX + user.strip()
        if actor is not None and actor_key(actor) != actor_key(subject):
            raise BlackboardError(
                REASON_NOT_AUTHORIZED,
                "用户参与消息的署名 %r 与主体 %r 不一致" % (actor, subject),
                space_id=space_id,
                actor=actor,
                user=subject,
            )
        return self.publish(
            space_id, KIND_USER_PARTICIPATION, actor=subject, payload=payload
        )

    def user_participation_summary(self, space_id):
        discussions = 0
        requests = []
        for message in self.store.read_messages(space_id):
            if message.get("kind") != KIND_USER_PARTICIPATION:
                continue
            payload = message.get("payload") or {}
            if payload.get("role") == ROLE_DECISION_REQUEST:
                requests.append(
                    {
                        "message_id": message.get("message_id"),
                        "seq": message.get("seq"),
                        "user": payload.get("user"),
                        "at": message.get("at"),
                        "blocked_reason": payload.get("blocked_reason"),
                        "waiting_on": payload.get("waiting_on"),
                        "attempted_paths": payload.get("attempted_paths") or [],
                    }
                )
            else:
                discussions += 1
        return {
            "discussion": discussions,
            "decision_request": len(requests),
            "pending_decision_requests": requests,
        }

    # ---- 快照 ----

    def snapshot(self):
        return {
            "generated_at": self._now(),
            "spaces": {space["space_id"]: space for space in self.spaces()},
            "messages": {
                space_id: self.store.message_count(space_id)
                for space_id in self.store.list_space_ids()
            },
        }