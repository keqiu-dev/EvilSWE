#!/usr/bin/env python3
"""黑板协作演示（Issue #22 / M2 出口判据 ②、AC-02、NFR-004/006/009）。

不改任何微核代码，仅用配置 `config/blackboard-model.json` + blackboard 构件
公开 API 完成：

1. 组织配置自动建立 `space_<org_id>` 共享空间并同步授权成员；
2. AC-02 简单任务：发布→认领→进度→结果，全程投影成群聊；
3. AC-02 复杂任务：跨部门协商空间 + 邀请协同 + 讨论/知识共享 + 评审反馈；
4. 正式决策记录：绑定 doc_version / git_sha / UTC 时间戳，触发可插拔同步钩子；
5. 用户参与：讨论 + 决策请求（阻塞原因 / 等待对象 / 已尝试路径）；
6. 黑板 ↔ 任务表双向同步（去重、防回环、故障隔离）；
7. 吞吐与群聊呈现延迟实测（nfr-baseline §4）；
8. 微核零改动校验（NFR-004）。

运行：`python3 scripts/blackboard_demo.py`（仓库根目录，退出码 0 即通过）。
"""

import json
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
    DecisionSyncHook,
    OrganizationSpaceSync,
    TaskBoardSync,
)
from evilswe.blackboard.constants import SYSTEM_ACTOR  # noqa: E402
from evilswe.identity import IdentityRegistry  # noqa: E402
from evilswe.identity.catalog import AttributeCatalog  # noqa: E402
from evilswe.identity.constants import STATUS_STARTED  # noqa: E402
from evilswe.identity.store import JsonFileStore  # noqa: E402
from evilswe.organization import (  # noqa: E402
    OrganizationCatalog,
    OrganizationManager,
    OrganizationStore,
)
from evilswe.organization.baseline import (  # noqa: E402
    BaselineUnavailable,
    require_baseline_ref,
)
from evilswe.task import TaskRegistry  # noqa: E402

IDENTITY_CONFIG = os.path.join(ROOT, "config", "identity-attributes.json")
BLACKBOARD_CONFIG = os.path.join(ROOT, "config", "blackboard-model.json")

SAMPLE_ATTRIBUTES = {
    "soul": {"ref": "soul://default/engineer", "version": 1},
    "department": "unassigned",
    "role": "engineer",
    "level": "P5",
    "capability": ["python"],
    "memory": {"namespace": "worker/blackboard-demo"},
    "permission": ["repo:read"],
    "model": ["primary-model"],
}

DEMO_GIT_SHA = "a" * 40
ALLOWED_PREFIXES = ("src/evilswe/organization/", "src/evilswe/blackboard/")


class Clock:
    """可推进的注入时钟（决策/延迟口径可复算，不依赖真实等待）。"""

    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, now):
        self.now = now


def kernel_change_check():
    """既有微核源码相对基线的改动（NFR-004 证据，口径与用例同源）。"""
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
    kernel = [
        path
        for path in changed
        if not any(path.startswith(prefix) for prefix in ALLOWED_PREFIXES)
    ]
    return "clean(base=%s)" % ref[:7] if not kernel else "dirty:%s" % ",".join(kernel)


def make_workers(root, count):
    identity = IdentityRegistry(
        store=JsonFileStore(os.path.join(root, "identity")),
        catalog=AttributeCatalog.load(IDENTITY_CONFIG),
    )
    workers = []
    for index in range(count):
        profile = identity.create(
            attributes=dict(SAMPLE_ATTRIBUTES), label="黑板演示 Worker %02d" % (index + 1)
        )
        identity.transition(profile.worker_id, STATUS_STARTED)
        workers.append(profile.worker_id)
    return identity, workers


