"""五层记忆管理器：四类写入通道、分层召回、冲突识别与失效管理。"""

import copy
import json

from ..identity.clock import utc_now
from .catalog import MemoryCatalog
from .constants import (
    ACTION_CONFLICT_FLAG,
    ACTION_CREATE,
    ACTION_EXPIRE,
    ACTION_SUPERSEDE,
    LAYER_GROUP,
    LAYER_ORGANIZATION,
    LAYER_PERSONAL,
    LAYER_PROJECT,
    LAYERS,
    MEMORY_NAMESPACES,
    SCOPE_KIND_DEPARTMENT,
    SCOPE_KIND_GROUP,
    SCOPE_KIND_ORGANIZATION,
    SCOPE_KIND_PROJECT,
    SCOPE_KIND_WORKER,
    SOURCE_KIND_ARTIFACT,
    SOURCE_KIND_BLACKBOARD_DECISION,
    SOURCE_KIND_BLACKBOARD_KNOWLEDGE,
    SOURCE_KIND_BLACKBOARD_RESULT,
    SOURCE_KIND_ORGANIZATION_REGISTRATION,
    SOURCE_KIND_WORK_RECORD,
    STATUS_EXPIRED,
    STATUS_SUPERSEDED,
    STATUS_VALID,
)
from .errors import (
    REASON_INVALID_CONFLICT_TARGET,
    REASON_INVALID_ENTRY,
    REASON_UNKNOWN_LAYER,
    MemoryError,
)
from .model import dedupe_key, entry_namespace, validate_entry


# 归属字段由写入通道本身决定（层/来源/适用范围/绑定），不接受经 kwargs 覆盖：
# 放行会把「哪一层、哪个范围」的话事权交给调用方，等于绕过 NFR-008 归属约束。
RESERVED_CHANNEL_FIELDS = ("layer", "source", "scope", "binding")


def _merge_optional(payload, kwargs):
    """合并通道可选字段；命中归属字段即拒绝（fail-closed，不静默丢弃）。"""
    blocked = sorted(set(kwargs) & set(RESERVED_CHANNEL_FIELDS))
    if blocked:
        raise MemoryError(
            REASON_INVALID_ENTRY,
            "写入通道不接受经参数覆盖归属字段：%s" % "/".join(blocked),
            fields=blocked,
        )
    payload.update(kwargs)
    return payload


def _content_from(value, keys, fallback):
    for key in keys:
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return fallback


