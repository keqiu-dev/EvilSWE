#!/usr/bin/env python3
"""面向任务的上下文管理演示（Issue #26 / M2 判据 ④ 交接支撑 / AC-04）。

不改任何微核代码，仅用 `config/context-model.json` + 既有构件公共 API 完成：

1. 会话 1：种黑板事件/决策、任务文档、记忆 → 组装四区块 → 快照随检查点保存；
2. 会话 2（新实例、同一存储目录）：凭快照重建，两次会话的上下文逐区块比对，
   关键决策与判断依据完整（丢失 0）；
3. 过期识别：失效/被取代记忆与旧版本文档标记 obsolete 并默认排除；
4. 项目边界：跨项目请求抛错拒绝（NFR-008，无部分上下文）；
5. 新成员摘要：确定性模板渲染五段现状报告（无模型参与）；
6. 微核零改动校验（NFR-004）。

运行：`python3 scripts/context_demo.py`（仓库根目录，退出码 0 即通过）。
"""

import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from evilswe.blackboard import (  # noqa: E402
    KIND_TASK_PUBLISHED,
    KIND_USER_PARTICIPATION,
    BlackboardCatalog,
    BlackboardManager,
    BlackboardStore,
)
from evilswe.blackboard.constants import (  # noqa: E402
    ROLE_DECISION_REQUEST,
    USER_ACTOR_PREFIX,
)
from evilswe.context import (  # noqa: E402
    BLOCK_DECISIONS,
    BLOCK_DOCUMENTS,
    BLOCK_MEMORIES,
    BLOCK_TASK_EVENTS,
    REASON_CROSS_PROJECT_DENIED,
    ContextCatalog,
    ContextError,
    ContextManager,
    ContextSnapshotStore,
)
from evilswe.memory import (  # noqa: E402
    LAYERS,
    MemoryCatalog,
    MemoryManager,
    MemoryStore,
)
from evilswe.memory.constants import STATUS_EXPIRED  # noqa: E402
from evilswe.organization.baseline import (  # noqa: E402
    BaselineUnavailable,
    is_component_path,
    require_baseline_ref,
)
from evilswe.persistence import (  # noqa: E402
    ArtifactCatalog,
    CheckpointManager,
    JsonPersistenceStore,
    PersistentTaskStore,
    WorkRecordLog,
)
from evilswe.task import TaskRegistry  # noqa: E402

CONTEXT_CONFIG = os.path.join(ROOT, "config", "context-model.json")
MEMORY_CONFIG = os.path.join(ROOT, "config", "memory-model.json")
BLACKBOARD_CONFIG = os.path.join(ROOT, "config", "blackboard-model.json")

GIT_SHA = "a" * 40
DOC_VERSION = "v1.4"
PROJECT = "proj-1"
TASK_ID = "tsk_" + "c" * 32
WORKER = "wkr_" + "a" * 32


class Clock:
    """可推进的注入时钟（时间戳可复算，不依赖真实等待）。"""

    def __init__(self, seconds=0):
        self.offset = seconds

    def __call__(self):
        base = 1766131200  # 2026-12-19T08:00:00Z
        return time.strftime(
            "%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(base + self.offset)
        )

    def advance(self, seconds):
        self.offset += seconds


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
    kernel = [p for p in changed if not is_component_path(p)]
    return "clean(base=%s)" % ref[:7] if not kernel else "dirty:%s" % ",".join(kernel)


def recall_context(project=PROJECT):
    return {
        "worker_id": WORKER,
        "groups": ["grp_platform"],
        "department": "dept_software",
        "project": project,
    }


def make_manager(base_dir, project=PROJECT, clock=None):
    clock = clock or Clock()
    catalog = ContextCatalog.load(CONTEXT_CONFIG)
    persistence = JsonPersistenceStore(base_dir)
    memory = MemoryManager(
        store=MemoryStore(base_dir, catalog=MemoryCatalog.load(MEMORY_CONFIG)),
        catalog=MemoryCatalog.load(MEMORY_CONFIG),
        now_fn=clock,
        git_sha=lambda: GIT_SHA,
        default_doc_version=DOC_VERSION,
    )
    blackboard = BlackboardManager(
        BlackboardStore(os.path.join(base_dir, "blackboard")),
        BlackboardCatalog.load(BLACKBOARD_CONFIG),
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
        git_sha=lambda: GIT_SHA,
        default_doc_version=DOC_VERSION,
        task_registry=task_registry,
    )


