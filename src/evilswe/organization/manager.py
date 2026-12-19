"""组织变更编排：部门/小组创建、调整、撤销、负责人指派与临时小组到期撤销。

所有变更都经本构件 API 与配置完成（NFR-004），既有微核模块源码零改动：
- 组织记录由本构件自持 JSON 原子落盘；
- 成员表只存 Worker 身份 ID，部门/角色经 `IdentityRegistry.update_attributes()`
  公共 API 同步（失败整笔回滚并带原因码）；
- 每次变更追加操作日志（操作者 + 版本 + 时间戳 + git sha，NFR-006）。
"""

import copy
import os
import subprocess
import uuid
from datetime import datetime, timezone

from .catalog import OrganizationCatalog
from .constants import (
    ACTION_ADJUST,
    ACTION_ASSIGN_LEAD,
    ACTION_CREATE,
    ACTION_EXPIRE,
    ACTION_REVOKE,
    CONFLICT_OVERWRITE,
    CONFLICT_POLICIES,
    CONFLICT_REJECT,
    DEFAULT_ACTOR,
    DEFAULT_CONFIG_PATH,
    DEFAULT_MEMBER_LIMIT,
    KIND_DEPARTMENT,
    KIND_GROUP,
    REPO_ROOT,
    REASON_EXPIRED,
    STATUS_ACTIVE,
    STATUS_REVOKED,
    SYSTEM_ACTOR,
)
from .errors import (
    OrganizationError,
    REASON_ALREADY_REVOKED,
    REASON_DUPLICATE_OBJECT,
    REASON_HAS_ACTIVE_CHILDREN,
    REASON_IDENTITY_ATTRIBUTE_CONFLICT,
    REASON_IDENTITY_SYNC_FAILED,
    REASON_INVALID_CONFIG,
    REASON_INVALID_FIELD,
    REASON_INVALID_OBJECT,
    REASON_MEMBER_NOT_FOUND,
    REASON_OBJECT_NOT_FOUND,
)
from .model import OrganizationRecord, parse_iso, validate_record
from .store import OrganizationStore

_LOCKED_FIELDS = (
    "object_id",
    "kind",
    "status",
    "version",
    "created_at",
    "updated_at",
    "lead_history",
    # 负责人变更必须经 assign_lead()，否则绕过 lead_history 留痕（ADR-0007 §9 / ORG-006）
    "lead_worker_id",
)


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _default_git_sha():
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        sha = result.stdout.decode("utf-8", "replace").strip()
        return sha or "unknown"
    except (OSError, ValueError):
        return "unknown"


