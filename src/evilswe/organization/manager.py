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
    DEFAULT_ACTOR,
    DEFAULT_CONFIG_PATH,
    DEFAULT_MEMBER_LIMIT,
    KIND_DEPARTMENT,
    KIND_GROUP,
    KINDS,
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
    REASON_IDENTITY_SYNC_FAILED,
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
    ):
        self.store = store
        self.catalog = catalog if catalog is not None else OrganizationCatalog.load()
        self.identity_registry = identity_registry
        self._clock = clock or _now_iso
        self._git_sha = git_sha or _default_git_sha
        self.actor = actor or DEFAULT_ACTOR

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
        if kind not in KINDS:
            raise OrganizationError(
                REASON_INVALID_OBJECT, "非法组织对象类型：%r" % (kind,), kind=kind
            )
        kind_spec = self.catalog.kinds.get(kind)
        if kind_spec is None:
            raise OrganizationError(
                REASON_INVALID_OBJECT, "类型未在配置声明：%r" % (kind,), kind=kind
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
        before = self._apply_member_sync(record, actor, op_reason)
        try:
            self.store.save(record)
        except Exception:
            self._restore_member_sync(record, before, actor, op_reason)
            raise
        self._append_operation(
            ACTION_CREATE,
            record,
            actor,
            op_reason,
            before=None,
            after=copy.deepcopy(record),
        )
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
        before = self._apply_member_sync(merged, actor, op_reason)
        try:
            self.store.save(merged)
        except Exception:
            self._restore_member_sync(merged, before, actor, op_reason)
            raise
        diff_before = {field: copy.deepcopy(old.get(field)) for field in changes}
        diff_after = {field: copy.deepcopy(merged.get(field)) for field in changes}
        self._append_operation(
            ACTION_ADJUST,
            merged,
            actor,
            op_reason,
            before=diff_before,
            after=diff_after,
        )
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
        self.store.save(record)
        self._append_operation(
            ACTION_ASSIGN_LEAD,
            record,
            actor,
            reason or "assign lead",
            before={"lead_worker_id": old_lead},
            after={"lead_worker_id": worker_id},
        )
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
        now = self._clock()
        before = {"status": record["status"]}
        record["status"] = STATUS_REVOKED
        record["version"] = record["version"] + 1
        record["updated_at"] = now
        record = validate_record(record, catalog=self.catalog)
        self.store.save(record)
        self._append_operation(
            action,
            record,
            actor,
            reason or action,
            before=before,
            after={"status": STATUS_REVOKED},
        )
        return copy.deepcopy(record)

    def purge_expired(self, now=None):
        """惰性撤销已到期临时小组（ORG-007），返回本次撤销记录。"""
        now_dt = parse_iso(now) if now is not None else parse_iso(self._clock())
        if now_dt is None:
            raise OrganizationError(
                REASON_INVALID_FIELD, "now 必须为 UTC ISO-8601 时间戳", now=now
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

    def _apply_member_sync(self, record, actor, reason):
        """把成员表同步到身份属性；返回 before 快照供失败回滚。"""
        if self.identity_registry is None or not record["members"]:
            return {}
        attr = self._binding_attribute(record["kind"])
        before = {}
        for member in record["members"]:
            try:
                current = self.identity_registry.get_attributes(member, [attr])[attr]
            except Exception as exc:
                raise OrganizationError(
                    REASON_MEMBER_NOT_FOUND,
                    "成员身份不存在：%s（%s）" % (member, exc),
                    worker_id=member,
                    object_id=record["object_id"],
                )
            before[member] = current
        applied = []
        try:
            for member in record["members"]:
                self.identity_registry.update_attributes(
                    member, {attr: record["name"]}, actor=actor, reason=reason
                )
                applied.append(member)
        except Exception as exc:
            for member in reversed(applied):
                try:
                    self.identity_registry.update_attributes(
                        member,
                        {attr: before[member]},
                        actor=SYSTEM_ACTOR,
                        reason="rollback:%s" % reason,
                    )
                except Exception:
                    pass
            raise OrganizationError(
                REASON_IDENTITY_SYNC_FAILED,
                "成员属性同步失败，已回滚：%s" % exc,
                object_id=record["object_id"],
                attribute=attr,
            )
        return before

    def _restore_member_sync(self, record, before, actor, reason):
        if not before:
            return
        attr = self._binding_attribute(record["kind"])
        for member, value in before.items():
            try:
                self.identity_registry.update_attributes(
                    member,
                    {attr: value},
                    actor=SYSTEM_ACTOR,
                    reason="rollback:%s" % reason,
                )
            except Exception:
                pass

    def _append_operation(self, action, record, actor, reason, before=None, after=None):
        entries = self.store.load_operations()
        entry = {
            "seq": len(entries) + 1,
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
            "evidence": {"config": self.catalog.source},
        }
        entries.append(entry)
        self.store.save_operations(entries)
        return entry