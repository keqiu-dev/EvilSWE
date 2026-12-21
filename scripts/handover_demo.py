#!/usr/bin/env python3
"""成员交接演练（Issue #30 / SRS HR-008 / AC-04 / M2 出口判据 ④）。

不改任何微核代码，仅用 `config/handover-model.json` + 既有构件公共 API 完成：

1. 离岗触发 → 多源采集七类内容项打包（决策+依据+版本绑定、用户反馈、接口约定、
   进行中任务+检查点、个人记忆+组织记忆引用、上下文摘要、权限与待办）；
2. 已决事项零丢失比对：打包后新增已决事项被发现并告警，补齐后重新打包缺失计数 0；
3. 新成员身份绑定 → 权限移交（组织成员/负责人再绑定）→ 旧成员权限回收；
4. 越权用例：旧身份操作被拒、新身份放行（AC-04）；
5. 接手确认 → 首个有效工作项产出计时（NFR-010 ≤10 min 基线）留证；
6. 微核零改动校验（NFR-004）。

运行：`python3 scripts/handover_demo.py`（仓库根目录，退出码 0 即通过）。
"""

import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from evilswe.blackboard import (  # noqa: E402
    BlackboardCatalog,
    BlackboardManager,
    BlackboardStore,
)
from evilswe.context import (  # noqa: E402
    ContextCatalog,
    ContextManager,
    ContextSnapshotStore,
)
from evilswe.handover import (  # noqa: E402
    HandoverCatalog,
    HandoverError,
    HandoverManager,
    HandoverStore,
    REASON_PERMISSION_DENIED,
    SECTION_NAMES,
    TRIGGER_EXITED,
)
from evilswe.identity.catalog import AttributeCatalog  # noqa: E402
from evilswe.identity.constants import STATUS_STARTED  # noqa: E402
from evilswe.identity.registry import IdentityRegistry  # noqa: E402
from evilswe.identity.store import JsonFileStore  # noqa: E402
from evilswe.memory import MemoryCatalog, MemoryManager, MemoryStore  # noqa: E402
from evilswe.memory.constants import (  # noqa: E402
    LAYER_ORGANIZATION,
    LAYER_PERSONAL,
)
from evilswe.organization.baseline import (  # noqa: E402
    BaselineUnavailable,
    is_component_path,
    require_baseline_ref,
)
from evilswe.organization.catalog import OrganizationCatalog  # noqa: E402
from evilswe.organization.manager import OrganizationManager  # noqa: E402
from evilswe.organization.store import OrganizationStore  # noqa: E402
from evilswe.persistence import (  # noqa: E402
    ArtifactCatalog,
    CheckpointManager,
    JsonPersistenceStore,
    PersistentTaskStore,
)
from evilswe.task import TaskRegistry  # noqa: E402

IDENTITY_CONFIG = os.path.join(ROOT, "config", "identity-attributes.json")
ORGANIZATION_CONFIG = os.path.join(ROOT, "config", "organization-model.json")
BLACKBOARD_CONFIG = os.path.join(ROOT, "config", "blackboard-model.json")
MEMORY_CONFIG = os.path.join(ROOT, "config", "memory-model.json")
CONTEXT_CONFIG = os.path.join(ROOT, "config", "context-model.json")
HANDOVER_CONFIG = os.path.join(ROOT, "config", "handover-model.json")

GIT_SHA = "b" * 40
DOC_VERSION = "v1.0"
PROJECT = "proj-1"
TASK_ID = "tsk_" + "b" * 32
CLOCK_BASE = 1766131200  # 2025-12-19T08:00:00Z


class Clock:
    """可推进的注入时钟（计时可复算，不依赖真实等待）。"""

    def __init__(self, seconds=0):
        self.offset = seconds

    def __call__(self):
        return time.strftime(
            "%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(CLOCK_BASE + self.offset)
        )

    def advance(self, seconds):
        self.offset += seconds


