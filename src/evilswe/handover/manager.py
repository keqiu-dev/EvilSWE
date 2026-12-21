"""成员交接门面：触发 → 多源采集打包 → 零丢失校验 → 身份绑定 → 权限移交 → 接手确认 → 计时。

只调用既有构件公共 API（identity / task / persistence / memory / context /
blackboard / organization），既有微核源码零改动（NFR-004）。交接包整体绑定
`git_sha` + `doc_version` 并带 checksum；流程状态机、七类内容项与 NFR-010 接手时限
由 `config/handover-model.json` 声明。计时走注入时钟，可复现测试。
"""

import copy
import logging

from ..identity.clock import utc_now
from ..identity.errors import IdentityError
from ..memory.constants import (
    LAYER_ORGANIZATION,
    LAYER_PERSONAL,
    STATUS_VALID,
)
from ..organization.errors import OrganizationError
from .catalog import HandoverCatalog
from .constants import (
    ALERT_INCOMPLETE,
    ALERT_LEGACY_PERMISSION,
    ALERT_TIMEOUT,
    ALERT_TRANSFER_FAILED,
    ALERT_ZERO_LOSS,
    SECTION_CONTEXT_SUMMARY,
    SECTION_DESIGN_DECISIONS,
    SECTION_IN_PROGRESS_TASKS,
    SECTION_INTERFACE_CONTRACTS,
    SECTION_NAMES,
    SECTION_PERMISSIONS_TODO,
    SECTION_PERSONAL_MEMORY,
    SECTION_USER_FEEDBACK,
    STATUS_BOUND,
    STATUS_CONFIRMED,
    STATUS_INCOMPLETE,
    STATUS_PACKED,
    STATUS_TRANSFERRED,
    STATUS_TRIGGERED,
)
from .errors import (
    REASON_IDENTITY_UNAVAILABLE,
    REASON_INCOMPLETE,
    REASON_INVALID_STATE,
    REASON_INVALID_TRIGGER,
    REASON_INVALID_WORKER,
    REASON_NOT_FOUND,
    REASON_ORGANIZATION_SYNC_FAILED,
    REASON_PERMISSION_DENIED,
    REASON_TIMING_UNAVAILABLE,
    REASON_TRANSFER_FAILED,
    HandoverError,
)
from .model import (
    new_handover_id,
    package_checksum,
    parse_datetime,
    parse_timestamp,
    validate_package,
    validate_trigger,
)

logger = logging.getLogger("evilswe.handover")
logger.addHandler(logging.NullHandler())

# 交接包内容项到零丢失比对键的映射（键即该段落的稳定引用字段）
_ZERO_LOSS_KEYS = {
    SECTION_DESIGN_DECISIONS: "ref",
    SECTION_USER_FEEDBACK: "ref",
    SECTION_IN_PROGRESS_TASKS: "task_id",
}