def seed(manager):
    """种任务上下文素材：任务归属、黑板事件/决策/用户决策请求、文档产物、五层记忆。"""
    if not manager.task_registry.store.exists(TASK_ID):
        manager.task_registry.create(
            title="上下文管理构件演示任务",
            project=PROJECT,
            initiator="pm-1",
            task_id=TASK_ID,
        )
    space = "space_dept_software"
    if not manager.blackboard.store.exists(space):
        manager.blackboard.create_department_space(
            "dept_software", "软件开发部门", members=[WORKER, "user:alice"]
        )
    manager.blackboard.publish(
        space,
        KIND_TASK_PUBLISHED,
        actor=WORKER,
        payload={"task_id": TASK_ID, "title": "上下文管理构件演示任务"},
    )
    manager.blackboard.post_discussion(
        space, WORKER, "上下文组织", "按任务切片重放组装，快照服务跨会话续作"
    )
    decision = manager.record_decision(
        TASK_ID,
        space,
        WORKER,
        "上下文组织采用组装快照（ADR-0005 方案 A 投影）",
        doc_version=DOC_VERSION,
        git_sha=GIT_SHA,
    )
    manager.blackboard.report_progress(
        space, WORKER, TASK_ID, 60, note="四区块组装与快照通道完成"
    )
    manager.blackboard.publish(
        space,
        KIND_USER_PARTICIPATION,
        actor=USER_ACTOR_PREFIX + "alice",
        payload={
            "user": "alice",
            "role": ROLE_DECISION_REQUEST,
            "body": "窗口配比待确认",
            "blocked_reason": "配比未确认",
            "waiting_on": "架构组",
            "attempted_paths": ["按 ADR-0005 默认配比"],
            "task_id": TASK_ID,
        },
    )
    manager.artifacts.record(
        TASK_ID, "docs/issue-26/spec.md", "spec",
        git_sha=GIT_SHA, doc_version=DOC_VERSION,
    )
    manager.artifacts.record(
        TASK_ID, "docs/issue-26/plan.md", "plan",
        git_sha=GIT_SHA, doc_version=DOC_VERSION,
    )
    manager.artifacts.record(
        TASK_ID, "docs/old-spec.md", "spec",
        git_sha="d" * 40, doc_version="v0.9",
    )
    work_record = WorkRecordLog(
        JsonPersistenceStore(manager.store.base_dir), now_fn=manager._now_fn
    ).record(TASK_ID, "transition", payload={"to": "running"})
    manager.memory.settle_from_work_record(
        work_record, WORKER, topics=["上下文"], content="个人经验：先落快照再续作"
    )
    for layer in LAYERS:
        if layer == "personal":
            continue
        manager.memory.add_entry(
            {
                "layer": layer,
                "content": "%s 层经验：上下文组装取数口径" % layer,
                "topics": ["上下文"],
                "source": {"kind": "work_record", "ref": "wr_%s" % layer},
                "scope": {
                    "kind": manager.memory.catalog.scope_kind_for(layer),
                    "id": {
                        "group": "grp_platform",
                        "department": "dept_software",
                        "project": PROJECT,
                        "organization": "org",
                    }.get(layer, "org"),
                },
                "binding": {"git_sha": GIT_SHA, "doc_version": DOC_VERSION},
                "verified": layer == "organization",
                "created_at": manager._now_fn(),
            }
        )
    invalid = manager.memory.add_entry(
        {
            "layer": "department",
            "content": "过期经验：上下文只重放事件不快照",
            "topics": ["上下文"],
            "source": {"kind": "work_record", "ref": "wr_stale"},
            "scope": {"kind": "department", "id": "dept_software"},
            "status": STATUS_EXPIRED,
            "binding": {"git_sha": GIT_SHA, "doc_version": DOC_VERSION},
            "created_at": manager._now_fn(),
        }
    )
    return {"space": space, "decision": decision, "invalid": invalid}