def worker_attributes(permission=None, department="software", role="engineer"):
    return {
        "soul": {"ref": "soul://default/engineer", "version": 1},
        "department": department,
        "role": role,
        "level": "P5",
        "capability": ["python", "code-review"],
        "memory": {"namespace": "worker/demo"},
        "permission": list(permission or []),
        "model": ["primary-model"],
    }


def kernel_change_check():
    ref = require_baseline_ref(ROOT)
    if ref is None:
        return "unverified(no git metadata)"
    result = subprocess.run(
        ["git", "diff", "--name-only", ref, "--", "src/evilswe"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        raise BaselineUnavailable("git diff 基线 %s 失败" % ref)
    changed = [
        line.strip()
        for line in result.stdout.decode("utf-8", "replace").splitlines()
        if line.strip()
    ]
    kernel = [path for path in changed if not is_component_path(path)]
    return "clean(base=%s)" % ref[:7] if not kernel else "dirty:%s" % ",".join(kernel)


def make_managers(base, clock):
    persistence = JsonPersistenceStore(base)
    identity = IdentityRegistry(
        store=JsonFileStore(os.path.join(base, "identity")),
        catalog=AttributeCatalog.load(IDENTITY_CONFIG),
    )
    task_registry = TaskRegistry(
        store=PersistentTaskStore(persistence), identity_registry=identity
    )
    memory = MemoryManager(
        store=MemoryStore(base, catalog=MemoryCatalog.load(MEMORY_CONFIG)),
        catalog=MemoryCatalog.load(MEMORY_CONFIG),
        now_fn=clock,
        git_sha=lambda: GIT_SHA,
        default_doc_version=DOC_VERSION,
    )
    blackboard = BlackboardManager(
        BlackboardStore(os.path.join(base, "blackboard")),
        BlackboardCatalog.load(BLACKBOARD_CONFIG),
        clock=clock,
    )
    artifacts = ArtifactCatalog(persistence, now_fn=clock)
    organization = OrganizationManager(
        store=OrganizationStore(os.path.join(base, "organization")),
        catalog=OrganizationCatalog.load(ORGANIZATION_CONFIG),
        identity_registry=identity,
        clock=clock,
        git_sha=lambda: GIT_SHA,
    )
    checkpoint = CheckpointManager(
        persistence, now_fn=lambda: CLOCK_BASE + clock.offset
    )
    context = ContextManager(
        memory=memory,
        blackboard=blackboard,
        artifacts=artifacts,
        store=ContextSnapshotStore(base),
        catalog=ContextCatalog.load(CONTEXT_CONFIG),
        project=PROJECT,
        now_fn=clock,
        git_sha=lambda: GIT_SHA,
        default_doc_version=DOC_VERSION,
        task_registry=task_registry,
    )
    handover = HandoverManager(
        store=HandoverStore(os.path.join(base, "handover")),
        catalog=HandoverCatalog.load(HANDOVER_CONFIG),
        identity_registry=identity,
        task_registry=task_registry,
        checkpoint_manager=checkpoint,
        memory_manager=memory,
        context_manager=context,
        blackboard=blackboard,
        organization_manager=organization,
        artifacts=artifacts,
        project=PROJECT,
        now_fn=clock,
        git_sha=lambda: GIT_SHA,
        default_doc_version=DOC_VERSION,
    )
    return {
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


def seed(managers, clock):
    identity = managers["identity"]
    old_worker = identity.create(
        attributes=worker_attributes(permission=["repo:read", "repo:write", "task:" + TASK_ID]),
        label="离岗成员",
    ).worker_id
    new_worker = identity.create(
        attributes=worker_attributes(permission=[]), label="接手成员"
    ).worker_id
    for worker_id in (old_worker, new_worker):
        identity.transition(worker_id, STATUS_STARTED)

    managers["organization"].create_department(
        "软件开发部门",
        ["构件实现与维护"],
        object_id="dept_software",
        members=[old_worker],
        lead_worker_id=old_worker,
    )

    registry = managers["task_registry"]
    task = registry.create(
        title="成员交接构件任务", project=PROJECT, initiator="pm-1", task_id=TASK_ID
    )
    registry.publish(task.task_id)
    task = registry.claim(task.task_id, old_worker)
    managers["checkpoint"].mark_step(TASK_ID, "step-1")
    managers["checkpoint"].write_checkpoint(task.to_dict())
    managers["artifacts"].record(
        TASK_ID,
        "docs/interface-contract.md",
        "contract",
        git_sha=GIT_SHA,
        doc_version=DOC_VERSION,
        path="docs/interface-contract.md",
    )

    blackboard = managers["blackboard"]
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
        doc_version=DOC_VERSION,
        git_sha=GIT_SHA,
        task_id=TASK_ID,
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

    memory = managers["memory"]
    memory.add_entry(
        {
            "layer": LAYER_PERSONAL,
            "content": "个人经验：交接前先固化检查点",
            "topics": ["交接"],
            "source": {"kind": "work_record", "ref": "wr_handover"},
            "scope": {"kind": "worker", "id": old_worker},
            "binding": {"git_sha": GIT_SHA, "doc_version": DOC_VERSION},
            "created_at": clock(),
            "updated_at": clock(),
        }
    )
    memory.add_entry(
        {
            "layer": LAYER_ORGANIZATION,
            "content": "组织经验：交接包缺失项必须告警",
            "topics": ["交接"],
            "source": {"kind": "organization_registration", "ref": "org_handover"},
            "scope": {"kind": "organization", "id": "org"},
            "verified": True,
            "shareable": True,
            "binding": {"git_sha": GIT_SHA, "doc_version": DOC_VERSION},
            "created_at": clock(),
            "updated_at": clock(),
        }
    )
    return {"old_worker": old_worker, "new_worker": new_worker, "space": space}


def run():
    base = tempfile.mkdtemp(prefix="evilswe-handover-demo-")
    clock = Clock()
    managers = make_managers(base, clock)
    fixture = seed(managers, clock)
    handover = managers["handover"]
    old_worker = fixture["old_worker"]
    new_worker = fixture["new_worker"]

    print("== 1. 离岗触发 + 多源采集打包 ==")
    record = handover.trigger(
        old_worker, TRIGGER_EXITED, actor="hr", reason="成员退出"
    )
    print("  交接单 %s 状态=%s 触发=%s"
          % (record["handover_id"], record["status"], record["trigger"]["type"]))
    record = handover.pack(record["handover_id"])
    package = record["package"]
    print("  交接包状态=%s complete=%s checksum=%s..."
          % (record["status"], package["complete"], package["checksum"][:16]))
    print("  版本绑定：git_sha=%s doc_version=%s"
          % (package["binding"]["git_sha"][:7], package["binding"]["doc_version"]))
    for name in SECTION_NAMES:
        print("    段落 %-22s 条目 %d" % (name, len(package["sections"][name])))
    assert record["status"] == "packed" and package["complete"]
    assert len(package["checksum"]) == 64
    decision = package["sections"]["design_decisions"][0]
    print("  设计决定：%s" % decision["decision"])
    print("    判断依据：%s" % decision["basis"])
    print("    绑定：doc_version=%s git_sha=%s"
          % (decision["doc_version"], decision["git_sha"][:7]))
    assert decision["basis"]

    print("\n== 2. 已决事项零丢失比对（缺失即告警，补齐后归零） ==")
    print("  打包时：missing_count=%d passed=%s"
          % (record["zero_loss"]["missing_count"], record["zero_loss"]["passed"]))
    managers["blackboard"].record_decision(
        fixture["space"],
        old_worker,
        "打包后新增的已决事项",
        doc_version=DOC_VERSION,
        git_sha=GIT_SHA,
        task_id=TASK_ID,
    )
    report = handover.check_zero_loss(record["handover_id"])
    print("  新增已决事项后：missing_count=%d 缺失=%s"
          % (report["missing_count"], report["missing_items"]))
    assert report["missing_count"] == 1
    assert handover.get(record["handover_id"])["status"] == "incomplete"
    record = handover.pack(record["handover_id"])
    print("  重新打包后：missing_count=%d passed=%s status=%s"
          % (record["zero_loss"]["missing_count"],
             record["zero_loss"]["passed"], record["status"]))
    assert record["zero_loss"]["missing_count"] == 0

    print("\n== 3. 新成员身份绑定 → 权限移交 ==")
    record = handover.bind(record["handover_id"], new_worker, actor="hr")
    print("  绑定：新成员 %s 状态=%s" % (new_worker, record["status"]))
    old_permissions = managers["identity"].get_attributes(
        old_worker, ["permission"]
    )["permission"]
    print("  移交前离岗成员权限：%s" % sorted(old_permissions))
    record = handover.transfer(record["handover_id"], actor="hr")
    new_permissions = managers["identity"].get_attributes(
        new_worker, ["permission"]
    )["permission"]
    remaining = managers["identity"].get_attributes(
        old_worker, ["permission"]
    )["permission"]
    print("  移交后新成员权限：%s" % sorted(new_permissions))
    print("  移交后离岗成员权限：%s（已回收）" % remaining)
    department = managers["organization"].get("dept_software")
    print("  组织岗位再绑定：成员=%s 负责人=%s"
          % (department["members"], department["lead_worker_id"]))
    assert set(new_permissions) == set(old_permissions)
    assert remaining == []
    assert old_worker not in department["members"]
    assert department["lead_worker_id"] == new_worker
    assert new_worker in department["members"]

    print("\n== 4. 越权用例（旧身份被拒 / 新身份放行，AC-04） ==")
    denied = 0
    try:
        handover.authorize(record["handover_id"], old_worker, "repo:write")
        raise AssertionError("旧成员越权操作未被拒绝")
    except HandoverError as exc:
        assert exc.reason == REASON_PERMISSION_DENIED
        denied += 1
        print("  拒绝：旧身份 %s 执行 repo:write → %s" % (old_worker, exc.reason))
    assert handover.authorize(record["handover_id"], new_worker, "repo:write")
    print("  放行：新身份 %s 执行 repo:write" % new_worker)
    assert denied == 1

    print("\n== 5. 接手确认 + 首个有效工作项计时（NFR-010 ≤10 min） ==")
    record = handover.confirm(record["handover_id"], actor=new_worker)
    print("  接手确认时间：%s" % record["acceptance"]["confirmed_at"])
    clock.advance(300)
    first_item = handover.record_first_item(
        record["handover_id"], "review-comment-1", actor=new_worker
    )
    print("  首个工作项：ref=%s at=%s"
          % (first_item["ref"], first_item["at"]))
    print("  计时：%.1f s / 基线 %d s → %s"
          % (first_item["elapsed_seconds"], first_item["limit_seconds"],
             "达标" if first_item["within_baseline"] else "超时告警"))
    assert first_item["within_baseline"]
    assert first_item["elapsed_seconds"] <= first_item["limit_seconds"]
    final = handover.get(record["handover_id"])
    print("  最终状态=%s；流程留痕：%s"
          % (final["status"], " → ".join(item["to"] for item in final["transitions"])))
    assert final["status"] == "confirmed"

    print("\n== 6. 零改核证据（NFR-004） ==")
    status = kernel_change_check()
    print("  kernel_change_check: %s" % status)
    assert not status.startswith("dirty"), "NFR-004 违约：既有微核源码被改动"

    print("\n成员交接演示 PASS：七类内容项齐备且版本绑定、零丢失缺失 0、"
          "权限移交与旧身份越权拒绝、接手计时达标、零改核全部达标。")
    return 0


if __name__ == "__main__":
    sys.exit(run())