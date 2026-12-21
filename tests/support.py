"""测试共享工具：临时存储目录、注册表构造、属性目录写入。

所有测试统一在 `IdentityRegistry` 公开 seam 上断言，不触碰私有实现细节。
"""

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

CONFIG_PATH = os.path.join(ROOT, "config", "identity-attributes.json")
SOUL_FIELDS_CONFIG_PATH = os.path.join(ROOT, "config", "soul-fields.json")
MODEL_CATALOG_PATH = os.path.join(ROOT, "config", "model-catalog.json")
SAMPLE_TASK_ID = "tsk_" + "0" * 32
DEFAULT_PERMISSIONS = [
    "model:invoke:primary-model",
    "project:proj-1",
    "task:" + SAMPLE_TASK_ID,
]


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_config(dirpath, data, name="identity-attributes.json"):
    path = os.path.join(dirpath, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    return path


def baseline_config():
    """十项基线属性的配置副本（深拷贝，供测试改造）。"""
    return json.loads(json.dumps(load_json(CONFIG_PATH)))


def make_temp_dir(testcase):
    path = tempfile.mkdtemp(prefix="evilswe-identity-test-")
    testcase.addCleanup(shutil.rmtree, path, True)
    return path


def sample_attributes(**overrides):
    """一份属性齐备的档案属性（不含 identity，由 create 绑定唯一标识）。"""
    attrs = {
        "soul": {"ref": "soul://default/engineer", "version": 1},
        "department": "software",
        "role": "engineer",
        "level": "P5",
        "capability": ["python", "code-review"],
        "memory": {"namespace": "worker/test"},
        "permission": ["repo:read", "repo:write"],
        "model": ["primary-model"],
    }
    attrs.update(overrides)
    return attrs


def make_registry(testcase, config_path=None, base_dir=None):
    """构造一个注册表；base_dir 独立时等价于一个独立内核实例。"""
    from evilswe.identity.catalog import AttributeCatalog
    from evilswe.identity.registry import IdentityRegistry
    from evilswe.identity.store import JsonFileStore

    config_path = config_path or CONFIG_PATH
    base_dir = base_dir or make_temp_dir(testcase)
    catalog = AttributeCatalog.load(config_path)
    return IdentityRegistry(store=JsonFileStore(base_dir), catalog=catalog)


def baseline_soul_fields_config():
    """八要素字段目录的配置副本（深拷贝，供测试改造）。"""
    return json.loads(json.dumps(load_json(SOUL_FIELDS_CONFIG_PATH)))


def sample_header(**overrides):
    """一份八要素齐备的 SOUL 头部样例（字段 key 与 config/soul-fields.json 一致）。"""
    header = {
        "who_am_i": "后端平台组的一名持久 Worker，专注身份与组织构件",
        "professional_capabilities": "Python 标准库、JSON 持久化、状态机设计",
        "job_responsibilities": "维护 SOUL 表达与版本演进构件，保障修订可追溯",
        "accountable_outcomes": "SOUL 构件交付：安装/加载/修订/热更新路径全绿",
        "work_standards": "所有变更经原子写落盘；修订必带原因与修订人",
        "completion_criteria": "四类单测全绿且演示脚本退出码 0",
        "help_channels": "架构设计部门（设计口径）、平台组负责人（实现阻塞）",
        "escalation_items": "字段目录基线变更、版本模型调整需所有者决策",
    }
    header.update(overrides)
    return header


def make_soul_registry(testcase, identity_registry, config_path=None, base_dir=None):
    """构造一个 SoulRegistry；identity_registry 为已装配的身份门面。"""
    from evilswe.soul.catalog import SoulFieldCatalog
    from evilswe.soul.registry import SoulRegistry
    from evilswe.soul.store import SoulFileStore

    config_path = config_path or SOUL_FIELDS_CONFIG_PATH
    base_dir = base_dir or make_temp_dir(testcase)
    catalog = SoulFieldCatalog.load(config_path)
    return SoulRegistry(
        store=SoulFileStore(base_dir), catalog=catalog, identity_registry=identity_registry
    )


# ---- 任务生命周期与调度构件（Issue #12） ----


def make_started_worker(identity_registry, label="任务演示 Worker", **attr_overrides):
    """创建一个已启动（started）的 Worker，返回 worker_id；供 claim/assign 校验。"""
    from evilswe.identity.constants import STATUS_STARTED

    profile = identity_registry.create(
        attributes=sample_attributes(**attr_overrides), label=label
    )
    identity_registry.transition(profile.worker_id, STATUS_STARTED)
    return profile.worker_id


def make_task_registry(testcase, identity_registry=None, base_dir=None):
    """构造 TaskRegistry（内存 store + 已装配 IdentityRegistry）。"""
    from evilswe.task.registry import TaskRegistry
    from evilswe.task.store import InMemoryTaskStore

    identity_registry = identity_registry or make_registry(testcase, base_dir=base_dir)
    return TaskRegistry(store=InMemoryTaskStore(), identity_registry=identity_registry)


def make_published_task(
    registry,
    project="proj-1",
    title="示例任务",
    initiator="initiator-1",
    dependencies=None,
    priority=0,
    **kwargs
):
    """创建并发布一个待认领任务，返回 Task。"""
    task = registry.create(
        title=title,
        project=project,
        initiator=initiator,
        dependencies=dependencies,
        priority=priority,
        **kwargs
    )
    return registry.publish(task.task_id)


# ---- 模型调用与权限核验构件（Issue #14） ----


def make_model_registry(
    testcase,
    identity_registry=None,
    config_path=None,
    providers=None,
    credential_provider=None,
    now_fn=None,
    base_dir=None,
):
    """构造 ModelRegistry（模型目录 + provider/凭据 seam + 内存账本）。"""
    from evilswe.model.registry import ModelRegistry

    identity_registry = identity_registry or make_registry(testcase, base_dir=base_dir)
    return ModelRegistry.bootstrap(
        identity_registry=identity_registry,
        config_path=config_path or MODEL_CATALOG_PATH,
        providers=providers,
        credential_provider=credential_provider,
        now_fn=now_fn,
    )


def make_model_worker(
    identity_registry,
    model=None,
    permission=None,
    label="模型演示 Worker",
    **attr_overrides
):
    """创建一个带模型与权限属性的 Worker，返回 worker_id。"""
    attrs = sample_attributes(
        model=list(model) if model is not None else ["primary-model"],
        permission=list(permission) if permission is not None else list(DEFAULT_PERMISSIONS),
    )
    attrs.update(attr_overrides)
    profile = identity_registry.create(attributes=attrs, label=label)
    return profile.worker_id

# ---- 任务级中断恢复构件（Issue #18） ----

IDENTITY_STORE_DIRNAME = "identity"


def make_identity_at(base_dir):
    """在指定目录装配一个独立的身份注册表（跨实例重启用同一目录读回）。"""
    from evilswe.identity.catalog import AttributeCatalog
    from evilswe.identity.registry import IdentityRegistry
    from evilswe.identity.store import JsonFileStore

    store_dir = os.path.join(base_dir, IDENTITY_STORE_DIRNAME)
    return IdentityRegistry(
        store=JsonFileStore(store_dir), catalog=AttributeCatalog.load(CONFIG_PATH)
    )


def make_persistent_task_registry(manager, identity_registry, **overrides):
    """装配落盘任务注册表（持久化钩子 + 完成态门禁），支持容量上限覆写。"""
    from evilswe.task.registry import TaskRegistry

    kwargs = dict(
        root=manager.root,
        store=manager.task_store(),
        identity_registry=identity_registry,
        event_hook=manager.on_task_event,
        completion_validator=manager.validate_completion,
    )
    kwargs.update(overrides)
    return TaskRegistry(**kwargs)


def make_running_persistent_task(registry, worker_id, title="恢复任务", project="proj-1"):
    """创建→发布→认领一个 running 任务（落盘）。"""
    task = registry.create(
        title=title, project=project, initiator="pm-1", priority=0
    )
    registry.publish(task.task_id)
    return registry.claim(task.task_id, worker_id)

# ---- 组织配置构件（Issue #20） ----

ORGANIZATION_CONFIG_PATH = os.path.join(ROOT, "config", "organization-model.json")


def make_organization_manager(
    testcase,
    identity_registry=None,
    base_dir=None,
    config_path=None,
    clock=None,
    git_sha=None,
    actor="kernel",
    conflict_policy="overwrite",
):
    """构造组织构件门面；base_dir 独立时等价于一份独立组织存储空间。"""
    from evilswe.organization.catalog import OrganizationCatalog
    from evilswe.organization.manager import OrganizationManager
    from evilswe.organization.store import OrganizationStore

    base_dir = base_dir or make_temp_dir(testcase)
    catalog = OrganizationCatalog.load(config_path or ORGANIZATION_CONFIG_PATH)
    return OrganizationManager(
        store=OrganizationStore(base_dir),
        catalog=catalog,
        identity_registry=identity_registry,
        clock=clock,
        git_sha=git_sha or (lambda: "test-sha"),
        actor=actor,
        conflict_policy=conflict_policy,
    )


def make_organization_workers(identity_registry, count, label="组织演示 Worker"):
    """批量创建 Worker，返回 worker_id 列表。"""
    return [
        identity_registry.create(
            attributes=sample_attributes(), label="%s %d" % (label, index)
        ).worker_id
        for index in range(count)
    ]


# ---- 黑板协作构件（Issue #22） ----

BLACKBOARD_CONFIG_PATH = os.path.join(ROOT, "config", "blackboard-model.json")


# ---- 五层持久化记忆构件（Issue #24） ----

MEMORY_CONFIG_PATH = os.path.join(ROOT, "config", "memory-model.json")
MEMORY_GIT_SHA = "0" * 40
MEMORY_CLOCK = "2026-12-19T10:00:00+00:00"

LAYER_SCOPE_KINDS = {
    "personal": "worker",
    "group": "group",
    "department": "department",
    "project": "project",
    "organization": "organization",
}

DEFAULT_SCOPE_IDS = {
    "personal": "wkr_" + "a" * 32,
    "group": "grp_platform",
    "department": "dept_software",
    "project": "proj-1",
    "organization": "org",
}


MEMORY_GIT_SHA = "0" * 40
MEMORY_CLOCK = "2026-12-19T10:00:00+00:00"

LAYER_SCOPE_KINDS = {
    "personal": "worker",
    "group": "group",
    "department": "department",
    "project": "project",
    "organization": "organization",
}

DEFAULT_SCOPE_IDS = {
    "personal": "wkr_" + "a" * 32,
    "group": "grp_platform",
    "department": "dept_software",
    "project": "proj-1",
    "organization": "org",
}


def make_memory_manager(
    testcase,
    base_dir=None,
    config_path=None,
    now_fn=None,
    git_sha=None,
    default_doc_version="v1.0",
):
    """构造记忆构件门面；base_dir 独立时等价于一份独立记忆库。"""
    from evilswe.memory import MemoryCatalog, MemoryManager, MemoryStore

    base_dir = base_dir or make_temp_dir(testcase)
    catalog = MemoryCatalog.load(config_path or MEMORY_CONFIG_PATH)
    return MemoryManager(
        store=MemoryStore(base_dir, catalog=catalog),
        catalog=catalog,
        now_fn=now_fn or (lambda: MEMORY_CLOCK),
        git_sha=git_sha or (lambda: MEMORY_GIT_SHA),
        default_doc_version=default_doc_version,
    )


def sample_memory_entry(layer="personal", content=None, **overrides):
    """一层一条的合法记忆条目样例（source/scope/status 三字段齐备）。"""
    scope_kind = LAYER_SCOPE_KINDS.get(layer, "worker")
    payload = {
        "layer": layer,
        "content": content or "%s 层经验：原子写与召回口径" % layer,
        "topics": ["持久化"],
        "source": {"kind": "work_record", "ref": "wr_%s" % layer},
        "scope": {"kind": scope_kind, "id": DEFAULT_SCOPE_IDS.get(layer, "unknown_scope")},
        "status": "valid",
        "binding": {"git_sha": MEMORY_GIT_SHA, "doc_version": "v1.0"},
        "created_at": MEMORY_CLOCK,
        "updated_at": MEMORY_CLOCK,
    }
    payload.update(overrides)
    return payload


def memory_context(**overrides):
    """一份覆盖五层的召回上下文（个人/小组/部门/项目）。"""
    context = {
        "worker_id": DEFAULT_SCOPE_IDS["personal"],
        "groups": [DEFAULT_SCOPE_IDS["group"]],
        "department": DEFAULT_SCOPE_IDS["department"],
        "project": DEFAULT_SCOPE_IDS["project"],
    }
    context.update(overrides)
    return context


# ---- 面向任务的上下文管理构件（Issue #26） ----

CONTEXT_CONFIG_PATH = os.path.join(ROOT, "config", "context-model.json")
CONTEXT_GIT_SHA = "c" * 40
CONTEXT_DOC_VERSION = "v1.3"
CONTEXT_CLOCK = "2026-12-19T12:00:00+00:00"
CONTEXT_TASK_ID = "tsk_" + "c" * 32
CONTEXT_PROJECT = "proj-1"


def make_context_manager(
    testcase,
    base_dir=None,
    project=CONTEXT_PROJECT,
    config_path=None,
    now_fn=None,
    git_sha=None,
    default_doc_version=CONTEXT_DOC_VERSION,
):
    """构造上下文构件门面；base_dir 共享时等价于同一份持久化库与黑板。"""
    from evilswe.blackboard import BlackboardCatalog, BlackboardManager, BlackboardStore
    from evilswe.context import ContextCatalog, ContextManager, ContextSnapshotStore
    from evilswe.memory import MemoryCatalog, MemoryManager, MemoryStore
    from evilswe.persistence import (
        ArtifactCatalog,
        JsonPersistenceStore,
        PersistentTaskStore,
    )
    from evilswe.task import TaskRegistry

    base_dir = base_dir or make_temp_dir(testcase)
    clock = now_fn or (lambda: CONTEXT_CLOCK)
    sha = git_sha or (lambda: CONTEXT_GIT_SHA)
    catalog = ContextCatalog.load(config_path)
    persistence = JsonPersistenceStore(base_dir)
    memory = MemoryManager(
        store=MemoryStore(base_dir, catalog=MemoryCatalog.load(MEMORY_CONFIG_PATH)),
        catalog=MemoryCatalog.load(MEMORY_CONFIG_PATH),
        now_fn=clock,
        git_sha=sha,
        default_doc_version=default_doc_version,
    )
    blackboard = BlackboardManager(
        BlackboardStore(os.path.join(base_dir, "blackboard")),
        BlackboardCatalog.load(BLACKBOARD_CONFIG_PATH),
        clock=clock,
    )
    task_registry = TaskRegistry(store=PersistentTaskStore(persistence))
    return ContextManager(
        memory=memory,
        blackboard=blackboard,
        artifacts=ArtifactCatalog(persistence, now_fn=clock),
        store=ContextSnapshotStore(base_dir),
        catalog=catalog,
        project=project,
        now_fn=clock,
        git_sha=sha,
        default_doc_version=default_doc_version,
        task_registry=task_registry,
    )


def seed_context_fixture(manager, task_id=CONTEXT_TASK_ID, version=CONTEXT_DOC_VERSION):
    """一套任务上下文种子：黑板事件/决策、任务文档产物、五层记忆。"""
    from evilswe.blackboard import (
        KIND_DECISION_RECORD,
        KIND_DISCUSSION,
        KIND_PROGRESS_REPORT,
        KIND_TASK_PUBLISHED,
        KIND_USER_PARTICIPATION,
    )
    from evilswe.blackboard.constants import ROLE_DECISION_REQUEST, USER_ACTOR_PREFIX
    from evilswe.memory.constants import STATUS_EXPIRED

    if not manager.task_registry.store.exists(task_id):
        manager.task_registry.create(
            title="上下文管理构件演示任务",
            project=CONTEXT_PROJECT,
            initiator="pm-1",
            task_id=task_id,
        )
    worker = DEFAULT_SCOPE_IDS["personal"]
    space_id = "space_dept_software"
    if not manager.blackboard.store.exists(space_id):
        manager.blackboard.create_department_space(
            "dept_software", "软件开发部门", members=[worker, "user:alice"]
        )
    manager.blackboard.publish(
        space_id,
        KIND_TASK_PUBLISHED,
        actor=worker,
        payload={"task_id": task_id, "title": "上下文管理构件演示任务"},
    )
    manager.blackboard.post_discussion(
        space_id, worker, "上下文组织", "按任务切片重放组装，快照服务跨会话续作"
    )
    manager.blackboard.publish(
        space_id,
        KIND_DECISION_RECORD,
        actor=worker,
        payload={"decision": "上下文组织采用组装快照（ADR-0005 方案 A 投影）"},
        refs={
            "doc_version": version,
            "git_sha": CONTEXT_GIT_SHA,
            "at": CONTEXT_CLOCK,
            "task_id": task_id,
        },
    )
    manager.blackboard.report_progress(space_id, worker, task_id, 60, note="四区块组装完成")
    manager.blackboard.publish(
        space_id,
        KIND_USER_PARTICIPATION,
        actor=USER_ACTOR_PREFIX + "alice",
        payload={
            "user": "alice",
            "role": ROLE_DECISION_REQUEST,
            "body": "窗口配比待确认",
            "blocked_reason": "配比未确认",
            "waiting_on": "架构组",
            "attempted_paths": ["按 ADR-0005 默认配比"],
            "task_id": task_id,
        },
    )
    manager.artifacts.record(
        task_id,
        "docs/issue-26/spec.md",
        "spec",
        git_sha=CONTEXT_GIT_SHA,
        doc_version=version,
    )
    manager.artifacts.record(
        task_id,
        "docs/issue-26/plan.md",
        "plan",
        git_sha=CONTEXT_GIT_SHA,
        doc_version=version,
    )
    manager.artifacts.record(
        task_id,
        "src/evilswe/context/manager.py",
        "code",
        git_sha=CONTEXT_GIT_SHA,
        doc_version=version,
    )
    entries = [
        manager.memory.add_entry(
            sample_memory_entry(
                layer=layer,
                content="%s 层经验：上下文组装取数口径" % layer,
                topics=["上下文"],
                created_at="2026-12-19T11:0%d:00+00:00" % index,
            )
        )
        for index, layer in enumerate(("personal", "group", "department", "project"))
    ]
    invalid = manager.memory.add_entry(
        sample_memory_entry(
            layer="department",
            content="过期经验：上下文只重放事件不快照",
            status=STATUS_EXPIRED,
            created_at="2026-12-19T11:08:00+00:00",
        )
    )
    return {"space_id": space_id, "entries": entries, "invalid": invalid}


def create_context_checkpoint(manager, task_id=CONTEXT_TASK_ID):
    """经任务 05 检查点通道写入一枚检查点（快照引用的真实载体）。"""
    from evilswe.persistence import CheckpointManager, JsonPersistenceStore

    task = manager.task_registry.get(task_id)
    task_dict = task.to_dict() if hasattr(task, "to_dict") else task
    checkpoint_manager = CheckpointManager(
        JsonPersistenceStore(manager.store.base_dir),
        now_fn=lambda: 1766131200.0,
    )
    return checkpoint_manager.write_checkpoint(task_dict)


# ---- 成员交接构件（Issue #30） ----

HANDOVER_CONFIG_PATH = os.path.join(ROOT, "config", "handover-model.json")
HANDOVER_GIT_SHA = "b" * 40
HANDOVER_DOC_VERSION = "v1.0"
HANDOVER_CLOCK_BASE = 1766131200  # 2025-12-19T08:00:00Z
HANDOVER_PROJECT = "proj-1"
HANDOVER_TASK_ID = "tsk_" + "b" * 32


class HandoverClock:
    """可推进的注入时钟（ISO-8601 UTC；计时用例不依赖真实等待）。"""

    def __init__(self, seconds=0):
        self.offset = seconds

    def __call__(self):
        import time

        return time.strftime(
            "%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(HANDOVER_CLOCK_BASE + self.offset)
        )

    def advance(self, seconds):
        self.offset += seconds


def make_handover_env(testcase, project=HANDOVER_PROJECT, clock=None, base_dir=None):
    """装配一套完整交接环境：身份/任务/检查点/记忆/上下文/黑板/组织/产物/交接。"""
    from evilswe.blackboard import BlackboardCatalog, BlackboardManager, BlackboardStore
    from evilswe.context import ContextCatalog, ContextManager, ContextSnapshotStore
    from evilswe.handover import HandoverCatalog, HandoverManager, HandoverStore
    from evilswe.identity.catalog import AttributeCatalog
    from evilswe.identity.registry import IdentityRegistry
    from evilswe.identity.store import JsonFileStore
    from evilswe.memory import MemoryCatalog, MemoryManager, MemoryStore
    from evilswe.organization.catalog import OrganizationCatalog
    from evilswe.organization.manager import OrganizationManager
    from evilswe.organization.store import OrganizationStore
    from evilswe.persistence import (
        ArtifactCatalog,
        CheckpointManager,
        JsonPersistenceStore,
        PersistentTaskStore,
    )
    from evilswe.task import TaskRegistry

    base_dir = base_dir or make_temp_dir(testcase)
    clock = clock or HandoverClock()
    persistence = JsonPersistenceStore(base_dir)
    identity = IdentityRegistry(
        store=JsonFileStore(os.path.join(base_dir, "identity")),
        catalog=AttributeCatalog.load(CONFIG_PATH),
    )
    task_registry = TaskRegistry(
        store=PersistentTaskStore(persistence), identity_registry=identity
    )
    memory = MemoryManager(
        store=MemoryStore(base_dir, catalog=MemoryCatalog.load(MEMORY_CONFIG_PATH)),
        catalog=MemoryCatalog.load(MEMORY_CONFIG_PATH),
        now_fn=clock,
        git_sha=lambda: HANDOVER_GIT_SHA,
        default_doc_version=HANDOVER_DOC_VERSION,
    )
    blackboard = BlackboardManager(
        BlackboardStore(os.path.join(base_dir, "blackboard")),
        BlackboardCatalog.load(BLACKBOARD_CONFIG_PATH),
        clock=clock,
    )
    artifacts = ArtifactCatalog(persistence, now_fn=clock)
    organization = OrganizationManager(
        store=OrganizationStore(os.path.join(base_dir, "organization")),
        catalog=OrganizationCatalog.load(ORGANIZATION_CONFIG_PATH),
        identity_registry=identity,
        clock=clock,
        git_sha=lambda: HANDOVER_GIT_SHA,
    )
    checkpoint = CheckpointManager(
        persistence, now_fn=lambda: HANDOVER_CLOCK_BASE + clock.offset
    )
    context = ContextManager(
        memory=memory,
        blackboard=blackboard,
        artifacts=artifacts,
        store=ContextSnapshotStore(base_dir),
        catalog=ContextCatalog.load(CONTEXT_CONFIG_PATH),
        project=project,
        now_fn=clock,
        git_sha=lambda: HANDOVER_GIT_SHA,
        default_doc_version=HANDOVER_DOC_VERSION,
        task_registry=task_registry,
    )
    handover = HandoverManager(
        store=HandoverStore(os.path.join(base_dir, "handover")),
        catalog=HandoverCatalog.load(HANDOVER_CONFIG_PATH),
        identity_registry=identity,
        task_registry=task_registry,
        checkpoint_manager=checkpoint,
        memory_manager=memory,
        context_manager=context,
        blackboard=blackboard,
        organization_manager=organization,
        artifacts=artifacts,
        project=project,
        now_fn=clock,
        git_sha=lambda: HANDOVER_GIT_SHA,
        default_doc_version=HANDOVER_DOC_VERSION,
    )
    return {
        "base_dir": base_dir,
        "clock": clock,
        "persistence": persistence,
        "identity": identity,
        "task_registry": task_registry,
        "memory": memory,
        "blackboard": blackboard,
        "artifacts": artifacts,
        "organization": organization,
        "checkpoint": checkpoint,
        "context": context,
        "handover": handover,
    }


def seed_handover_env(env, project=HANDOVER_PROJECT, task_id=HANDOVER_TASK_ID):
    """两个 Worker + 部门负责人 + 进行中任务 + 决策/用户反馈/契约/记忆/检查点。"""
    from evilswe.identity.constants import STATUS_STARTED
    from evilswe.memory.constants import LAYER_ORGANIZATION, LAYER_PERSONAL

    identity = env["identity"]
    old_worker = identity.create(
        attributes=sample_attributes(
            permission=["repo:read", "repo:write", "task:" + task_id]
        ),
        label="离岗成员",
    ).worker_id
    new_worker = identity.create(
        attributes=sample_attributes(permission=[]), label="接手成员"
    ).worker_id
    for worker_id in (old_worker, new_worker):
        identity.transition(worker_id, STATUS_STARTED)

    department = env["organization"].create_department(
        "软件开发部门",
        ["构件实现与维护"],
        object_id="dept_software",
        members=[old_worker],
        lead_worker_id=old_worker,
    )

    registry = env["task_registry"]
    task = registry.create(
        title="成员交接构件任务",
        project=project,
        initiator="pm-1",
        task_id=task_id,
    )
    registry.publish(task.task_id)
    task = registry.claim(task.task_id, old_worker)

    env["checkpoint"].mark_step(task_id, "step-1")
    env["checkpoint"].write_checkpoint(task.to_dict())

    artifacts = env["artifacts"]
    artifacts.record(
        task_id,
        "docs/interface-contract.md",
        "contract",
        git_sha=HANDOVER_GIT_SHA,
        doc_version=HANDOVER_DOC_VERSION,
        path="docs/interface-contract.md",
    )

    blackboard = env["blackboard"]
    space = "space_dept_software"
    blackboard.create_department_space(
        "dept_software", "软件开发部门", members=[old_worker, "user:alice"]
    )
    blackboard.post_discussion(
        space, old_worker, "交接方案", "交接包以决策+依据+版本绑定为核心"
    )
    blackboard.record_decision(
        space,
        old_worker,
        "交接包采用七类内容项并绑定 git_sha/doc_version",
        doc_version=HANDOVER_DOC_VERSION,
        git_sha=HANDOVER_GIT_SHA,
        task_id=task_id,
    )
    blackboard.add_user_discussion(space, "alice", "希望交接后能直接继续评审")
    blackboard.request_user_decision(
        space,
        "alice",
        "接手人选待确认",
        blocked_reason="人员未定",
        waiting_on="人力资源部门",
        attempted_paths=["按轮岗计划推荐"],
    )

    memory = env["memory"]
    personal = memory.add_entry(
        {
            "layer": LAYER_PERSONAL,
            "content": "个人经验：交接前先固化检查点",
            "topics": ["交接"],
            "source": {"kind": "work_record", "ref": "wr_handover"},
            "scope": {"kind": "worker", "id": old_worker},
            "binding": {
                "git_sha": HANDOVER_GIT_SHA,
                "doc_version": HANDOVER_DOC_VERSION,
            },
            "created_at": env["clock"](),
            "updated_at": env["clock"](),
        }
    )
    organization_entry = memory.add_entry(
        {
            "layer": LAYER_ORGANIZATION,
            "content": "组织经验：交接包缺失项必须告警",
            "topics": ["交接"],
            "source": {"kind": "organization_registration", "ref": "org_handover"},
            "scope": {"kind": "organization", "id": "org"},
            "verified": True,
            "shareable": True,
            "binding": {
                "git_sha": HANDOVER_GIT_SHA,
                "doc_version": HANDOVER_DOC_VERSION,
            },
            "created_at": env["clock"](),
            "updated_at": env["clock"](),
        }
    )
    return {
        "old_worker": old_worker,
        "new_worker": new_worker,
        "department": department,
        "task_id": task_id,
        "space_id": space,
        "personal_memory": personal,
        "organization_memory": organization_entry,
    }


# ---- GitHub 只读网关（Issue #32 / 任务 12） ----

GITHUB_CONFIG_PATH = os.path.join(ROOT, "config", "github-gateway.json")
GITHUB_PROJECT = "proj-1"
GITHUB_TOKEN = "ghp_token_abcdefgh"
GITHUB_SHA_V1 = "a" * 40
GITHUB_SHA_V2 = "b" * 40
GITHUB_REPO = "octo/demo"
GITHUB_CLOCK_BASE = 1766131200  # 2025-12-19T08:00:00Z


class GithubClock:
    """可推进的注入时钟（ISO-8601 UTC；凭据窗口/过期用例不依赖真实等待）。"""

    def __init__(self, seconds=0):
        self.offset = seconds

    def __call__(self):
        import time

        return time.strftime(
            "%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(GITHUB_CLOCK_BASE + self.offset)
        )

    def advance(self, seconds):
        self.offset += seconds


def github_snapshot(files_v1=None, files_v2=None, extra_commits=None):
    """一个含两个 commit 的固定仓库快照（MockGithubClient 的入参口径）。"""
    v1 = dict(files_v1 or {"README.md": "demo v1\n", "src/app.py": "print(1)\n"})
    v2 = dict(
        files_v2
        or {
            "README.md": "demo v2\n",
            "src/app.py": "print(2)\n",
            "docs/guide.md": "guide\n",
        }
    )
    commits = {GITHUB_SHA_V1: {"files": v1}, GITHUB_SHA_V2: {"files": v2}}
    if extra_commits:
        commits.update(extra_commits)
    return {
        GITHUB_REPO: {
            "default_branch": "main",
            "branches": {"main": GITHUB_SHA_V2, "v1": GITHUB_SHA_V1},
            "commits": commits,
        }
    }


def make_github_env(
    testcase,
    permissions=None,
    clock=None,
    base_dir=None,
    project=GITHUB_PROJECT,
    snapshot=None,
    memory=True,
    client=None,
):
    """装配 GitHub 网关环境：记忆通道 + 网关存储 + 可注入 client/权限。"""
    from evilswe.github import (
        GithubCatalog,
        GithubManager,
        GithubStore,
        MockGithubClient,
    )
    from evilswe.memory import MemoryCatalog, MemoryManager, MemoryStore

    base_dir = base_dir or make_temp_dir(testcase)
    clock = clock or GithubClock()
    memory_manager = None
    if memory:
        memory_manager = MemoryManager(
            store=MemoryStore(base_dir, catalog=MemoryCatalog.load(MEMORY_CONFIG_PATH)),
            catalog=MemoryCatalog.load(MEMORY_CONFIG_PATH),
            now_fn=clock,
            git_sha=lambda: GITHUB_SHA_V2,
        )
    permissions = permissions if permissions is not None else {
        "worker-1": ["repo:read"],
        "worker-2": [],
    }
    store = GithubStore(base_dir)
    client = client or MockGithubClient(
        snapshot if snapshot is not None else github_snapshot()
    )
    manager = GithubManager(
        store,
        catalog=GithubCatalog.load(GITHUB_CONFIG_PATH),
        client=client,
        memory=memory_manager,
        permission_lookup=lambda worker_id: list(permissions.get(worker_id, [])),
        now_fn=clock,
        project=project,
    )
    return {
        "base_dir": base_dir,
        "clock": clock,
        "store": store,
        "client": client,
        "memory": memory_manager,
        "manager": manager,
        "permissions": permissions,
        "project": project,
    }


def bind_github_repo(
    env, worker_id="worker-1", token=GITHUB_TOKEN, ttl_seconds=None, default_branch="main"
):
    """授权 + 绑定目标仓；返回 (绑定记录, 凭据记录)。"""
    grant = env["manager"].authorize(worker_id, token, ttl_seconds=ttl_seconds)
    binding = env["manager"].bind(
        grant["grant_id"], "octo", "demo", default_branch=default_branch
    )
    return binding, grant


# ---- 需求分析构件（Issue #34 / 任务 13 / RE-002~RE-008）----

REQUIREMENTS_CONFIG_PATH = os.path.join(ROOT, "config", "requirements-analysis.json")
REQUIREMENTS_SPACE_ID = "space_dept_requirements"
REQUIREMENTS_USER = "owner"
REQUIREMENTS_CLOCK = "2026-12-21T09:00:00+00:00"


def requirements_config():
    """规则目录配置副本（深拷贝，供测试改造后 fail-closed 用例使用）。"""
    return json.loads(json.dumps(load_json(REQUIREMENTS_CONFIG_PATH)))


def make_requirements_env(testcase, base_dir=None, dialogue=True):
    """装配需求分析环境：规则目录 + 自持存储 + 黑板对话通道（默认装配）。"""
    from evilswe.blackboard import (
        BlackboardCatalog,
        BlackboardManager,
        BlackboardStore,
    )
    from evilswe.requirements import RequirementsCatalog, RequirementsManager, RequirementsStore

    base_dir = base_dir or make_temp_dir(testcase)
    blackboard = BlackboardManager(
        BlackboardStore(os.path.join(base_dir, "blackboard")),
        BlackboardCatalog.load(),
        clock=lambda: REQUIREMENTS_CLOCK,
    )
    blackboard.create_space(
        space_id=REQUIREMENTS_SPACE_ID,
        space_kind="department",
        name="需求分析部门",
        members=["user:" + REQUIREMENTS_USER, "wrk_" + "a" * 32],
        decision_authority=["需求澄清确认"],
    )
    store = RequirementsStore(base_dir)
    manager = RequirementsManager(
        store,
        catalog=RequirementsCatalog.load(REQUIREMENTS_CONFIG_PATH),
        blackboard=blackboard if dialogue else None,
        space_id=REQUIREMENTS_SPACE_ID,
        user=REQUIREMENTS_USER,
        clock=lambda: REQUIREMENTS_CLOCK,
    )
    return {
        "base_dir": base_dir,
        "store": store,
        "blackboard": blackboard,
        "manager": manager,
        "space_id": REQUIREMENTS_SPACE_ID,
        "user": REQUIREMENTS_USER,
    }


# ---- 零改核（NFR-004）白名单判定共享实现（github / requirements 用例同源）----

# 早于白名单机制存在的微核模块：其目录名绝不能被当作「新构件」追加进 COMPONENT_DIRS，
# 否则改动这些微核源码会被 is_component_path 判成构件路径而绕过 NFR-004 门禁。
NON_COMPONENT_KERNEL_MODULES = (
    "identity",
    "soul",
    "task",
    "model",
    "persistence",
    "recovery",
)


def git_run(root, *args):
    """在 root 下执行 git（只读查询用；提交/推送仍走 grape git）。"""
    return subprocess.run(
        ["git"] + list(args),
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def parse_component_dirs(line):
    """解析 `COMPONENT_DIRS = (...)` 一行；非该赋值或非元组字面量返回 None。"""
    stripped = line.strip()
    if not stripped.startswith("COMPONENT_DIRS") or "=" not in stripped:
        return None
    name, rhs = stripped.split("=", 1)
    if name.strip() != "COMPONENT_DIRS":
        return None
    try:
        value = ast.literal_eval(rhs.strip())
    except (SyntaxError, ValueError):
        return None
    return value if isinstance(value, tuple) else None


def baseline_module_dirs(root, ref):
    """基线提交下 `src/evilswe/` 已有的模块目录名（拦截把既有模块列入白名单）。"""
    result = git_run(root, "ls-tree", "-d", "--name-only", ref, "src/evilswe/")
    if result.returncode != 0:
        return ()
    names = []
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        path = line.strip().rstrip("/")
        if not path:
            continue
        parts = path.split("/")
        if len(parts) >= 3 and parts[-1] not in names:
            names.append(parts[-1])
    return tuple(names)


def is_expected_baseline_change(diff_text, reserved=NON_COMPONENT_KERNEL_MODULES):
    """白名单单点增列：只允许 COMPONENT_DIRS 末尾追加一个「新构件目录」。

    追加项必须是新构件目录名：不得是既有微核模块（`reserved`）、不得与现有成员
    重复，其余成员与顺序不变，其它逻辑改动一律拒绝。
    """
    removed = []
    added = []
    for line in diff_text.splitlines():
        if line.startswith("---") or line.startswith("+++"):
            continue
        if line.startswith("-"):
            removed.append(line[1:])
        elif line.startswith("+"):
            added.append(line[1:])
    if len(removed) != 1 or len(added) != 1:
        return False
    old = parse_component_dirs(removed[0])
    new = parse_component_dirs(added[0])
    if old is None or new is None:
        return False
    if len(new) != len(old) + 1 or new[:-1] != old:
        return False
    name = new[-1]
    if not isinstance(name, str) or not name.strip() or not name.isidentifier():
        return False
    if name in old or name in set(reserved):
        return False
    return True