def run():
    base = tempfile.mkdtemp(prefix="evilswe-context-demo-")
    print("== 1. 会话 1：组装（记忆 top-20 + 黑板事件流 + 任务文档 + 关键决策） ==")
    manager = make_manager(base)
    fixture = seed(manager)
    context = manager.assemble(TASK_ID, recall_context=recall_context())
    blocks = context["blocks"]
    print("  四区块：memories=%d task_events=%d decisions=%d documents=%d"
          % (len(blocks[BLOCK_MEMORIES]), len(blocks[BLOCK_TASK_EVENTS]),
             len(blocks[BLOCK_DECISIONS]), len(blocks[BLOCK_DOCUMENTS])))
    for entry in blocks[BLOCK_DECISIONS]:
        print("    决策：%s（doc_version=%s，git_sha=%s）" % (
            entry["decision"], entry["doc_version"], entry["git_sha"]))
        print("    判断依据（事件流重放摘录）：%s" % entry["basis"])
    for entry in blocks[BLOCK_DOCUMENTS]:
        print("    文档：%s kind=%s 绑定 doc_version=%s"
              % (entry["name"], entry["kind"], entry["doc_version"]))
    assert len(blocks[BLOCK_DECISIONS]) == 1 and blocks[BLOCK_DECISIONS][0]["basis"]
    assert sorted(
        entry["kind"] for entry in blocks[BLOCK_DOCUMENTS]
    ) == ["plan", "spec"]

    print("\n== 2. 快照随检查点保存（context_snapshots 命名空间，同库原子写） ==")
    task = manager.task_registry.get(TASK_ID)
    checkpoint = CheckpointManager(
        JsonPersistenceStore(base), now_fn=lambda: 1766131200.0
    ).write_checkpoint(task.to_dict() if hasattr(task, "to_dict") else task)
    snapshot = manager.snapshot(
        TASK_ID,
        checkpoint_id=checkpoint["checkpoint_id"],
        recall_context=recall_context(),
    )
    print("  关联检查点：%s（checkpoints 命名空间，同库）"
          % checkpoint["checkpoint_id"])
    print("  快照：%s seq=%d task_id=%s checkpoint_id=%s"
          % (snapshot["snapshot_id"], snapshot["seq"],
             snapshot["task_id"], snapshot["checkpoint_id"]))
    print("  checksum：%s（绑定 doc_version=%s，git_sha=%s）"
          % (snapshot["checksum"][:16] + "...", snapshot["binding"]["doc_version"],
             snapshot["binding"]["git_sha"][:7]))
    assert snapshot["task_id"] == TASK_ID
    assert len(snapshot["checksum"]) == 64

    print("\n== 3. 会话 2（新实例、同一存储目录）：凭快照重建 ==")
    second = make_manager(base)
    rebuilt = second.rebuild(TASK_ID)
    print("  重建来源：source=%s snapshot_id=%s"
          % (rebuilt["source"], rebuilt.get("snapshot_id")))
    first_decisions = context["blocks"][BLOCK_DECISIONS]
    second_decisions = rebuilt["context"]["blocks"][BLOCK_DECISIONS]
    assert rebuilt["source"] == "snapshot", "缺快照，重建未走快照通道"
    assert rebuilt["context"]["blocks"] == context["blocks"], "重建内容与组装不一致"
    assert first_decisions == second_decisions, "跨会话关键决策不完整"
    print("  两次会话比对：blocks 逐区块一致（决策 %d 条，含结论/判断依据/版本绑定）"
          % len(second_decisions))
    print("    决策与依据完整：决策=%s；依据=%s"
          % (second_decisions[0]["decision"], second_decisions[0]["basis"]))

    print("\n== 4. 过期识别（失效/被取代记忆 + 旧版本文档 → obsolete，默认排除） ==")
    invalid_ids = {item["entry_id"] for item in context["obsolete"]["invalid_memories"]}
    assert fixture["invalid"]["entry_id"] in invalid_ids, "失效记忆未进 obsolete 清单"
    memory_contents = [
        entry["content"] for entry in blocks[BLOCK_MEMORIES]
    ]
    assert "过期经验：上下文只重放事件不快照" not in memory_contents, "失效记忆进入默认上下文"
    doc_names = {entry["name"] for entry in blocks[BLOCK_DOCUMENTS]}
    assert "docs/old-spec.md" not in doc_names, "旧版本文档进入默认上下文"
    stats = context["stats"]["obsolete"]
    print("  失效记忆：清单 %d 条（示例 status=%s）；旧版本文档：清单 %d 条（v0.9 绑定）"
          % (stats["invalid_memories"],
             context["obsolete"]["invalid_memories"][0]["status"],
             stats["stale_documents"]))
    for item in context["obsolete"]["stale_documents"]:
        print("    旧版本文档：%s（实际绑定 doc_version=%s）"
              % (item["name"], item["doc_version"]))

    print("\n== 5. 项目边界（NFR-008：跨项目/他项目任务请求拒绝，无部分上下文） ==")
    denied_count = 0
    before = len(second.store.list_keys())
    for intruder in ("proj-2", "proj-9"):
        intruder_manager = make_manager(base, project=intruder)
        for request_context in (recall_context(project=intruder), None):
            try:
                intruder_manager.assemble(
                    TASK_ID, recall_context=request_context
                )
                raise AssertionError("跨项目任务请求未被拒绝")
            except ContextError as exc:
                assert exc.reason == REASON_CROSS_PROJECT_DENIED
                denied_count += 1
                print("  拒绝：会话绑定 %s，请求 %r 的任务上下文（recall_project=%r）→ %s"
                      % (intruder, TASK_ID,
                         request_context.get("project") if request_context else None,
                         exc.reason))
    other_task = "tsk_" + "f" * 32
    if not second.task_registry.store.exists(other_task):
        second.task_registry.create(
            title="他项目任务",
            project="proj-2",
            initiator="pm-1",
            task_id=other_task,
        )
    try:
        second.assemble(other_task, recall_context=None)
        raise AssertionError("同项目会话读取他项目任务未被拒绝")
    except ContextError as exc:
        assert exc.reason == REASON_CROSS_PROJECT_DENIED
        denied_count += 1
        print("  拒绝：会话绑定 %s，请求他项目任务 %s → %s"
              % (PROJECT, other_task, exc.reason))
    assert denied_count == 5, "跨项目/他项目任务请求未全部拒绝"
    after = len(second.store.list_keys())
    assert after == before, "越权路径新增了快照"
    print("  共享库快照数不变（%d → %d）：越权路径零快照写入、零部分上下文"
          % (before, after))

    print("\n== 6. 新成员摘要（确定性模板，无模型参与） ==")
    summary = second.summarize(context=rebuilt["context"])
    print(summary["text"])
    for section in ("目标", "进展", "关键决策", "待办", "未决问题"):
        assert section in summary["sections"] and summary["sections"][section].strip()
    assert second.summarize(context=rebuilt["context"])["text"] == summary["text"], "摘要不确定"
    assert "上下文管理构件演示任务" in summary["sections"]["目标"]
    assert "架构组" in summary["sections"]["未决问题"]
    print("  摘要五段齐备且确定性（同输入同输出）：OK")

    print("\n== 7. 零改核证据（NFR-004） ==")
    status = kernel_change_check()
    print("  kernel_change_check: %s" % status)
    assert not status.startswith("dirty"), "NFR-004 违约：既有微核源码被改动"

    print("\n上下文管理演示 PASS：四区块组装、决策硬保留、跨会话重建完整、"
          "过期排除、跨项目 100% 拒绝、新成员摘要可读全部达标。")
    return 0


if __name__ == "__main__":
    sys.exit(run())