class MemoryManager:
    """记忆门面：写入沉淀、分层召回合并、冲突标记与失效状态管理。"""

    def __init__(
        self,
        store,
        catalog=None,
        now_fn=None,
        git_sha=None,
        default_doc_version="v1.0",
    ):
        if store is None:
            raise MemoryError(REASON_INVALID_ENTRY, "MemoryManager 必须装配 MemoryStore")
        self.catalog = catalog or MemoryCatalog.load()
        self.store = store
        if getattr(self.store, "catalog", None) is None:
            self.store.catalog = self.catalog
        self._now_fn = now_fn or utc_now
        self._git_sha = git_sha or (lambda: "0" * 40)
        self.default_doc_version = default_doc_version
        self._index = None

    # ---- 基础读写 ----

    def _now(self):
        return self._now_fn()

    def invalidate_cache(self):
        """使召回的层内索引失效（外部经 store 批量写入后调用）。"""
        self._index = None

    def _binding(self, git_sha=None, doc_version=None):
        value = git_sha
        if value is None:
            value = self._git_sha()
        return {"git_sha": value, "doc_version": doc_version or self.default_doc_version}

    def _load_index(self):
        if self._index is None:
            self._index = self.store.snapshot()
        return self._index

    def add_entry(self, payload):
        """写入一条记忆条目（含归属校验与创建留痕）。"""
        now = self._now()
        prepared = copy.deepcopy(payload)
        prepared.setdefault("created_at", now)
        prepared.setdefault("updated_at", now)
        entry = validate_entry(prepared, self.catalog)
        if not entry["history"]:
            entry["history"].append({"at": now, "action": ACTION_CREATE})
        entry["updated_at"] = now
        namespace = entry_namespace(entry, self.catalog)
        self.store.put(namespace, entry["entry_id"], entry)
        self.invalidate_cache()
        return copy.deepcopy(entry)

    def add_entries(self, payloads):
        return [self.add_entry(payload) for payload in payloads]

    def get(self, entry_id):
        for namespace in MEMORY_NAMESPACES:
            record = self.store.get(namespace, entry_id)
            if record is not None:
                return record
        return None

    def list(self, layer=None, status=None):
        namespaces = MEMORY_NAMESPACES
        if layer is not None:
            if layer not in self.catalog.layers:
                raise MemoryError(REASON_UNKNOWN_LAYER, "未声明的记忆层级：%r" % (layer,), layer=layer)
            namespaces = (self.catalog.namespace_for(layer),)
        entries = []
        for namespace in namespaces:
            for entry in self.store.list_values(namespace):
                if status is not None and entry.get("status") != status:
                    continue
                entries.append(entry)
        return entries

    def counts(self):
        return {namespace: self.store.count(namespace) for namespace in MEMORY_NAMESPACES}

    # ---- 四类写入通道 ----

    def settle_from_work_record(self, work_record, worker_id, **kwargs):
        """个人记忆：由持久化 `WorkRecordLog` 工作记录沉淀（维度=Worker）。"""
        if not isinstance(work_record, dict) or not work_record.get("record_id"):
            raise MemoryError(
                REASON_INVALID_ENTRY, "工作记录缺少 record_id", work_record=work_record
            )
        content = kwargs.pop(
            "content",
            None,
        ) or _content_from(
            work_record.get("payload") or {},
            ("content", "summary", "note", "reason"),
            "%s: %s"
            % (
                work_record.get("kind", "work_record"),
                json.dumps(work_record.get("payload") or {}, ensure_ascii=False, sort_keys=True),
            ),
        )
        payload = {
            "layer": LAYER_PERSONAL,
            "content": content,
            "topics": kwargs.pop("topics", None),
            "source": {
                "kind": SOURCE_KIND_WORK_RECORD,
                "ref": work_record["record_id"],
                "task_id": work_record.get("task_id"),
                "record_kind": work_record.get("kind"),
                "at": work_record.get("at"),
            },
            "scope": {"kind": SCOPE_KIND_WORKER, "id": worker_id},
            "binding": self._binding(kwargs.pop("git_sha", None), kwargs.pop("doc_version", None)),
        }
        _merge_optional(payload, kwargs)
        return self.add_entry(payload)

    def settle_from_blackboard_message(self, message, space=None, **kwargs):
        """小组/部门记忆：由黑板 decision_record / knowledge_share / result_publication 沉淀。"""
        if not isinstance(message, dict) or not message.get("message_id"):
            raise MemoryError(
                REASON_INVALID_ENTRY, "黑板消息缺少 message_id", envelope=message
            )
        kind = message.get("kind")
        targets = self.catalog.blackboard_message_layers.get(kind)
        if not targets:
            raise MemoryError(
                REASON_INVALID_ENTRY,
                "该黑板消息类型不沉淀为记忆：%r" % (kind,),
                kind=kind,
            )
        space = space or {}
        space_kind = space.get("space_kind")
        layer = self.catalog.space_kind_layer.get(space_kind)
        if layer not in targets:
            raise MemoryError(
                REASON_INVALID_ENTRY,
                "空间类型 %r 与消息类型 %r 的沉淀目标层不匹配" % (space_kind, kind),
                kind=kind,
                space_kind=space_kind,
            )
        space_id = message.get("space_id")
        source_scope_id = space.get("source_object_id") or kwargs.pop("scope_id", None)
        if not source_scope_id:
            raise MemoryError(
                REASON_INVALID_ENTRY,
                "黑板消息缺少挂接主体（空间 source_object_id / scope_id）",
                space_id=space_id,
            )
        scope_kind = (
            SCOPE_KIND_GROUP if layer == LAYER_GROUP else SCOPE_KIND_DEPARTMENT
        )
        source_kinds = {
            "decision_record": SOURCE_KIND_BLACKBOARD_DECISION,
            "knowledge_share": SOURCE_KIND_BLACKBOARD_KNOWLEDGE,
            "result_publication": SOURCE_KIND_BLACKBOARD_RESULT,
        }
        source_kind = source_kinds[str(kind)]
        body = message.get("payload") or {}
        content = kwargs.pop("content", None) or _content_from(
            body,
            ("decision", "title", "body", "note"),
            "%s: %s" % (kind, json.dumps(body, ensure_ascii=False, sort_keys=True)),
        )
        refs = message.get("refs") or {}
        payload = {
            "layer": layer,
            "content": content,
            "topics": kwargs.pop("topics", None),
            "source": {
                "kind": source_kind,
                "ref": message["message_id"],
                "space_id": space_id,
                "kind_detail": kind,
                "actor": message.get("actor"),
                "at": message.get("at"),
            },
            "scope": {"kind": scope_kind, "id": source_scope_id},
            "binding": self._binding(
                kwargs.pop("git_sha", None) or refs.get("git_sha"),
                kwargs.pop("doc_version", None) or refs.get("doc_version"),
            ),
        }
        _merge_optional(payload, kwargs)
        return self.add_entry(payload)

    def link_project_artifact(self, artifact, project_id, **kwargs):
        """项目记忆：关联工程产物（需求/架构/代码/测试）引用，绑定沿用产物口径。"""
        if not isinstance(artifact, dict) or not artifact.get("artifact_id"):
            raise MemoryError(
                REASON_INVALID_ENTRY, "产物记录缺少 artifact_id", artifact=artifact
            )
        content = kwargs.pop("content", None) or _content_from(
            artifact,
            ("name",),
            "%s %s" % (artifact.get("kind", "artifact"), artifact["artifact_id"]),
        )
        payload = {
            "layer": LAYER_PROJECT,
            "content": content,
            "topics": kwargs.pop("topics", None),
            "source": {
                "kind": SOURCE_KIND_ARTIFACT,
                "ref": artifact["artifact_id"],
                "kind_detail": artifact.get("kind"),
                "path": artifact.get("path") or "",
                "task_id": artifact.get("task_id"),
            },
            "scope": {"kind": SCOPE_KIND_PROJECT, "id": project_id},
            "binding": self._binding(
                kwargs.pop("git_sha", None) or artifact.get("git_sha"),
                kwargs.pop("doc_version", None) or artifact.get("doc_version"),
            ),
        }
        _merge_optional(payload, kwargs)
        return self.add_entry(payload)

    def register_organization_experience(self, content, actor, **kwargs):
        """组织记忆：跨项目复用经验登记接口（供任务 30 / 组织侧复用）。"""
        ref = kwargs.pop("ref", None) or "org_registration:%s" % self._now()
        verified = kwargs.pop("verified", False)
        payload = {
            "layer": LAYER_ORGANIZATION,
            "content": content,
            "topics": kwargs.pop("topics", None),
            "source": {
                "kind": SOURCE_KIND_ORGANIZATION_REGISTRATION,
                "ref": ref,
                "actor": actor,
            },
            "scope": {"kind": SCOPE_KIND_ORGANIZATION, "id": "org"},
            "verified": verified,
            "shareable": kwargs.pop("shareable", verified),
            "binding": self._binding(kwargs.pop("git_sha", None), kwargs.pop("doc_version", None)),
        }
        _merge_optional(payload, kwargs)
        return self.add_entry(payload)

    # ---- 分层召回 ----

    @staticmethod
    def _scope_ids(value):
        if value is None:
            return set()
        if isinstance(value, str):
            return {value}
        if isinstance(value, (list, tuple, set)):
            return {item for item in value if isinstance(item, str) and item}
        return set()

    def _in_scope(self, entry, context):
        scope = entry.get("scope") or {}
        kind, scope_id = scope.get("kind"), scope.get("id")
        if kind == SCOPE_KIND_WORKER:
            return scope_id == context.get("worker_id")
        if kind == SCOPE_KIND_GROUP:
            return scope_id in self._scope_ids(context.get("groups"))
        if kind == SCOPE_KIND_DEPARTMENT:
            allowed = self._scope_ids(context.get("departments")) | self._scope_ids(
                context.get("department")
            )
            return scope_id in allowed
        if kind == SCOPE_KIND_PROJECT:
            # NFR-008：项目记忆跨项目默认拒绝，只放行显式声明的当前项目
            return scope_id == context.get("project")
        if kind == SCOPE_KIND_ORGANIZATION:
            if entry.get("verified") or self.catalog.include_organization_unverified:
                return True
            return False
        return False

    def recall(self, context, top_k=None, include_invalid=False):
        """分层召回 → 合并去重 → 排序 → top-20；默认排除失效条目。"""
        if context is not None and not isinstance(context, dict):
            raise MemoryError(REASON_INVALID_ENTRY, "召回上下文必须是对象", context=context)
        context = context or {}
        limit = top_k if top_k is not None else self.catalog.top_k
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise MemoryError(REASON_INVALID_ENTRY, "top_k 必须是正整数：%r" % (limit,))

        index = self._load_index()
        excluded = {"invalid_status": 0, "out_of_scope": 0, "unverified_organization": 0}
        candidates = []
        for layer in LAYERS:
            for entry in index.get(self.catalog.namespace_for(layer), []):
                status = entry.get("status")
                if not include_invalid and status != STATUS_VALID:
                    excluded["invalid_status"] += 1
                    continue
                if not self._in_scope(entry, context):
                    scope = entry.get("scope") or {}
                    if (
                        scope.get("kind") == SCOPE_KIND_ORGANIZATION
                        and not entry.get("verified")
                        and not self.catalog.include_organization_unverified
                    ):
                        excluded["unverified_organization"] += 1
                    else:
                        excluded["out_of_scope"] += 1
                    continue
                candidates.append(entry)

        seen = {}
        order = []
        for entry in candidates:
            key = dedupe_key(entry, self.catalog)
            previous = seen.get(key)
            if previous is None:
                seen[key] = entry
                order.append(key)
                continue
            if self._is_better(entry, previous):
                seen[key] = entry
        merged = [seen[key] for key in order]
        # 稳定多趟排序：层权重降序 → 时间倒序 → 条目 ID 升序（结果确定、可复算）
        merged.sort(key=lambda item: item.get("entry_id", ""))
        merged.sort(key=lambda item: item.get("created_at", ""), reverse=True)
        merged.sort(key=lambda item: -self.catalog.weight_for(item.get("layer")))
        selected = merged[:limit]

        by_layer = {layer: 0 for layer in LAYERS}
        for entry in selected:
            by_layer[entry["layer"]] = by_layer.get(entry["layer"], 0) + 1
        return {
            "entries": [copy.deepcopy(entry) for entry in selected],
            "count": len(selected),
            "top_k": limit,
            "candidates": len(candidates),
            "deduped": len(merged),
            "by_layer": by_layer,
            "excluded": excluded,
        }

    def _is_better(self, entry, previous):
        """去重时保留更优条目：层权重更高优先，同权重取更新的条目。"""
        key = (
            self.catalog.weight_for(entry.get("layer")),
            entry.get("created_at", ""),
        )
        other = (
            self.catalog.weight_for(previous.get("layer")),
            previous.get("created_at", ""),
        )
        return key > other

    # ---- 失效管理（不物理删除，保留可追溯）----

    def _locate(self, entry_id):
        for namespace in MEMORY_NAMESPACES:
            record = self.store.get(namespace, entry_id)
            if record is not None:
                return namespace, record
        raise MemoryError(
            REASON_INVALID_ENTRY, "记忆条目不存在：%r" % (entry_id,), entry_id=entry_id
        )

    def _transition(self, entry_id, status, action, reason="", **extra):
        namespace, entry = self._locate(entry_id)
        if status not in self.catalog.statuses:
            raise MemoryError(REASON_INVALID_ENTRY, "非法状态：%r" % (status,), status=status)
        now = self._now()
        entry["status"] = status
        entry["updated_at"] = now
        entry.update(extra)
        entry.setdefault("history", []).append(
            {"at": now, "action": action, "reason": reason}
        )
        self.store.put(namespace, entry_id, entry)
        self.invalidate_cache()
        return copy.deepcopy(entry)

    def expire(self, entry_id, reason=""):
        """标记失效（expired），不物理删除；默认召回排除。"""
        return self._transition(entry_id, STATUS_EXPIRED, ACTION_EXPIRE, reason=reason)

    def supersede(self, entry_id, superseded_by, reason=""):
        """标记被取代（superseded），保留可追溯的替代关系。"""
        if not isinstance(superseded_by, str) or not superseded_by.strip():
            raise MemoryError(
                REASON_INVALID_ENTRY,
                "supersede 必须给出替代条目 ID",
                entry_id=entry_id,
            )
        _, old = self._locate(entry_id)
        replacement_id = superseded_by.strip()
        if replacement_id == entry_id:
            raise MemoryError(
                REASON_INVALID_ENTRY,
                "supersede 不接受条目取代自身",
                entry_id=entry_id,
            )
        _, replacement = self._locate(replacement_id)
        if old.get("layer") != replacement.get("layer"):
            raise MemoryError(
                REASON_INVALID_ENTRY,
                "替代条目必须与被取代条目同层",
                entry_id=entry_id,
                superseded_by=superseded_by,
            )
        return self._transition(
            entry_id,
            STATUS_SUPERSEDED,
            ACTION_SUPERSEDE,
            reason=reason,
            superseded_by=superseded_by.strip(),
        )

    # ---- 冲突识别 ----

    def _design_list(self, current_design):
        """归一化当前已确认设计：主判据字段与主题字段取自模型目录（配置驱动）。

        `conflict.primary_fields`（默认 doc_version + git_sha）为主判据、
        `conflict.topic_field` 决定参与比对的主题字段；两者都不在本类写死，
        改配置即改判据口径。
        """
        if isinstance(current_design, dict):
            designs = [current_design]
        elif isinstance(current_design, list) and all(
            isinstance(item, dict) for item in current_design
        ):
            designs = list(current_design)
        else:
            raise MemoryError(
                REASON_INVALID_CONFLICT_TARGET,
                "当前已确认设计必须是对象或其列表",
                current_design=current_design,
            )
        primary_fields = self.catalog.conflict_primary_fields
        topic_field = self.catalog.conflict_topic_field
        normalized = []
        for design in designs:
            binding = {}
            for field in primary_fields:
                value = design.get(field)
                if field == "doc_version":
                    if not isinstance(value, str) or not value.strip():
                        raise MemoryError(
                            REASON_INVALID_CONFLICT_TARGET,
                            "当前已确认设计必须带 doc_version",
                            design=design,
                        )
                    value = value.strip()
                binding[field] = value
            topics = design.get(topic_field) or []
            if not isinstance(topics, list):
                raise MemoryError(
                    REASON_INVALID_CONFLICT_TARGET,
                    "%s 必须是列表" % topic_field,
                    design=design,
                )
            normalized.append(
                {
                    "binding": binding,
                    "topics": [str(item).strip() for item in topics if str(item).strip()],
                }
            )
        return normalized

    def detect_conflicts(self, recalled, current_design):
        """召回结果与当前已确认需求/设计比对；返回冲突清单与提示载荷（不落盘）。

        判据（配置驱动）：主题字段交集决定比较范围；交集非空时逐项比较
        `conflict.primary_fields`——**全部一致即不构成冲突**，任一项不一致即冲突。
        设计侧未给出的主判据字段不参与比较（避免用缺省值制造误报）。
        """
        entries = recalled.get("entries", []) if isinstance(recalled, dict) else list(recalled)
        designs = self._design_list(current_design)
        primary_fields = self.catalog.conflict_primary_fields
        topic_field = self.catalog.conflict_topic_field
        conflicts = []
        for entry in entries:
            entry_topics = set(entry.get(topic_field) or [])
            if not entry_topics:
                continue
            binding = entry.get("binding") or {}
            for design in designs:
                overlap = sorted(entry_topics & set(design["topics"]))
                if not overlap:
                    continue
                comparable = [
                    field
                    for field in primary_fields
                    if design["binding"].get(field) is not None
                ]
                mismatched = [
                    field
                    for field in comparable
                    if binding.get(field) != design["binding"].get(field)
                ]
                if not mismatched:
                    continue  # 主判据全部一致，不构成冲突
                hint = (
                    "记忆 %s（层 %s）基于 %s，与当前已确认设计 %s 在主题 %s 上不一致，"
                    "请核对后再采信"
                    % (
                        entry.get("entry_id"),
                        entry.get("layer"),
                        "/".join(
                            "%s=%s" % (field, binding.get(field)) for field in mismatched
                        ),
                        "/".join(
                            "%s=%s" % (field, design["binding"].get(field))
                            for field in mismatched
                        ),
                        "/".join(overlap),
                    )
                )
                conflicts.append(
                    {
                        "entry_id": entry.get("entry_id"),
                        "layer": entry.get("layer"),
                        "topics": overlap,
                        "mismatched_fields": mismatched,
                        "entry_doc_version": binding.get("doc_version"),
                        "entry_git_sha": binding.get("git_sha"),
                        "current_doc_version": design["binding"].get("doc_version"),
                        "current_git_sha": design["binding"].get("git_sha"),
                        "hint": hint,
                    }
                )
                break
        return {
            "checked": len(entries),
            "count": len(conflicts),
            "conflicts": conflicts,
            "hint": conflicts[0]["hint"] if conflicts else "",
        }

    def flag_conflicts(self, recalled, current_design):
        """识别并标记冲突（条目置 conflict 标记 + 留痕），返回带提示的召回结果。"""
        report = self.detect_conflicts(recalled, current_design)
        now = self._now()
        by_id = {item["entry_id"]: item for item in report["conflicts"]}
        for entry in recalled.get("entries", []):
            conflict = by_id.get(entry.get("entry_id"))
            if conflict is None:
                continue
            namespace, record = self._locate(entry["entry_id"])
            record["conflict"] = {
                "detected": True,
                "at": now,
                "current_doc_version": conflict["current_doc_version"],
                "current_git_sha": conflict["current_git_sha"],
                "topics": conflict["topics"],
                "hint": conflict["hint"],
            }
            record["updated_at"] = now
            record.setdefault("history", []).append(
                {
                    "at": now,
                    "action": ACTION_CONFLICT_FLAG,
                    "reason": conflict["hint"],
                }
            )
            self.store.put(namespace, record["entry_id"], record)
            entry["conflict"] = copy.deepcopy(record["conflict"])
        self.invalidate_cache()
        return report


__all__ = ["MemoryManager"]