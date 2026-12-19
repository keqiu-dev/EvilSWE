"""测试共享工具：临时存储目录、注册表构造、属性目录写入。

所有测试统一在 `IdentityRegistry` 公开 seam 上断言，不触碰私有实现细节。
"""

import json
import os
import shutil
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

