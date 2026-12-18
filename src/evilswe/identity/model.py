"""Worker 身份模型：十项属性、唯一标识、序列化与属性/经历变更。

十项属性的字段定义以 SRS v1.0 §4.2 为准；属性清单与可变性由属性目录
（`config/identity-attributes.json`）声明，本模块不硬编码属性名清单（NFR-004）。
"""

import copy
import re
import uuid

from .clock import utc_now
from .constants import (
    EXTENSION_ATTRIBUTE,
    SCHEMA_VERSION,
    STATUSES,
    STATUS_CREATED,
    TASK_STATUSES,
    WORKER_ID_PATTERN,
    WORKER_ID_PREFIX,
)
from .errors import (
    REASON_INCOMPLETE_PROFILE,
    REASON_INVALID_ATTRIBUTE,
    REASON_INVALID_WORKER_ID,
    REASON_IMMUTABLE_ATTRIBUTE,
    IdentityError,
)


def _require_worker_id(worker_id):
    if not isinstance(worker_id, str) or not re.match(WORKER_ID_PATTERN, worker_id):
        raise IdentityError(
            REASON_INVALID_WORKER_ID,
            "身份 ID 形态非法：%r" % (worker_id,),
            worker_id=worker_id,
        )
    return worker_id


def _normalize_extension(value):
    """扩展承载体（FR-1.3）：必须是对象，承载未在属性目录声明的额外键。

    单独成桶而不是散在属性表顶层，保证「顶层属性 = 目录声明」这一不变量，
    未声明的顶层键仍按 `invalid_attribute` 拒绝（拼写错误不会被静默收留）。
    """
    if not isinstance(value, dict):
        raise IdentityError(
            REASON_INVALID_ATTRIBUTE,
            "extension 必须为对象（扩展承载体）",
            extension=value,
        )
    return copy.deepcopy(value)