class OrganizationManager:
    """组织构件门面：一个实例对应一个组织配置空间（base_dir）。"""

    def __init__(
        self,
        store,
        catalog=None,
        identity_registry=None,
        clock=None,
        git_sha=None,
        actor=DEFAULT_ACTOR,
        conflict_policy=CONFLICT_OVERWRITE,
    ):
        if conflict_policy not in CONFLICT_POLICIES:
            raise OrganizationError(
                REASON_INVALID_CONFIG,
                "冲突策略非法：%r" % (conflict_policy,),
                conflict_policy=conflict_policy,
            )
        self.store = store
        self.catalog = catalog if catalog is not None else OrganizationCatalog.load()
        self.identity_registry = identity_registry
        self._clock = clock or _now_iso
        self._git_sha = git_sha or _default_git_sha
        self.actor = actor or DEFAULT_ACTOR
        self.conflict_policy = conflict_policy

    @classmethod
    def bootstrap(cls, root=None, config_path=None, identity_registry=None, **kwargs):
        root = os.path.abspath(root or REPO_ROOT)
        store = OrganizationStore(os.path.join(root, ".evilswe", "organization"))
        catalog = OrganizationCatalog.load(config_path or DEFAULT_CONFIG_PATH)
        return cls(store=store, catalog=catalog, identity_registry=identity_registry, **kwargs)

    # ---- 查询 ----

    def get(self, object_id):
        data = self.store.load(object_id)
        if data is None:
            raise OrganizationError(
                REASON_OBJECT_NOT_FOUND,
                "组织对象不存在：%s" % object_id,
                object_id=object_id,
            )
        return validate_record(data, catalog=self.catalog)

    def list_objects(self, kind=None, status=None):
        result = []
        for object_id in self.store.list_object_ids():
            record = validate_record(self.store.load(object_id), catalog=self.catalog)
            if kind is not None and record["kind"] != kind:
                continue
            if status is not None and record["status"] != status:
                continue
            result.append(record)
        return result

    def snapshot(self, include_revoked=False, kind=None):
        status = None if include_revoked else STATUS_ACTIVE
        return self.list_objects(kind=kind, status=status)

    def operation_log(self):
        return copy.deepcopy(self.store.load_operations())

    # ---- 创建 ----

    def create(
        self,
        kind,
        name,
        responsibilities,
        object_id=None,
        decision_authority=None,
        lead_worker_id=None,
        members=None,
        member_limit=None,
        parent_department=None,
        expires_at=None,
        actor=None,
        reason="",
    ):
        kind_spec = self.catalog.kinds.get(kind)
        if kind_spec is None:
            raise OrganizationError(
                REASON_INVALID_OBJECT, "非法组织对象类型（未在配置声明）：%r" % (kind,), kind=kind
            )
        if object_id is None:
            object_id = kind_spec.id_prefix + uuid.uuid4().hex
        if self.store.exists(object_id):
            raise OrganizationError(
                REASON_DUPLICATE_OBJECT,
                "组织对象已存在：%s" % object_id,
                object_id=object_id,
            )

        self._validate_parent(parent_department)
        now = self._clock()
        record = {
            "object_id": object_id,
            "kind": kind,
            "name": name,
            "responsibilities": responsibilities,
            "decision_authority": decision_authority or [],
            "lead_worker_id": lead_worker_id,
            "members": members or [],
            "member_limit": DEFAULT_MEMBER_LIMIT if member_limit is None else member_limit,
            "parent_department": parent_department,
            "expires_at": expires_at,
            "status": STATUS_ACTIVE,
            "version": 1,
            "created_at": now,
            "updated_at": now,
            "lead_history": [],
        }
        record = validate_record(record, catalog=self.catalog)

        actor = actor or self.actor
        op_reason = reason or "create %s %s" % (kind, record["name"])
        token = self._sync_member_bindings(None, record, actor, op_reason)
        try:
            self.store.save(record)
            self._append_operation(
                ACTION_CREATE,
                record,
                actor,
                op_reason,
                before=None,
                after=copy.deepcopy(record),
                conflicts=token["conflicts"],
            )
        except Exception:
            # 记录或日志任一侧失败都回退到「创建前」：删除已落盘记录并释放身份绑定。
            try:
                self.store.remove(record["object_id"])
            except Exception:
                pass
            self._rollback_member_sync(token, record, op_reason)
            raise
        return copy.deepcopy(record)

    def create_department(self, name, responsibilities, **kwargs):
        return self.create(KIND_DEPARTMENT, name, responsibilities, **kwargs)

    def create_group(self, name, responsibilities, **kwargs):
        return self.create(KIND_GROUP, name, responsibilities, **kwargs)

    # ---- 调整 ----

    def adjust(self, object_id, changes, actor=None, reason=""):
        if not isinstance(changes, dict) or not changes:
            raise OrganizationError(
                REASON_INVALID_FIELD, "调整请求必须为非空字段对象"
            )
        old = self.get(object_id)
        if old["status"] == STATUS_REVOKED:
            raise OrganizationError(
                REASON_ALREADY_REVOKED,
                "组织对象已撤销，不可调整：%s" % object_id,
                object_id=object_id,
            )

        allowed = set(self.catalog.mutable_fields())
        for field in changes:
            if field == "lead_worker_id":
                raise OrganizationError(
                    REASON_INVALID_FIELD,
                    "负责人变更必须经 assign_lead()（ADR-0007 §9 / ORG-006 要求留痕）",
                    field=field,
                )
            if field in _LOCKED_FIELDS:
                raise OrganizationError(
                    REASON_INVALID_FIELD,
                    "字段不可经 adjust 修改：%s" % field,
                    field=field,
                )
            if field not in allowed or self.catalog.get_field(field) is None:
                raise OrganizationError(
                    REASON_INVALID_FIELD,
                    "字段未在配置声明或不可变：%s" % field,
                    field=field,
                )

        if "parent_department" in changes:
            self._validate_parent(changes["parent_department"])

        merged = copy.deepcopy(old)
        for field, value in changes.items():
            merged[field] = value
        merged["version"] = old["version"] + 1
        merged["updated_at"] = self._clock()
        merged = validate_record(merged, catalog=self.catalog)

        actor = actor or self.actor
        op_reason = reason or "adjust %s" % object_id
        token = self._sync_member_bindings(old, merged, actor, op_reason)
        diff_before = {field: copy.deepcopy(old.get(field)) for field in changes}
        diff_after = {field: copy.deepcopy(merged.get(field)) for field in changes}
        try:
            self.store.save(merged)
            self._append_operation(
                ACTION_ADJUST,
                merged,
                actor,
                op_reason,
                before=diff_before,
                after=diff_after,
                conflicts=token["conflicts"],
            )
        except Exception:
            try:
                self.store.save(old)
            except Exception:
                pass
            self._rollback_member_sync(token, merged, op_reason)
            raise
        return copy.deepcopy(merged)

    def assign_lead(self, object_id, worker_id, actor=None, reason=""):
        record = self.get(object_id)
        if record["status"] == STATUS_REVOKED:
            raise OrganizationError(
                REASON_ALREADY_REVOKED,
                "组织对象已撤销，不可指派负责人：%s" % object_id,
                object_id=object_id,
            )
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise OrganizationError(
                REASON_INVALID_FIELD, "负责人 Worker 身份 ID 必须为非空字符串"
            )
        worker_id = worker_id.strip()
        if worker_id not in record["members"]:
            raise OrganizationError(
                REASON_INVALID_FIELD,
                "负责人必须是部门/小组成员：%s" % worker_id,
                object_id=object_id,
                worker_id=worker_id,
            )
        if self.identity_registry is not None:
            self._require_member(worker_id, object_id)

        actor = actor or self.actor
        now = self._clock()
        old_record = copy.deepcopy(record)
        old_lead = record["lead_worker_id"]
        record["lead_worker_id"] = worker_id
        record["version"] = record["version"] + 1
        record["updated_at"] = now
        record["lead_history"].append(
            {
                "worker_id": worker_id,
                "replaced": old_lead,
                "actor": actor,
                "at": now,
                "reason": reason or "assign lead",
            }
        )
        record = validate_record(record, catalog=self.catalog)
        try:
            self.store.save(record)
            self._append_operation(
                ACTION_ASSIGN_LEAD,
                record,
                actor,
                reason or "assign lead",
                before={"lead_worker_id": old_lead},
                after={"lead_worker_id": worker_id},
            )
        except Exception:
            try:
                self.store.save(old_record)
            except Exception:
                pass
            raise
        return copy.deepcopy(record)

    # ---- 撤销与到期 ----

    def revoke(self, object_id, actor=None, reason=""):
        return self._revoke(object_id, ACTION_REVOKE, actor or self.actor, reason)

    def _revoke(self, object_id, action, actor, reason):
        record = self.get(object_id)
        if record["status"] == STATUS_REVOKED:
            raise OrganizationError(
                REASON_ALREADY_REVOKED,
                "组织对象已撤销：%s" % object_id,
                object_id=object_id,
            )
        if record["kind"] == KIND_DEPARTMENT:
            self._reject_active_children(record)
        old_record = copy.deepcopy(record)
        now = self._clock()
        before = {"status": record["status"]}
        record["status"] = STATUS_REVOKED
        record["version"] = record["version"] + 1
        record["updated_at"] = now
        record = validate_record(record, catalog=self.catalog)
        op_reason = reason or action
        # 撤销即整笔释绑：成员表清空后回到下一活跃所有者或首次绑定前原值（R1 双写一致）
        token = self._sync_member_bindings(record, dict(record, members=[]), actor, op_reason)
        try:
            self.store.save(record)
            self._append_operation(
                action,
                record,
                actor,
                op_reason,
                before=before,
                after={"status": STATUS_REVOKED, "released_members": list(token["released"])},
                conflicts=token["conflicts"],
            )
        except Exception:
            try:
                self.store.save(old_record)
            except Exception:
                pass
            self._rollback_member_sync(token, record, op_reason)
            raise
        return copy.deepcopy(record)

    def _reject_active_children(self, record):
        """撤销部门前拒绝仍有活跃子小组的状态（避免 parent_department 悬空/半锁死）。"""
        children = [
            child["object_id"]
            for child in self.list_objects(kind=KIND_GROUP, status=STATUS_ACTIVE)
            if child.get("parent_department") == record["object_id"]
        ]
        if children:
            raise OrganizationError(
                REASON_HAS_ACTIVE_CHILDREN,
                "部门仍有活跃子小组，需先撤销或转移：%s" % ",".join(children),
                object_id=record["object_id"],
                children=children,
            )

    def purge_expired(self, now=None):
        """惰性撤销已到期临时小组（ORG-007），返回本次撤销记录。"""
        now_dt = parse_iso(now) if now is not None else parse_iso(self._clock())
        if now_dt is None:
            raise OrganizationError(
                REASON_INVALID_FIELD, "now 必须为带时区的 UTC ISO-8601 时间戳", now=now
            )
        expired = []
        for record in self.list_objects(kind=KIND_GROUP, status=STATUS_ACTIVE):
            expires_at = record.get("expires_at")
            expires_dt = parse_iso(expires_at)
            if expires_dt is not None and expires_dt <= now_dt:
                expired.append(
                    self._revoke(
                        record["object_id"],
                        ACTION_EXPIRE,
                        SYSTEM_ACTOR,
                        REASON_EXPIRED,
                    )
                )
        return expired

    # ---- 内部 ----

    def _validate_parent(self, parent_department):
        if parent_department is None:
            return
        parent = self.store.load(parent_department)
        if parent is None:
            raise OrganizationError(
                REASON_OBJECT_NOT_FOUND,
                "挂靠部门不存在：%s" % parent_department,
                object_id=parent_department,
            )
        parent = validate_record(parent, catalog=self.catalog)
        if parent["kind"] != KIND_DEPARTMENT:
            raise OrganizationError(
                REASON_INVALID_FIELD,
                "parent_department 必须指向部门对象：%s" % parent_department,
                object_id=parent_department,
            )
        if parent["status"] != STATUS_ACTIVE:
            raise OrganizationError(
                REASON_INVALID_FIELD,
                "挂靠部门已撤销：%s" % parent_department,
                object_id=parent_department,
            )

    def _binding_attribute(self, kind):
        return "department" if kind == KIND_DEPARTMENT else "role"

    def _require_member(self, worker_id, object_id):
        try:
            self.identity_registry.get(worker_id)
        except Exception as exc:
            raise OrganizationError(
                REASON_MEMBER_NOT_FOUND,
                "成员身份不存在：%s（%s）" % (worker_id, exc),
                worker_id=worker_id,
                object_id=object_id,
            )

    # ---- 成员绑定账本（R1 释绑回滚 / R3 单值属性冲突检测） ----

    def _read_attribute(self, worker_id, attr, object_id):
        try:
            return self.identity_registry.get_attributes(worker_id, [attr])[attr]
        except Exception as exc:
            raise OrganizationError(
                REASON_MEMBER_NOT_FOUND,
                "成员身份不存在：%s（%s）" % (worker_id, exc),
                worker_id=worker_id,
                object_id=object_id,
            )

    def _object_name_if_active(self, object_id):
        """返回仍有效的组织对象名称；不存在或已撤销返回 None。"""
        data = self.store.load(object_id)
        if not isinstance(data, dict) or data.get("status") != STATUS_ACTIVE:
            return None
        return data.get("name")

    def _effective_binding_value(self, slot, current_object_id=None, current_name=None):
        """最后写入者优先；无活跃所有者时回落到首次绑定前的原值。

        `current_object_id`/`current_name` 用于「本次变更尚未落盘」的场景（创建/调整）：
        本对象仍按内存中的新名称参与排序，而不是读回 store 里的旧记录。
        """
        for owner in reversed(list(slot.get("owners", []))):
            if current_object_id is not None and owner == current_object_id:
                return current_name
            name = self._object_name_if_active(owner)
            if name is not None:
                return name
        return slot.get("original")

    def attribute_conflicts(self):
        """列出同一单值属性被多个有效组织对象同时占用的 Worker（R3）。

        identity 的 department/role 为单值属性且不可改核（NFR-004），多小组并存时按
        `conflict_policy` 处置（默认最后写入者生效并留痕）；本方法给出占用全景，
        避免「role 被静默覆盖、无从发现」。
        """
        bindings = self.store.load_bindings()
        conflicts = []
        for worker_id in sorted(bindings.get("workers", {})):
            slots = bindings["workers"][worker_id]
            for attr in sorted(slots):
                slot = slots[attr]
                active = [
                    owner
                    for owner in slot.get("owners", [])
                    if self._object_name_if_active(owner) is not None
                ]
                if len(active) < 2:
                    continue
                conflicts.append(
                    {
                        "worker_id": worker_id,
                        "attribute": attr,
                        "objects": active,
                        "effective": active[-1],
                        "values": [self._object_name_if_active(owner) for owner in active],
                    }
                )
        return conflicts

    def _sync_member_bindings(self, old, record, actor, reason):
        """同步成员表与身份属性；返回回滚令牌（身份原值 + 账本快照 + 冲突证据）。

        `old` 为变更前记录（create 传 None），释绑集合 = 旧成员 − 新成员；
        `record.members` 为空且 `old` 非空即整笔释绑（撤销/到期撤销）。
        """
        token = {"identity": {}, "bindings": None, "conflicts": [], "released": []}
        if self.identity_registry is None:
            return token
        attr = self._binding_attribute(record["kind"])
        old_members = list(old["members"]) if old else []
        new_members = list(record["members"])
        released = [member for member in old_members if member not in new_members]
        if not new_members and not released:
            return token

        bindings = self.store.load_bindings()
        token["bindings"] = copy.deepcopy(bindings)
        token["released"] = released
        workers = bindings.setdefault("workers", {})
        applied = []
        try:
            for member in released:
                slot = workers.get(member, {}).get(attr)
                if slot is None:
                    continue
                token["identity"].setdefault(
                    member, self._read_attribute(member, attr, record["object_id"])
                )
                slot["owners"] = [
                    owner
                    for owner in slot.get("owners", [])
                    if owner != record["object_id"]
                ]
                self.identity_registry.update_attributes(
                    member,
                    {attr: self._effective_binding_value(slot)},
                    actor=actor,
                    reason="release:%s" % reason,
                )
                applied.append(member)

            for member in new_members:
                current = self._read_attribute(member, attr, record["object_id"])
                token["identity"].setdefault(member, current)
                entry = workers.setdefault(member, {})
                slot = entry.get(attr)
                if slot is None:
                    slot = {"original": current, "owners": []}
                    entry[attr] = slot
                existing_owners = list(slot.get("owners", []))
                # 已在账本中的本对象保留原占用顺序（调整/改名不得把非末位占用者抬到末位夺权）；
                # 新绑定才追加到末位（最后写入者生效）。
                others = [
                    owner
                    for owner in existing_owners
                    if owner != record["object_id"]
                ]
                active_others = [
                    owner
                    for owner in others
                    if self._object_name_if_active(owner) is not None
                ]
                if active_others:
                    token["conflicts"].append(
                        {
                            "worker_id": member,
                            "attribute": attr,
                            "object_id": record["object_id"],
                            "conflicting_objects": active_others,
                        }
                    )
                    if self.conflict_policy == CONFLICT_REJECT:
                        raise OrganizationError(
                            REASON_IDENTITY_ATTRIBUTE_CONFLICT,
                            "单值属性 %s 已被其它有效组织对象占用：%s"
                            % (attr, ",".join(active_others)),
                            worker_id=member,
                            attribute=attr,
                            object_id=record["object_id"],
                            conflicting_objects=active_others,
                        )
                if record["object_id"] in existing_owners:
                    slot["owners"] = existing_owners
                else:
                    slot["owners"] = others + [record["object_id"]]

            for member in new_members:
                slot = workers.get(member, {}).get(attr, {})
                value = self._effective_binding_value(
                    slot, record["object_id"], record["name"]
                )
                self.identity_registry.update_attributes(
                    member, {attr: value}, actor=actor, reason=reason
                )
                applied.append(member)
            self.store.save_bindings(bindings)
        except OrganizationError:
            self._rollback_identity(applied, token["identity"], attr, reason)
            raise
        except Exception as exc:
            self._rollback_identity(applied, token["identity"], attr, reason)
            raise OrganizationError(
                REASON_IDENTITY_SYNC_FAILED,
                "成员属性同步失败，已回滚：%s" % exc,
                object_id=record["object_id"],
                attribute=attr,
            )
        return token

    def _rollback_identity(self, applied, identity_before, attr, reason):
        for member in reversed(applied):
            if member not in identity_before:
                continue
            try:
                self.identity_registry.update_attributes(
                    member,
                    {attr: identity_before[member]},
                    actor=SYSTEM_ACTOR,
                    reason="rollback:%s" % reason,
                )
            except Exception:
                pass

    def _rollback_member_sync(self, token, record, reason):
        """组织记录落盘失败时回滚身份属性与绑定账本（双写一致）。"""
        if not token:
            return
        if token.get("identity"):
            attr = self._binding_attribute(record["kind"])
            self._rollback_identity(
                list(token["identity"]), token["identity"], attr, reason
            )
        if token.get("bindings") is not None:
            try:
                self.store.save_bindings(copy.deepcopy(token["bindings"]))
            except Exception:
                pass

    def _append_operation(
        self, action, record, actor, reason, before=None, after=None, conflicts=None
    ):
        entry = {
            "action": action,
            "kind": record["kind"],
            "object_id": record["object_id"],
            "object_version": record["version"],
            "actor": actor,
            "reason": reason,
            "at": record["updated_at"],
            "git_sha": self._git_sha(),
            "before": copy.deepcopy(before),
            "after": copy.deepcopy(after),
            "conflicts": copy.deepcopy(conflicts or []),
            "evidence": {"config": self.catalog.source},
        }
        # 存储层在独占锁内完成 load→append→save，避免并发 read-modify-write 丢条目。
        return self.store.append_operation(entry)