class HandoverManager:
    """成员交接门面；一个实例绑定一个交接存储空间与一组既有构件门面。"""

    def __init__(
        self,
        store,
        catalog=None,
        identity_registry=None,
        task_registry=None,
        checkpoint_manager=None,
        memory_manager=None,
        context_manager=None,
        blackboard=None,
        organization_manager=None,
        artifacts=None,
        project=None,
        space_ids=None,
        now_fn=None,
        git_sha=None,
        default_doc_version="v1.0",
        actor="handover",
    ):
        if store is None:
            raise HandoverError(REASON_NOT_FOUND, "HandoverManager 必须装配 HandoverStore")
        self.store = store
        self.catalog = catalog or HandoverCatalog.load()
        if getattr(self.store, "catalog", None) is None:
            self.store.catalog = self.catalog
        self.identity_registry = identity_registry
        self.task_registry = task_registry
        self.checkpoint_manager = checkpoint_manager
        self.memory_manager = memory_manager
        self.context_manager = context_manager
        self.blackboard = blackboard
        self.organization_manager = organization_manager
        self.artifacts = artifacts
        self.project = project
        self._space_ids = list(space_ids) if space_ids else None
        self._now_fn = now_fn or utc_now
        self._git_sha = git_sha or (lambda: "0" * 40)
        self.default_doc_version = default_doc_version
        self.actor = actor

    # ---- 基础 ----

    def _now(self):
        return self._now_fn()

    def _binding(self, git_sha=None, doc_version=None):
        value = git_sha if git_sha is not None else self._git_sha()
        return {
            "git_sha": value,
            "doc_version": doc_version or self.default_doc_version,
        }

    def _require_record(self, handover_id):
        record = self.store.load(handover_id)
        if record is None:
            raise HandoverError(
                REASON_NOT_FOUND, "交接单不存在：%s" % handover_id, handover_id=handover_id
            )
        return record

    def _save(self, record):
        record["updated_at"] = self._now()
        return self.store.save(record)

    def _transition(self, record, target, actor=None, reason=""):
        current = record["status"]
        if current == target:
            return record
        if not self.catalog.can_transition(current, target):
            raise HandoverError(
                REASON_INVALID_STATE,
                "不允许的交接状态迁移：%s → %s" % (current, target),
                handover_id=record.get("handover_id"),
                source=current,
                target=target,
            )
        now = self._now()
        record.setdefault("transitions", []).append(
            {
                "from": current,
                "to": target,
                "at": now,
                "actor": actor or self.actor,
                "reason": reason or "",
            }
        )
        record["status"] = target
        record["updated_at"] = now
        return record

    def _add_alert(self, record, code, message, **details):
        alerts = record.setdefault("alerts", [])
        for alert in alerts:
            if alert.get("code") == code and alert.get("message") == message:
                return False
        alerts.append(
            {
                "code": code,
                "message": message,
                "at": self._now(),
                "details": copy.deepcopy(details),
            }
        )
        return True

    def _profile(self, worker_id):
        # 身份 ID 类型校验必须在「是否装配 IdentityRegistry」之前：
        # 未装配时旧实现直接返回 None，调用方随后对非字符串 worker_id 调 strip()
        # 抛 AttributeError（非 HandoverError），把入参错误暴露成内部异常。
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise HandoverError(
                REASON_INVALID_WORKER,
                "Worker 身份 ID 必须为非空字符串：%r" % (worker_id,),
            )
        if self.identity_registry is None:
            return None
        try:
            return self.identity_registry.get(worker_id.strip())
        except IdentityError as exc:
            raise HandoverError(
                REASON_INVALID_WORKER,
                "Worker 身份不可读：%s" % exc.message,
                worker_id=worker_id,
                cause=exc.reason,
            )

    def _space_ids_for(self):
        if self._space_ids is not None:
            return list(self._space_ids)
        if self.blackboard is None:
            return []
        return list(self.blackboard.store.list_space_ids())

    # ---- 流程：触发 ----

    def trigger(
        self,
        worker_id,
        trigger_type,
        actor=None,
        reason="",
        task_id=None,
        handover_id=None,
    ):
        """离岗触发（退出 / 暂停 / 调岗）：建立交接单并进入 triggered。"""
        if trigger_type not in self.catalog.trigger_types:
            raise HandoverError(
                REASON_INVALID_TRIGGER,
                "离岗触发类型未在配置声明：%r" % (trigger_type,),
                type=trigger_type,
            )
        profile = self._profile(worker_id)
        worker_id = worker_id.strip()
        if profile is not None and profile.status == "reclaimed":
            raise HandoverError(
                REASON_INVALID_TRIGGER,
                "身份已回收（终态），不能发起交接：%s" % worker_id,
                worker_id=worker_id,
                status=profile.status,
            )
        handover_id = handover_id or new_handover_id()
        if self.store.exists(handover_id):
            raise HandoverError(
                REASON_INVALID_STATE,
                "交接单已存在：%s" % handover_id,
                handover_id=handover_id,
            )
        now = self._now()
        trigger = validate_trigger(
            {
                "type": trigger_type,
                "actor": actor or self.actor,
                "reason": reason or "",
                "at": now,
                "worker_status": getattr(profile, "status", None),
            },
            self.catalog,
        )
        record = {
            "schema_version": 1,
            "handover_id": handover_id,
            "worker_id": worker_id,
            "new_worker_id": None,
            "task_id": task_id,
            "status": STATUS_TRIGGERED,
            "trigger": trigger,
            "binding": self._binding(),
            "transitions": [
                {
                    "from": None,
                    "to": STATUS_TRIGGERED,
                    "at": now,
                    "actor": actor or self.actor,
                    "reason": reason or "",
                }
            ],
            "package": None,
            "zero_loss": None,
            "transfer": None,
            "acceptance": None,
            "alerts": [],
            "created_at": now,
            "updated_at": now,
        }
        return self.store.save(record)

    # ---- 流程：打包 ----

    def pack(self, handover_id, actor=None, reason=""):
        """多源采集七类内容项 → 打包校验 → 零丢失比对；缺失即标记不完整。"""
        record = self._require_record(handover_id)
        if record["status"] not in (STATUS_TRIGGERED, STATUS_PACKED, STATUS_INCOMPLETE):
            raise HandoverError(
                REASON_INVALID_STATE,
                "当前状态不可打包：%s" % record["status"],
                handover_id=handover_id,
                status=record["status"],
            )
        sections = self._collect(record["worker_id"], record.get("task_id"))
        missing = [
            name for name in self.catalog.required_sections() if not sections.get(name)
        ]
        complete = not missing
        package = {
            "packed_at": self._now(),
            "sections": sections,
            "binding": self._binding(),
            "missing_sections": missing,
            "complete": complete,
        }
        package["checksum"] = package_checksum(
            package["sections"], package["binding"], missing, package["packed_at"]
        )
        package = validate_package(package)
        record["package"] = package
        record["complete"] = complete
        if missing:
            self._add_alert(
                record,
                ALERT_INCOMPLETE,
                "交接包缺少必需内容项：%s" % "/".join(missing),
                missing_sections=missing,
            )
        self._transition(
            record,
            STATUS_PACKED if complete else STATUS_INCOMPLETE,
            actor=actor,
            reason=reason or "pack",
        )
        self._save(record)
        self.check_zero_loss(handover_id, actor=actor)
        return self._require_record(handover_id)

    # ---- 流程：零丢失校验 ----

    def check_zero_loss(self, handover_id, actor=None):
        """交接包与组织记忆/项目记录比对，缺失项告警并标记不完整。"""
        record = self._require_record(handover_id)
        package = record.get("package")
        if package is None:
            raise HandoverError(
                REASON_INVALID_STATE,
                "交接单尚未打包，无法做零丢失比对",
                handover_id=handover_id,
            )
        expected = self._expected_zero_loss(record["worker_id"])
        packaged = self._packaged_keys(package)
        report = {
            "checked_at": self._now(),
            "sections": {},
            "missing_count": 0,
            "missing_items": [],
            "passed": True,
        }
        for name in SECTION_NAMES:
            if name not in expected:
                continue
            missing_keys = sorted(expected[name] - packaged.get(name, set()))
            report["sections"][name] = len(missing_keys)
            report["missing_count"] += len(missing_keys)
            for key in missing_keys:
                report["missing_items"].append(
                    {"section": name, "key": key}
                )
        report["passed"] = report["missing_count"] == 0
        record["zero_loss"] = report
        if not report["passed"]:
            self._add_alert(
                record,
                ALERT_ZERO_LOSS,
                "已决事项零丢失校验失败：缺失 %d 项" % report["missing_count"],
                missing_items=report["missing_items"],
            )
            if record["status"] == STATUS_PACKED:
                self._transition(
                    record, STATUS_INCOMPLETE, actor=actor, reason="zero_loss_missing"
                )
        self._save(record)
        return report

    # ---- 流程：身份绑定 ----

    def bind(self, handover_id, to_worker_id, actor=None, reason=""):
        """新成员身份绑定；不完整交接包拒绝绑定（fail-closed）。"""
        record = self._require_record(handover_id)
        package = record.get("package") or {}
        if record["status"] == STATUS_INCOMPLETE or not package.get("complete"):
            raise HandoverError(
                REASON_INCOMPLETE,
                "交接包不完整，拒绝绑定新成员：缺 %s"
                % "/".join(package.get("missing_sections") or []),
                handover_id=handover_id,
                status=record["status"],
                missing_sections=package.get("missing_sections") or [],
            )
        if record["status"] != STATUS_PACKED:
            raise HandoverError(
                REASON_INVALID_STATE,
                "只有 packed 状态可绑定新成员，当前：%s" % record["status"],
                handover_id=handover_id,
                status=record["status"],
            )
        profile = self._profile(to_worker_id)
        to_worker_id = to_worker_id.strip()
        if to_worker_id == record["worker_id"]:
            raise HandoverError(
                REASON_INVALID_WORKER,
                "新成员不能与离岗成员相同：%s" % to_worker_id,
                worker_id=to_worker_id,
            )
        if profile is not None and profile.status in ("exited", "reclaimed"):
            raise HandoverError(
                REASON_INVALID_WORKER,
                "新成员身份不可接手（%s）：%s" % (profile.status, to_worker_id),
                worker_id=to_worker_id,
                status=profile.status,
            )
        record["new_worker_id"] = to_worker_id
        record["bound_at"] = self._now()
        record["bind"] = {
            "to_worker_id": to_worker_id,
            "actor": actor or self.actor,
            "at": record["bound_at"],
            "reason": reason or "",
        }
        self._transition(record, STATUS_BOUND, actor=actor, reason=reason or "bind")
        return self._save(record)

    # ---- 流程：权限移交 ----

    def transfer(self, handover_id, actor=None, permissions=None, reason=""):
        """权限移交：新成员获权、组织岗位再绑定、旧成员权限回收。

        权限读取失败 fail-closed（不再降级为空集）；任一步写入/组织同步失败即补偿
        回滚已生效的身份权限与组织变更、写入 `handover_transfer_failed` 告警证据，
        并抛稳定原因码（`handover_identity_unavailable` /
        `handover_organization_sync_failed` / `handover_transfer_failed`），
        交接单保持 bound 不推进。
        """
        record = self._require_record(handover_id)
        if record["status"] != STATUS_BOUND:
            raise HandoverError(
                REASON_INVALID_STATE,
                "只有 bound 状态可移交权限，当前：%s" % record["status"],
                handover_id=handover_id,
                status=record["status"],
            )
        old_worker = record["worker_id"]
        new_worker = record.get("new_worker_id")
        if not new_worker:
            raise HandoverError(
                REASON_INVALID_STATE, "交接单未绑定新成员", handover_id=handover_id
            )
        actor = actor or self.actor
        # 未装配 IdentityRegistry 时无法授予/回收权限：旧实现跳过两步却照写 transfer
        # 证据并迁移 transferred（旧成员权限仍在、新成员为空）——假成功必须 fail-closed
        # 拒绝，保持 bound 并留失败证据。
        if self.identity_registry is None:
            alert_message = self._record_transfer_failure(
                record,
                handover_id,
                "require_identity_registry",
                "未装配 IdentityRegistry，无法执行权限授予与回收（fail-closed）",
                "identity_registry_unavailable",
            )
            logger.warning(
                "handover_transfer_failed handover_id=%s stage=require_identity_registry: %s",
                handover_id,
                alert_message,
            )
            raise HandoverError(
                REASON_IDENTITY_UNAVAILABLE,
                alert_message,
                handover_id=handover_id,
                stage="require_identity_registry",
                cause="identity_registry_unavailable",
                rollback_errors=[],
            )
        try:
            old_permissions = self._identity_permissions(old_worker)
        except HandoverError as exc:
            self._record_transfer_failure(
                record,
                handover_id,
                "read_old_permissions",
                exc.message,
                exc.reason,
            )
            raise
        if permissions is None:
            granted = list(old_permissions)
        else:
            if not isinstance(permissions, list) or any(
                not isinstance(item, str) or not item.strip() for item in permissions
            ):
                raise HandoverError(
                    REASON_INVALID_STATE,
                    "移交权限清单必须是字符串列表",
                    permissions=permissions,
                )
            granted = [item.strip() for item in permissions]
        try:
            existing = self._identity_permissions(new_worker)
        except HandoverError as exc:
            self._record_transfer_failure(
                record,
                handover_id,
                "read_new_permissions",
                exc.message,
                exc.reason,
            )
            raise
        merged = sorted(set(existing) | set(granted))
        organizations_before = {}
        organizations = []
        stage = "snapshot_organizations"
        try:
            organizations_before = self._snapshot_organizations(old_worker)
            stage = "grant_new_permissions"
            self.identity_registry.update_attributes(
                new_worker,
                {"permission": merged},
                actor=actor,
                reason="handover_grant:%s" % handover_id,
            )
            stage = "transfer_organizations"
            organizations = self._transfer_organizations(
                old_worker, new_worker, actor, handover_id
            )
            stage = "revoke_old_permissions"
            self.identity_registry.update_attributes(
                old_worker,
                {"permission": []},
                actor=actor,
                reason="handover_revoke:%s" % handover_id,
            )
        except Exception as exc:
            rollback_errors = []
            if stage != "snapshot_organizations":
                rollback_errors = self._rollback_transfer(
                    old_worker=old_worker,
                    new_worker=new_worker,
                    old_permissions=old_permissions,
                    existing_new_permissions=existing,
                    organizations_before=organizations_before,
                    actor=actor,
                    handover_id=handover_id,
                )
            if isinstance(exc, IdentityError):
                reason_code = REASON_IDENTITY_UNAVAILABLE
            elif isinstance(exc, OrganizationError):
                reason_code = REASON_ORGANIZATION_SYNC_FAILED
            else:
                reason_code = REASON_TRANSFER_FAILED
            cause = getattr(exc, "reason", type(exc).__name__)
            message = getattr(exc, "message", str(exc))
            alert_message = self._record_transfer_failure(
                record,
                handover_id,
                stage,
                message,
                cause,
                rollback_errors=rollback_errors,
            )
            logger.warning(
                "handover_transfer_failed handover_id=%s stage=%s cause=%s rollback_errors=%d: %s",
                handover_id,
                stage,
                cause,
                len(rollback_errors),
                alert_message,
            )
            raise HandoverError(
                reason_code,
                alert_message,
                handover_id=handover_id,
                stage=stage,
                cause=cause,
                rollback_errors=rollback_errors,
            )
        record["transfer"] = {
            "at": self._now(),
            "actor": actor,
            "granted_permissions": merged,
            "previous_new_member_permissions": existing,
            "revoked_permissions": old_permissions,
            "organizations": organizations,
            "reason": reason or "",
        }
        self._transition(record, STATUS_TRANSFERRED, actor=actor, reason=reason or "transfer")
        return self._save(record)

    def _record_transfer_failure(
        self, record, handover_id, stage, message, cause, rollback_errors=None
    ):
        alert_message = "权限移交失败（stage=%s）：%s" % (stage, message)
        self._add_alert(
            record,
            ALERT_TRANSFER_FAILED,
            alert_message,
            stage=stage,
            cause=cause,
            rollback_errors=list(rollback_errors or []),
        )
        try:
            self._save(record)
        except Exception as save_exc:
            logger.warning(
                "handover_transfer_failure_evidence_unwritable handover_id=%s error=%s: %s",
                handover_id,
                type(save_exc).__name__,
                save_exc,
            )
        return alert_message

    def _snapshot_organizations(self, old_worker):
        if self.organization_manager is None:
            return {}
        snapshot = {}
        for record in self._active_organizations():
            if old_worker in list(record.get("members") or []):
                snapshot[record["object_id"]] = {
                    "members": list(record.get("members") or []),
                    "lead_worker_id": record.get("lead_worker_id"),
                }
        return snapshot

    def _active_organizations(self):
        """只遍历未撤销（active）的组织对象。

        撤销只改 `status`、不清成员表：若按全量遍历，移交/回滚会对已撤销对象调
        `adjust`/`assign_lead`，抛 `already_revoked` 使移交必然失败；打包也会把
        已撤销部门/小组的岗位写进 permissions_todo，诱导接手方恢复已撤销岗位。
        """
        if self.organization_manager is None:
            return []
        return self.organization_manager.snapshot()

    def _rollback_transfer(
        self,
        old_worker,
        new_worker,
        old_permissions,
        existing_new_permissions,
        organizations_before,
        actor,
        handover_id,
    ):
        errors = []
        for worker_id, target in (
            (new_worker, existing_new_permissions),
            (old_worker, old_permissions),
        ):
            try:
                self.identity_registry.update_attributes(
                    worker_id,
                    {"permission": list(target)},
                    actor=actor,
                    reason="handover_rollback:%s" % handover_id,
                )
            except Exception as exc:
                errors.append(
                    {
                        "stage": "restore_permissions",
                        "worker_id": worker_id,
                        "cause": getattr(exc, "reason", type(exc).__name__),
                        "message": getattr(exc, "message", str(exc)),
                    }
                )
        errors.extend(
            self._restore_organizations(organizations_before, actor, handover_id)
        )
        return errors

    def _restore_organizations(self, snapshot, actor, handover_id):
        errors = []
        if self.organization_manager is None:
            return errors
        for object_id in sorted(snapshot):
            original = snapshot[object_id]
            target_members = list(original["members"])
            target_lead = original["lead_worker_id"]
            try:
                current = self.organization_manager.get(object_id)
                current_members = list(current.get("members") or [])
                current_lead = current.get("lead_worker_id")
                # 负责人必须是成员：若原负责人已被移出成员表，先并入占位、
                # 再回指负责人，最后才收窄成员表，避免中间态触发 lead_not_member。
                if target_lead and target_lead not in current_members:
                    bridged = current_members + [target_lead]
                    self.organization_manager.adjust(
                        object_id,
                        {"members": bridged},
                        actor=actor,
                        reason="handover_rollback_members:%s" % handover_id,
                    )
                    current_members = bridged
                if target_lead and current_lead != target_lead:
                    self.organization_manager.assign_lead(
                        object_id,
                        target_lead,
                        actor=actor,
                        reason="handover_rollback_lead:%s" % handover_id,
                    )
                if current_members != target_members:
                    self.organization_manager.adjust(
                        object_id,
                        {"members": target_members},
                        actor=actor,
                        reason="handover_rollback_members:%s" % handover_id,
                    )
            except Exception as exc:
                errors.append(
                    {
                        "stage": "restore_organizations",
                        "object_id": object_id,
                        "cause": getattr(exc, "reason", type(exc).__name__),
                        "message": getattr(exc, "message", str(exc)),
                    }
                )
        return errors

    # ---- 流程：接手确认与计时 ----

    def confirm(self, handover_id, actor=None, reason=""):
        """新成员接手确认：记录接手时间（NFR-010 计时起点）。"""
        record = self._require_record(handover_id)
        if record["status"] != STATUS_TRANSFERRED:
            raise HandoverError(
                REASON_INVALID_STATE,
                "只有 transferred 状态可接手确认，当前：%s" % record["status"],
                handover_id=handover_id,
                status=record["status"],
            )
        now = self._now()
        record["acceptance"] = {
            "confirmed_at": now,
            "actor": actor or self.actor,
            "reason": reason or "",
            "first_item": None,
        }
        if self.identity_registry is not None and record.get("new_worker_id"):
            try:
                self.identity_registry.append_experience(
                    record["new_worker_id"], handover_id, "in_progress"
                )
            except IdentityError as exc:
                # 经验追加是副作用，不阻断接手确认，但不得静默吞：
                # 落 WARNING 留痕，确认照常完成。
                logger.warning(
                    "handover_experience_append_failed handover_id=%s worker_id=%s cause=%s: %s",
                    handover_id,
                    record["new_worker_id"],
                    exc.reason,
                    exc.message,
                )
        self._transition(record, STATUS_CONFIRMED, actor=actor, reason=reason or "confirm")
        return self._save(record)

    def record_first_item(self, handover_id, item_ref, actor=None, at=None):
        """记录接手后首个有效工作项产出时间，按 NFR-010 基线判定并留证。"""
        record = self._require_record(handover_id)
        if record["status"] != STATUS_CONFIRMED:
            raise HandoverError(
                REASON_INVALID_STATE,
                "只有 confirmed 状态可记录首个工作项，当前：%s" % record["status"],
                handover_id=handover_id,
                status=record["status"],
            )
        acceptance = record.get("acceptance") or {}
        started_at = acceptance.get("confirmed_at")
        if not started_at:
            raise HandoverError(
                REASON_TIMING_UNAVAILABLE,
                "交接单缺少接手确认时间，无法计时",
                handover_id=handover_id,
            )
        if not isinstance(item_ref, str) or not item_ref.strip():
            raise HandoverError(
                REASON_TIMING_UNAVAILABLE, "首个工作项必须带非空 ref"
            )
        # 首次工作项是 NFR-010 留证与追溯链的一部分：已记录即拒绝重录，
        # 防止后一次（如超标）记录静默覆盖首次达标证据。
        if acceptance.get("first_item"):
            raise HandoverError(
                REASON_INVALID_STATE,
                "首个工作项已记录，拒绝重录（留证不可覆盖）：%s"
                % acceptance["first_item"].get("ref"),
                handover_id=handover_id,
                status=record["status"],
                first_item=copy.deepcopy(acceptance["first_item"]),
            )
        end = parse_timestamp(at, field="first_item.at") if at is not None else self._now()
        elapsed = (
            parse_datetime(end) - parse_datetime(started_at)
        ).total_seconds()
        if elapsed < 0:
            raise HandoverError(
                REASON_TIMING_UNAVAILABLE,
                "首个工作项时间早于接手时间：elapsed=%.3f" % elapsed,
                handover_id=handover_id,
            )
        limit_seconds = self.catalog.accept_limit_seconds()
        within = elapsed <= limit_seconds
        first_item = {
            "ref": item_ref.strip(),
            "at": end,
            "elapsed_seconds": round(elapsed, 3),
            "limit_seconds": limit_seconds,
            "within_baseline": within,
            "actor": actor or self.actor,
        }
        acceptance["first_item"] = first_item
        record["acceptance"] = acceptance
        if not within:
            self._add_alert(
                record,
                ALERT_TIMEOUT,
                "接手计时超出 NFR-010 基线：%.1f s > %d s"
                % (elapsed, limit_seconds),
                elapsed_seconds=round(elapsed, 3),
                limit_seconds=limit_seconds,
            )
        self._save(record)
        return copy.deepcopy(first_item)

    # ---- 越权拒绝 ----

    def authorize(self, handover_id, worker_id, permission):
        """操作授权校验：移交完成后旧成员一律拒绝（AC-04 越权用例）。"""
        record = self._require_record(handover_id)
        if not isinstance(permission, str) or not permission.strip():
            raise HandoverError(
                REASON_PERMISSION_DENIED, "待校验权限必须为非空字符串"
            )
        permission = permission.strip()
        worker_id = worker_id.strip() if isinstance(worker_id, str) else worker_id
        if (
            worker_id == record["worker_id"]
            and record["status"] in (STATUS_TRANSFERRED, STATUS_CONFIRMED)
        ):
            self._deny(
                record,
                "旧成员权限已回收，拒绝操作：%s（%s）" % (worker_id, permission),
                handover_id=handover_id,
                worker_id=worker_id,
                permission=permission,
            )
        permissions = self._identity_permissions(worker_id, strict=False)
        if permission not in permissions:
            self._deny(
                record,
                "缺少操作权限：%s（%s）" % (permission, worker_id),
                handover_id=handover_id,
                worker_id=worker_id,
                permission=permission,
            )
        return True

    def _deny(self, record, message, **details):
        self._add_alert(record, ALERT_LEGACY_PERMISSION, message, **details)
        self._save(record)
        raise HandoverError(REASON_PERMISSION_DENIED, message, **details)

    # ---- 查询 ----

    def get(self, handover_id):
        return self._require_record(handover_id)

    def list_handovers(self, worker_id=None):
        records = self.store.list_values()
        if worker_id is not None:
            records = [item for item in records if item.get("worker_id") == worker_id]
        return records

    # ---- 采集 ----

    def _collect(self, worker_id, task_id=None):
        tasks = self._in_progress_tasks()
        return {
            SECTION_DESIGN_DECISIONS: self._collect_design_decisions(),
            SECTION_USER_FEEDBACK: self._collect_user_feedback(),
            SECTION_INTERFACE_CONTRACTS: self._collect_interface_contracts(tasks),
            SECTION_IN_PROGRESS_TASKS: self._collect_task_items(tasks),
            SECTION_PERSONAL_MEMORY: self._collect_memory(worker_id),
            SECTION_CONTEXT_SUMMARY: self._collect_context(tasks, task_id, worker_id),
            SECTION_PERMISSIONS_TODO: self._collect_permissions(worker_id, tasks),
        }

    def _in_progress_tasks(self):
        if self.task_registry is None:
            return []
        tasks = {}
        for status in self.catalog.in_progress_statuses:
            for task in self.task_registry.list(project=self.project, status=status):
                tasks[task.task_id] = task
        return [tasks[key] for key in sorted(tasks)]

    @staticmethod
    def _message_text(payload):
        for key in ("body", "decision", "title", "note", "text"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    def _collect_design_decisions(self):
        if self.blackboard is None:
            return []
        exported = self.blackboard.export_decisions(self._space_ids_for())
        items = []
        for decision in exported.get("decisions", []):
            items.append(
                {
                    "ref": decision.get("message_id"),
                    "space_id": decision.get("space_id"),
                    "decision": decision.get("decision"),
                    "basis": self._decision_basis(
                        decision.get("space_id"), decision.get("seq")
                    ),
                    "actor": decision.get("actor"),
                    "at": decision.get("at"),
                    "task_id": decision.get("task_id"),
                    "doc_version": decision.get("doc_version"),
                    "git_sha": decision.get("git_sha"),
                }
            )
        return items

    def _decision_basis(self, space_id, decision_seq):
        """判断依据：决策前同空间的讨论/知识共享/评审消息摘录（可追溯）。"""
        if self.blackboard is None or not isinstance(decision_seq, int):
            return ""
        basis = []
        for message in self.blackboard.messages(space_id):
            seq = message.get("seq")
            if not isinstance(seq, int) or seq >= decision_seq:
                continue
            if message.get("kind") not in (
                "discussion",
                "knowledge_share",
                "review_feedback",
                "progress_report",
            ):
                continue
            text = self._message_text(message.get("payload") or {})
            if text:
                basis.append("%s#%d: %s" % (message.get("kind"), seq, text))
        return "；".join(basis[-3:])

    def _collect_user_feedback(self):
        if self.blackboard is None:
            return []
        items = []
        for space_id in self._space_ids_for():
            for message in self.blackboard.messages(space_id):
                if message.get("kind") != "user_participation":
                    continue
                payload = message.get("payload") or {}
                items.append(
                    {
                        "ref": message.get("message_id"),
                        "space_id": space_id,
                        "user": payload.get("user"),
                        "role": payload.get("role"),
                        "body": payload.get("body"),
                        "at": message.get("at"),
                        "task_id": payload.get("task_id"),
                        "blocked_reason": payload.get("blocked_reason"),
                        "waiting_on": payload.get("waiting_on"),
                        "attempted_paths": payload.get("attempted_paths") or [],
                    }
                )
        return items

    def _collect_interface_contracts(self, tasks):
        if self.artifacts is None:
            return []
        # 契约必须可归到本次交接的进行中任务：无条件按 task_id 收窄。
        # 无进行中任务时 task_ids 为空集 → 一条都不收（旧实现会旁路过滤，
        # 把其它任务乃至全部契约产物误收进交接包）。
        task_ids = {task.task_id for task in tasks}
        items = []
        for record in self.artifacts.list():
            if record.get("kind") not in self.catalog.interface_contract_kinds:
                continue
            if record.get("task_id") not in task_ids:
                continue
            items.append(
                {
                    "artifact_id": record.get("artifact_id"),
                    "task_id": record.get("task_id"),
                    "name": record.get("name"),
                    "path": record.get("path"),
                    "kind": record.get("kind"),
                    "doc_version": record.get("doc_version"),
                    "git_sha": record.get("git_sha"),
                }
            )
        return items

    def _checkpoint_of(self, task_id):
        if self.checkpoint_manager is None:
            return None
        try:
            checkpoint = self.checkpoint_manager.load_latest(task_id)
        except Exception as exc:  # 检查点读失败不阻断打包，但必须留告警与包内标记
            logger.warning(
                "handover_checkpoint_unreadable task_id=%s error=%s: %s",
                task_id,
                type(exc).__name__,
                exc,
            )
            return {
                "unreadable": True,
                "cause": getattr(exc, "reason", type(exc).__name__),
            }
        if not checkpoint:
            return None
        return {
            "checkpoint_id": checkpoint.get("checkpoint_id"),
            "completed_steps": list(checkpoint.get("completed_steps") or []),
            "created_at": checkpoint.get("created_at"),
        }

    def _collect_task_items(self, tasks):
        items = []
        for task in tasks:
            items.append(
                {
                    "task_id": task.task_id,
                    "title": task.title,
                    "status": task.status,
                    "project": task.project,
                    "assignee": task.assignee,
                    "priority": task.priority,
                    "updated_at": task.updated_at,
                    "checkpoint": self._checkpoint_of(task.task_id),
                }
            )
        return items

    def _collect_memory(self, worker_id):
        if self.memory_manager is None:
            return []
        items = []
        for entry in self.memory_manager.list(layer=LAYER_PERSONAL, status=STATUS_VALID):
            if (entry.get("scope") or {}).get("id") != worker_id:
                continue
            items.append(
                {
                    "kind": "personal",
                    "entry_id": entry.get("entry_id"),
                    "content": entry.get("content"),
                    "topics": list(entry.get("topics") or []),
                    "source": copy.deepcopy(entry.get("source")),
                    "binding": copy.deepcopy(entry.get("binding")),
                    "created_at": entry.get("created_at"),
                }
            )
        for entry in self.memory_manager.list(
            layer=LAYER_ORGANIZATION, status=STATUS_VALID
        ):
            items.append(
                {
                    "kind": "organization_reference",
                    "entry_id": entry.get("entry_id"),
                    "content": entry.get("content"),
                    "topics": list(entry.get("topics") or []),
                    "verified": bool(entry.get("verified")),
                    "shareable": bool(entry.get("shareable")),
                }
            )
        return items

    def _recall_context(self, worker_id):
        context = {"worker_id": worker_id}
        if self.project:
            context["project"] = self.project
        if self.identity_registry is not None:
            profile = self._profile(worker_id)
            if profile is not None:
                department = profile.attributes.get("department")
                if isinstance(department, str) and department.strip():
                    context["department"] = department.strip()
        return context

    def _collect_context(self, tasks, task_id, worker_id):
        if self.context_manager is None:
            return []
        task_ids = [task.task_id for task in tasks]
        if task_id and task_id not in task_ids:
            task_ids.append(task_id)
        recall = self._recall_context(worker_id)
        items = []
        for current in task_ids:
            summary = self.context_manager.summarize(
                task_id=current, recall_context=recall
            )
            items.append(
                {
                    "kind": "task_summary",
                    "task_id": current,
                    "sections": copy.deepcopy(summary.get("sections")),
                    "text": summary.get("text"),
                }
            )
        return items

    def _identity_permissions(self, worker_id, strict=True):
        """读取身份权限清单；读取失败默认 fail-closed（不降级为空集）。

        `strict=False` 仅用于 `authorize` 的拒绝判定路径：读取失败即视为无权，
        由调用方记录越权证据并拒绝（仍是 fail-closed，不静默放行）。
        """
        if self.identity_registry is None:
            return []
        if not isinstance(worker_id, str) or not worker_id.strip():
            if not strict:
                return []
            raise HandoverError(
                REASON_INVALID_WORKER,
                "Worker 身份 ID 必须为非空字符串：%r" % (worker_id,),
                worker_id=worker_id,
            )
        try:
            attributes = self.identity_registry.get_attributes(
                worker_id.strip(), ["permission"]
            )
        except IdentityError as exc:
            if not strict:
                return []
            raise HandoverError(
                REASON_IDENTITY_UNAVAILABLE,
                "Worker 权限不可读：%s" % exc.message,
                worker_id=worker_id,
                cause=exc.reason,
            )
        permissions = attributes.get("permission") or []
        return [item for item in permissions if isinstance(item, str) and item.strip()]

    def _collect_permissions(self, worker_id, tasks):
        items = []
        permissions = self._identity_permissions(worker_id)
        if permissions:
            items.append(
                {
                    "kind": "identity_permission",
                    "worker_id": worker_id,
                    "permissions": sorted(permissions),
                }
            )
        if self.organization_manager is not None:
            for record in self._active_organizations():
                members = record.get("members") or []
                if worker_id not in members:
                    continue
                items.append(
                    {
                        "kind": "organization_role",
                        "object_id": record.get("object_id"),
                        "object_kind": record.get("kind"),
                        "name": record.get("name"),
                        "role": (
                            "lead"
                            if record.get("lead_worker_id") == worker_id
                            else "member"
                        ),
                        "decision_authority": list(
                            record.get("decision_authority") or []
                        ),
                    }
                )
        profile = self._profile(worker_id)
        if profile is not None:
            for operation in profile.pending_operations:
                items.append(
                    {"kind": "pending_operation", "operation": str(operation)}
                )
        for task in tasks:
            if task.assignee == worker_id:
                items.append(
                    {
                        "kind": "todo_task",
                        "task_id": task.task_id,
                        "title": task.title,
                        "status": task.status,
                    }
                )
        return items

    # ---- 零丢失比对键 ----

    def _expected_zero_loss(self, worker_id):
        expected = {
            SECTION_DESIGN_DECISIONS: set(),
            SECTION_USER_FEEDBACK: set(),
            SECTION_IN_PROGRESS_TASKS: set(),
            SECTION_PERSONAL_MEMORY: set(),
        }
        if self.blackboard is not None:
            exported = self.blackboard.export_decisions(self._space_ids_for())
            expected[SECTION_DESIGN_DECISIONS] = {
                item.get("message_id")
                for item in exported.get("decisions", [])
                if item.get("message_id")
            }
            for space_id in self._space_ids_for():
                for message in self.blackboard.messages(space_id):
                    if (
                        message.get("kind") == "user_participation"
                        and message.get("message_id")
                    ):
                        expected[SECTION_USER_FEEDBACK].add(message["message_id"])
        expected[SECTION_IN_PROGRESS_TASKS] = {
            task.task_id for task in self._in_progress_tasks()
        }
        if self.memory_manager is not None:
            for entry in self.memory_manager.list(
                layer=LAYER_PERSONAL, status=STATUS_VALID
            ):
                if (entry.get("scope") or {}).get("id") == worker_id and entry.get(
                    "entry_id"
                ):
                    expected[SECTION_PERSONAL_MEMORY].add(entry["entry_id"])
        return expected

    def _packaged_keys(self, package):
        sections = package.get("sections") or {}
        packaged = {}
        for name, key in _ZERO_LOSS_KEYS.items():
            packaged[name] = {
                item.get(key)
                for item in sections.get(name) or []
                if item.get(key)
            }
        packaged[SECTION_PERSONAL_MEMORY] = {
            item.get("entry_id")
            for item in sections.get(SECTION_PERSONAL_MEMORY) or []
            if item.get("kind") == "personal" and item.get("entry_id")
        }
        return packaged

    # ---- 组织岗位移交 ----

    def _transfer_organizations(self, old_worker, new_worker, actor, handover_id):
        if self.organization_manager is None:
            return []
        moved = []
        for record in self._active_organizations():
            members = list(record.get("members") or [])
            if old_worker not in members:
                continue
            was_lead = record.get("lead_worker_id") == old_worker
            if was_lead:
                # 负责人必须在成员表内：先并入新成员 → 移交负责人 → 再移除旧成员
                with_new = list(members)
                if new_worker not in with_new:
                    with_new.append(new_worker)
                self.organization_manager.adjust(
                    record["object_id"],
                    {"members": with_new},
                    actor=actor,
                    reason="handover:%s" % handover_id,
                )
                self.organization_manager.assign_lead(
                    record["object_id"],
                    new_worker,
                    actor=actor,
                    reason="handover_lead:%s" % handover_id,
                )
                without_old = [
                    member for member in with_new if member != old_worker
                ]
                self.organization_manager.adjust(
                    record["object_id"],
                    {"members": without_old},
                    actor=actor,
                    reason="handover_release:%s" % handover_id,
                )
            else:
                updated_members = [
                    new_worker if member == old_worker else member
                    for member in members
                ]
                if new_worker not in updated_members:
                    updated_members.append(new_worker)
                self.organization_manager.adjust(
                    record["object_id"],
                    {"members": updated_members},
                    actor=actor,
                    reason="handover:%s" % handover_id,
                )
            moved.append(
                {
                    "object_id": record["object_id"],
                    "kind": record.get("kind"),
                    "name": record.get("name"),
                    "lead_transferred": was_lead,
                }
            )
        return moved


__all__ = ["HandoverManager"]