def validate_soul_pointer(value):
    """SOUL 版本指针结构自洽校验（任务 02 挂接点）。

    soul 属性承载「身份 → 当前 SOUL 版本」指针：`{ref, version}`。
    本校验只保证结构自洽（ref 非空字符串、version 正整数），不感知
    SOUL 构件存在；ref 与 worker_id 的绑定由 soul 构件的安装路径建立。
    create / apply_attribute_changes / from_dict 三条路径统一生效，
    防止坏指针绕过挂接校验落盘。
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        raise IdentityError(
            REASON_INVALID_ATTRIBUTE,
            "soul 属性必须为对象（SOUL 版本指针）",
            soul=value,
        )
    ref = value.get("ref")
    if not isinstance(ref, str) or not ref.strip():
        raise IdentityError(
            REASON_INVALID_ATTRIBUTE, "soul 指针缺少合法 ref（非空字符串）", ref=ref
        )
    version = value.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise IdentityError(
            REASON_INVALID_ATTRIBUTE,
            "soul 指针 version 必须为正整数：%r" % (version,),
            version=version,
        )
    return value


class WorkerIdentity:
    """一个 Worker 的持久身份档案。"""

    def __init__(
        self,
        worker_id,
        status,
        attributes,
        created_at,
        updated_at,
        transitions=None,
        attribute_changes=None,
        pending_operations=None,
        schema_version=SCHEMA_VERSION,
    ):
        self.schema_version = schema_version
        self.worker_id = worker_id
        self.status = status
        self.attributes = attributes
        self.created_at = created_at
        self.updated_at = updated_at
        self.transitions = list(transitions or [])
        self.attribute_changes = list(attribute_changes or [])
        self.pending_operations = list(pending_operations or [])

    # ---- 构造 ----

    @classmethod
    def create(cls, catalog, attributes=None, label=None, worker_id=None, actor="kernel"):
        """创建一份完整身份档案（状态 created），唯一标识在此生成。"""
        worker_id = _require_worker_id(worker_id or (WORKER_ID_PREFIX + uuid.uuid4().hex))

        provided = dict(attributes or {})
        unknown = sorted(
            name
            for name in provided
            if name != EXTENSION_ATTRIBUTE and catalog.get(name) is None
        )
        if unknown:
            raise IdentityError(
                REASON_INVALID_ATTRIBUTE,
                "属性未在属性目录声明：%s" % ",".join(unknown),
                attributes=unknown,
            )

        values = {spec.name: copy.deepcopy(spec.default) for spec in catalog.attributes}
        for name, value in provided.items():
            if name == EXTENSION_ATTRIBUTE and catalog.get(name) is None:
                values[name] = _normalize_extension(value)
                continue
            catalog.validate(name, value)
            if name == "soul" and value is not None:
                validate_soul_pointer(value)
            values[name] = copy.deepcopy(value)

        values["identity"] = cls._build_identity_attribute(
            values.get("identity"), worker_id, label
        )

        missing = [
            spec.name for spec in catalog.attributes
            if spec.required and values.get(spec.name) is None
        ]
        if missing:
            raise IdentityError(
                REASON_INCOMPLETE_PROFILE,
                "创建身份缺少必填属性：%s" % ",".join(missing),
                missing=missing,
            )

        now = utc_now()
        return cls(
            worker_id=worker_id,
            status=STATUS_CREATED,
            attributes=values,
            created_at=now,
            updated_at=now,
            transitions=[
                {"from": None, "to": STATUS_CREATED, "at": now, "actor": actor, "reason": "created"}
            ],
        )

    @staticmethod
    def _build_identity_attribute(value, worker_id, label):
        """identity 属性与顶层唯一标识绑定，防止档案被错误挂载。"""
        if value is None:
            return {"worker_id": worker_id, "label": label or worker_id}
        if not isinstance(value, dict):
            raise IdentityError(
                REASON_INVALID_ATTRIBUTE, "identity 属性必须为对象", identity=value
            )
        bound = value.get("worker_id")
        if bound and bound != worker_id:
            raise IdentityError(
                REASON_INVALID_ATTRIBUTE,
                "identity 属性的 worker_id 与顶层唯一标识不一致",
                identity=bound,
                worker_id=worker_id,
            )
        built = copy.deepcopy(value)
        built["worker_id"] = worker_id
        built.setdefault("label", label or worker_id)
        return built

    @classmethod
    def from_dict(cls, data, catalog):
        """从存储结构还原档案。

        容错旧 schema 遗留档案：缺失属性不在此拒绝（由状态机守卫按需判定），
        但唯一标识、状态与 identity 绑定必须自洽。
        """
        if not isinstance(data, dict):
            raise IdentityError(REASON_INVALID_ATTRIBUTE, "档案结构非法（非对象）")
        worker_id = _require_worker_id(data.get("worker_id"))

        status = data.get("status")
        if status not in STATUSES:
            raise IdentityError(
                REASON_INVALID_ATTRIBUTE, "档案状态非法：%r" % (status,), status=status
            )

        attributes = data.get("attributes")
        if not isinstance(attributes, dict):
            raise IdentityError(REASON_INVALID_ATTRIBUTE, "档案缺少 attributes 对象")

        identity = attributes.get("identity")
        if identity is not None:
            if not isinstance(identity, dict):
                raise IdentityError(
                    REASON_INVALID_ATTRIBUTE,
                    "identity 属性必须为对象（读回路径同样校验，防止绕过身份绑定）",
                    identity=identity,
                )
            bound = identity.get("worker_id")
            if bound and bound != worker_id:
                raise IdentityError(
                    REASON_INVALID_ATTRIBUTE,
                    "identity 属性与顶层唯一标识不一致（档案被错误挂载）",
                    identity=bound,
                    worker_id=worker_id,
                )

        experience = attributes.get("experience")
        if isinstance(experience, dict) and "task_index" in experience:
            index = experience["task_index"]
            if not isinstance(index, list) or not all(
                isinstance(entry, dict) for entry in index
            ):
                raise IdentityError(
                    REASON_INVALID_ATTRIBUTE,
                    "experience.task_index 必须为对象列表",
                )

        extension = attributes.get(EXTENSION_ATTRIBUTE)
        if extension is not None and not isinstance(extension, dict):
            raise IdentityError(
                REASON_INVALID_ATTRIBUTE,
                "extension 属性必须为对象（扩展承载体）",
            )

        soul_pointer = attributes.get("soul")
        if soul_pointer is not None:
            # 读回路径同样校验，防止绕过挂接校验的坏指针静默落盘后继续流转
            validate_soul_pointer(soul_pointer)

        pending_operations = data.get("pending_operations") or []
        if not isinstance(pending_operations, list) or not all(
            isinstance(op, str) and op for op in pending_operations
        ):
            raise IdentityError(
                REASON_INVALID_ATTRIBUTE,
                "pending_operations 必须为字符串列表",
            )

        return cls(
            worker_id=worker_id,
            status=status,
            attributes=cls._with_catalog_defaults(attributes, catalog),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
            transitions=data.get("transitions") or [],
            attribute_changes=data.get("attribute_changes") or [],
            pending_operations=pending_operations,
            schema_version=data.get("schema_version", SCHEMA_VERSION),
        )

    @staticmethod
    def _with_catalog_defaults(attributes, catalog):
        """FR-2.2：配置追加非必填属性后，既有档案仍可读——缺失项取目录默认值。

        只补齐**非必填**属性：必填属性缺失必须留给守卫拒绝（`incomplete_profile`），
        静默补默认值会让旧档案带着空值通过启动守卫，等于放行残缺身份。
        补齐结果随下一次落盘固化，读回稳定。
        """
        filled = dict(attributes)
        for spec in catalog.attributes:
            if spec.name not in filled and not spec.required:
                filled[spec.name] = copy.deepcopy(spec.default)
        return filled

    def to_dict(self):
        return {
            "schema_version": self.schema_version,
            "worker_id": self.worker_id,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "attributes": copy.deepcopy(self.attributes),
            "transitions": copy.deepcopy(self.transitions),
            "attribute_changes": copy.deepcopy(self.attribute_changes),
            "pending_operations": copy.deepcopy(self.pending_operations),
        }

    # ---- 属性读取 ----

    def get_attribute(self, name):
        return self.attributes.get(name)

    def missing_required(self, catalog):
        """返回缺失或类型不符的必填属性名（供启动/恢复守卫使用）。

        只判断「是否存在」不够：类型不符的值同样不算齐备，否则非法默认值或
        手工编辑的档案会带着错型属性通过启动守卫。
        """
        problems = []
        for spec in catalog.attributes:
            if not spec.required:
                continue
            value = self.attributes.get(spec.name)
            if value is None:
                problems.append(spec.name)
                continue
            try:
                catalog.validate(spec.name, value)
            except IdentityError:
                problems.append(spec.name)
        return problems

    # ---- 属性修改 ----

    def apply_attribute_changes(self, mapping, catalog, actor="kernel", reason=""):
        """修改属性并追加审计；返回 before/after/changes 三段的变更结果。"""
        if not isinstance(mapping, dict) or not mapping:
            raise IdentityError(REASON_INVALID_ATTRIBUTE, "属性修改请求必须为非空对象")

        changes = []
        for name, value in mapping.items():
            spec = catalog.get(name)
            if spec is None and name == EXTENSION_ATTRIBUTE:
                value = _normalize_extension(value)
            elif spec is None:
                raise IdentityError(
                    REASON_INVALID_ATTRIBUTE,
                    "属性未在属性目录声明：%r" % (name,),
                    attribute=name,
                )
            elif not spec.mutable:
                raise IdentityError(
                    REASON_IMMUTABLE_ATTRIBUTE,
                    "属性 %s 不可变更" % name,
                    attribute=name,
                )
            else:
                catalog.validate(name, value)
                if name == "soul" and value is not None:
                    validate_soul_pointer(value)
            changes.append(
                {
                    "attribute": name,
                    "before": copy.deepcopy(self.attributes.get(name)),
                    "after": copy.deepcopy(value),
                }
            )

        now = utc_now()
        for change in changes:
            self.attributes[change["attribute"]] = change["after"]
        self.updated_at = now
        self.attribute_changes.append(
            {
                "at": now,
                "actor": actor,
                "reason": reason,
                "changes": copy.deepcopy(changes),
            }
        )

        return {
            "before": {c["attribute"]: c["before"] for c in changes},
            "after": {c["attribute"]: c["after"] for c in changes},
            "changes": changes,
        }

    # ---- Experience 任务索引 ----

    @property
    def task_index(self):
        """Experience 任务索引（只返回结构化条目，坏数据不参与守卫判定）。"""
        experience = self.attributes.get("experience")
        if not isinstance(experience, dict):
            return []
        index = experience.get("task_index")
        if not isinstance(index, list):
            return []
        return [entry for entry in index if isinstance(entry, dict)]

    def append_task(self, task_id, status, artifact_refs=None):
        if not isinstance(task_id, str) or not task_id.strip():
            raise IdentityError(REASON_INVALID_ATTRIBUTE, "任务索引条目缺少合法 task_id")
        if status not in TASK_STATUSES:
            raise IdentityError(
                REASON_INVALID_ATTRIBUTE,
                "任务状态非法：%r（支持 %s）" % (status, "/".join(TASK_STATUSES)),
                status=status,
            )
        experience = self.attributes.get("experience")
        if not isinstance(experience, dict):
            raise IdentityError(
                REASON_INVALID_ATTRIBUTE, "experience 属性结构非法（应为对象）"
            )
        index = experience.setdefault("task_index", [])
        if not isinstance(index, list):
            raise IdentityError(
                REASON_INVALID_ATTRIBUTE, "experience.task_index 结构非法（应为列表）"
            )
        if any(entry.get("task_id") == task_id for entry in index):
            raise IdentityError(
                REASON_INVALID_ATTRIBUTE, "任务索引条目已存在：%s" % task_id, task_id=task_id
            )

        entry = {
            "task_id": task_id,
            "status": status,
            "bound_at": utc_now(),
            "artifact_refs": self._normalize_artifact_refs(artifact_refs),
        }
        index.append(entry)
        self.updated_at = entry["bound_at"]
        return entry

    def set_task_status(self, task_id, status):
        if status not in TASK_STATUSES:
            raise IdentityError(
                REASON_INVALID_ATTRIBUTE,
                "任务状态非法：%r（支持 %s）" % (status, "/".join(TASK_STATUSES)),
                status=status,
            )
        for entry in self.task_index:
            if entry.get("task_id") == task_id:
                entry["status"] = status
                self.updated_at = utc_now()
                return entry
        raise IdentityError(
            REASON_INVALID_ATTRIBUTE, "任务索引条目不存在：%s" % task_id, task_id=task_id
        )

    @staticmethod
    def _normalize_artifact_refs(artifact_refs):
        """产物绑定（NFR-006）：每条引用须含 git sha 与文档版本。"""
        if artifact_refs is None:
            return []
        if not isinstance(artifact_refs, list):
            raise IdentityError(REASON_INVALID_ATTRIBUTE, "artifact_refs 必须为列表")
        normalized = []
        for ref in artifact_refs:
            if not isinstance(ref, dict):
                raise IdentityError(REASON_INVALID_ATTRIBUTE, "artifact_refs 条目必须为对象")
            git_sha = ref.get("git_sha")
            doc_version = ref.get("doc_version")
            if not isinstance(git_sha, str) or not git_sha.strip():
                raise IdentityError(REASON_INVALID_ATTRIBUTE, "artifact_refs 缺少 git_sha")
            if not isinstance(doc_version, str) or not doc_version.strip():
                raise IdentityError(REASON_INVALID_ATTRIBUTE, "artifact_refs 缺少 doc_version")
            normalized.append({"git_sha": git_sha.strip(), "doc_version": doc_version.strip()})
        return normalized

    # ---- 外部操作挂起（暂停守卫数据源） ----

    def begin_operation(self, operation_id):
        if not isinstance(operation_id, str) or not operation_id.strip():
            raise IdentityError(REASON_INVALID_ATTRIBUTE, "外部操作标识不能为空")
        if operation_id not in self.pending_operations:
            self.pending_operations.append(operation_id)
            self.updated_at = utc_now()
        return self.pending_operations

    def finish_operation(self, operation_id):
        if operation_id in self.pending_operations:
            self.pending_operations.remove(operation_id)
            self.updated_at = utc_now()
        return self.pending_operations

    def __repr__(self):
        return "WorkerIdentity(%r, status=%r)" % (self.worker_id, self.status)