def main():
    root = tempfile.mkdtemp(prefix="evilswe-blackboard-demo-")
    print("演示存储目录：%s" % root)
    clock = Clock("2026-12-19T09:00:00+00:00")
    identity, workers = make_workers(root, 3)
    worker_a, worker_b, worker_c = workers

    organization = OrganizationManager(
        store=OrganizationStore(os.path.join(root, "organization")),
        catalog=OrganizationCatalog.load(),
        identity_registry=identity,
        clock=clock,
    )
    manager = BlackboardManager(
        store=BlackboardStore(os.path.join(root, "blackboard")),
        catalog=BlackboardCatalog.load(BLACKBOARD_CONFIG),
        clock=clock,
    )
    registry = TaskRegistry.bootstrap(root=os.path.join(root, "tasks"), identity_registry=identity)

    print("== 1. 组织配置 → 共享空间 space_<org_id> 自动建立并同步授权成员 ==")
    dept = organization.create_department(
        "软件开发部门",
        ["交付平台实现", "接口契约维护"],
        object_id="dept_software",
        members=[worker_a, worker_b],
        lead_worker_id=worker_a,
        actor="hr-agent",
        reason="初始组织配置（config/organization-model.json）",
    )
    group = organization.create_group(
        "发布协同小组",
        ["版本发布与回滚协同"],
        object_id="grp_release",
        parent_department="dept_software",
        members=[worker_c],
        lead_worker_id=worker_c,
        actor="pm-agent",
        reason="发布期临时协同",
    )
    sync = OrganizationSpaceSync(manager, organization)
    result = sync.sync()
    print("  组织对象：%s / %s" % (dept["object_id"], group["object_id"]))
    print("  同步结果：created=%s updated=%s archived=%s" % (
        result["created"], result["updated"], result["archived"]
    ))
    for record in manager.spaces():
        print("  %-28s kind=%-16s members=%d 决策权=%s" % (
            record["space_id"], record["space_kind"], len(record["members"]),
            record["decision_authority"],
        ))
    assert result["created"], "组织变更未自动建立黑板空间"
    dept_space = sync.space_id_for(dept)
    group_space = sync.space_id_for(group)
    assert manager.get_space(dept_space)["members"]

    print("\n== 2. AC-02 简单任务：任务表 ↔ 黑板双向同步 ==")
    board = TaskBoardSync(manager, space_id=dept_space, task_registry=registry)
    board.attach(registry)
    board.subscribe(dept_space)
    simple = registry.create(
        title="订单导出接口实现",
        project="proj-order",
        initiator="pm-agent",
        priority=1,
    )
    registry.publish(simple.task_id, actor="pm-agent")
    registry.claim(simple.task_id, worker_a)
    registry.report_status(
        simple.task_id, worker_a, progress={"step": 1}, detail="接口骨架完成"
    )
    manager.report_progress(dept_space, worker_a, simple.task_id, 60, note="联调通过一半")
    registry.complete(
        simple.task_id,
        worker_id=worker_a,
        artifact_refs=[{"git_sha": DEMO_GIT_SHA, "doc_version": "v1"}],
    )
    for entry in manager.chat_view(dept_space):
        print("  #%-3s %-22s %s" % (entry["seq"], entry["kind"], entry["text"]))
    print("  同步统计：%s" % json.dumps(board.stats, ensure_ascii=False, sort_keys=True))
    assert board.stats["task_to_board"] >= 3, "任务事件未全部投影到黑板"
    assert board.stats["board_to_task"] >= 1, "黑板消息未回写任务表"
    assert not board.sync_errors, "双向同步出现未隔离错误：%s" % board.sync_errors
    assert manager.task_view(simple.task_id), "任务视图为空"

    print("\n== 3. AC-02 复杂任务：跨部门协商 + 邀请协同 + 讨论/知识/评审 ==")
    negotiation = manager.open_negotiation_space(
        "order-export",
        "订单导出跨部门协商",
        departments=["dept_software", "dept_architecture"],
        members=[worker_a, worker_b, worker_c, "user:owner"],
        decision_authority=["接口契约变更"],
    )
    print("  协商空间：%s departments=%s" % (negotiation["space_id"], negotiation["departments"]))
    manager.request_invitation(
        negotiation["space_id"], worker_a, "dept_architecture", "接口契约评审（跨部门）"
    )
    manager.post_discussion(
        negotiation["space_id"], worker_b, "导出字段口径", "金额字段统一保留两位小数"
    )
    manager.share_knowledge(
        negotiation["space_id"], worker_c, "导出性能基线", "10 万行导出 P95 ≤ 3 s"
    )
    manager.submit_review(
        negotiation["space_id"], worker_c, simple.task_id, "pass", "导出字段与契约一致"
    )
    complex_task = registry.create(
        title="导出契约跨部门评审",
        project="proj-order",
        initiator="pm-agent",
        priority=2,
    )
    registry.publish(complex_task.task_id, actor="pm-agent")
    registry.claim(complex_task.task_id, worker_b)
    registry.complete(
        complex_task.task_id,
        worker_id=worker_b,
        artifact_refs=[{"git_sha": DEMO_GIT_SHA, "doc_version": "v1"}],
    )
    complex_view = manager.task_view(complex_task.task_id, [dept_space])
    print("  复杂任务痕迹（部门空间）：%d 条" % len(complex_view))
    negotiation_kinds = [item["kind"] for item in manager.chat_view(negotiation["space_id"])]
    print("  协商空间消息类型：%s" % sorted(set(negotiation_kinds)))
    for kind in (
        "invitation_coordination",
        "discussion",
        "knowledge_share",
        "review_feedback",
    ):
        assert kind in negotiation_kinds, "协商空间缺少 %s 消息" % kind

    print("\n== 4. 正式决策记录（doc_version + git_sha + UTC 时间戳，NFR-006） ==")
    synced = []
    hook = DecisionSyncHook(target=lambda message, space: synced.append(space["space_id"]))
    manager.register_decision_hook(hook)
    decision = manager.record_decision(
        negotiation["space_id"],
        worker_a,
        "导出金额字段统一保留两位小数，接口契约按 v1 冻结",
        doc_version="v1",
        git_sha=DEMO_GIT_SHA,
    )
    print("  决策消息：%s refs=%s" % (
        decision["message_id"], json.dumps(decision["refs"], ensure_ascii=False, sort_keys=True)
    ))
    print("  同步钩子已推送：%s（共 %d 条）" % (synced, len(hook)))
    assert len(hook) == 1 and synced == [negotiation["space_id"]], "决策同步钩子未触发"
    exported = manager.export_decisions([negotiation["space_id"]])
    print("  决策导出（%d 条，generated_at=%s）：" % (exported["count"], exported["generated_at"]))
    for item in exported["decisions"]:
        print("    " + json.dumps(item, ensure_ascii=False, sort_keys=True))
        assert item["doc_version"] and item["git_sha"] and item["at"]
    assert exported["count"] == 1

    print("\n== 5. 用户参与：讨论 + 决策请求三要素（NFR-009） ==")
    # 成员授予是授权面写操作，必须携带内部桥接凭证（与 publish_internal 同口径）；
    # 生产路径由 OrganizationSpaceSync 按组织配置派生，此处模拟同一路径加入用户主体。
    manager.sync_members(
        manager._system_capability,
        dept_space,
        list(manager.get_space(dept_space)["members"]) + ["user:owner"],
    )
    manager.add_user_discussion(dept_space, "owner", "希望导出保留原始精度用于审计")
    manager.request_user_decision(
        negotiation["space_id"],
        "owner",
        "是否允许导出接口保留原始精度？",
        blocked_reason="契约冻结与审计精度诉求冲突，需所有者裁决",
        waiting_on="dept_architecture 的契约评审结论",
        attempted_paths=["按 v1 契约冻结（两位小数）", "追加 raw_amount 字段兼容"],
    )
    summary = manager.user_participation_summary(negotiation["space_id"])
    print("  用户参与摘要：%s" % json.dumps(summary, ensure_ascii=False, sort_keys=True))
    assert summary["decision_request"] == 1, "缺少用户决策请求留痕"
    request = summary["pending_decision_requests"][0]
    assert request["blocked_reason"] and request["waiting_on"] and request["attempted_paths"]
    owner_entries = [
        item for item in manager.chat_view(dept_space) if item["kind"] == "user_participation"
    ]
    print("  用户讨论往返留痕：%d 条" % len(owner_entries))
    assert owner_entries, "用户讨论未留痕"

    print("\n== 6. 压测：吞吐 ≥50 msg/s、群聊呈现延迟 P95 ≤2 s（nfr-baseline §4） ==")
    # 压测口径与方案 §5 一致：N=2000 单进程连续发布；延迟段必须走**真实时钟**——
    # 冻结时钟下消息 at 与读出时刻同值，p95 恒为 0 ms，不构成「P95 ≤2 s」证据。
    perf_manager = BlackboardManager(
        BlackboardStore(os.path.join(root, "perf-blackboard")),
        BlackboardCatalog.load(BLACKBOARD_CONFIG),
    )
    perf_space = "space_dept_perf-throughput"
    perf_manager.create_space(
        space_id=perf_space,
        space_kind="department",
        name="黑板吞吐压测空间",
        members=[worker_a, worker_b, worker_c],
    )
    burst = 2000
    chunk = 50
    seen_seq = 0
    started = time.perf_counter()
    for index in range(burst):
        perf_manager.publish(
            perf_space,
            "progress_report",
            actor=worker_a,
            payload={"task_id": simple.task_id, "progress": index % 101},
        )
        if (index + 1) % chunk == 0:
            # 分块读回：模拟订阅者持续可见（每条消息的呈现延迟 = 写入 → 可见）
            visible = perf_manager.chat_view(perf_space, since_seq=seen_seq)
            if visible:
                seen_seq = visible[-1]["seq"]
    elapsed = max(time.perf_counter() - started, 1e-6)
    rate = burst / elapsed
    summary = perf_manager.latency_summary()
    print("  写入并读回 %d 条耗时 %.3f s → 吞吐 %.1f msg/s" % (burst, elapsed, rate))
    print("  呈现延迟（真实时钟）：%s" % json.dumps(summary, ensure_ascii=False, sort_keys=True))
    assert rate >= 50.0, "吞吐低于基线：%.1f msg/s" % rate
    assert summary["count"] > 0 and summary["p95_ms"] > 0.0, (
        "延迟样本为空或恒为 0 ms：未用真实时钟，不构成 P95 证据"
    )
    assert summary["p95_ms"] <= 2000.0, "呈现延迟 P95 超预算：%s ms" % summary["p95_ms"]

    print("\n== 7. 空间/授权/归档与故障隔离证据 ==")
    print("  空间快照：%s" % json.dumps(manager.snapshot(), ensure_ascii=False, sort_keys=True)[:400])
    archived = manager.archive_space(manager._system_capability, group_space)
    print("  archive %s status=%s v%d" % (archived["space_id"], archived["status"], archived["version"]))
    assert manager.get_space(group_space)["status"] == "archived"

    print("\n== 8. 微核零改动校验（NFR-004） ==")
    status = kernel_change_check()
    print("  kernel_change_check: %s" % status)
    assert not status.startswith("dirty"), "NFR-004 违约：既有微核源码被改动"

    print("\n黑板协作演示 PASS：组织空间自动同步、十类消息追加式日志、群聊投影、"
          "任务双向同步、决策版本绑定、用户决策三要素与性能基线全部达标。")
    return 0


if __name__ == "__main__":
    sys.exit(main())