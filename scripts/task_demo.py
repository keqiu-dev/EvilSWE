#!/usr/bin/env python3
"""M1 出口判据 ① 任务部分演示：单任务全生命周期时间线 + 依赖任务对时间线。

演示步骤（每次运行唯一临时目录，不污染工作区）：
1. 微核装配：IdentityRegistry + TaskRegistry（内存 store seam，任务 05 可替换落盘）；
2. 单任务全生命周期：创建→发布→认领→运行→暂停→恢复（产物与历史保留）→完成，
   打印状态迁移时间线（时间戳 + from→to + 操作者）；
3. 依赖任务对：B 依赖 A，A 完成前 B 认领被拒（dependency_not_ready），
   A 完成后 B 才进入 running，打印双任务时间线；
4. 调度面证据：单项目并发上限排队/背压快照 + 阻塞元数据 + 200 步调度开销 P95。

退出码 0 = 全部演示通过；非 0 = 存在失败项（输出差异）。
"""

import os
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

from evilswe.identity.catalog import AttributeCatalog  # noqa: E402
from evilswe.identity.constants import STATUS_STARTED  # noqa: E402
from evilswe.identity.registry import IdentityRegistry  # noqa: E402
from evilswe.identity.store import JsonFileStore  # noqa: E402
from evilswe.task.constants import (  # noqa: E402
    BLOCK_REASON_TOOL_FAILURE,
    REASON_DEPARTMENTS,
    STATUS_BLOCKED,
    STATUS_COMPLETED,
    STATUS_PAUSED,
    STATUS_PENDING_CLAIM,
    STATUS_RUNNING,
)
from evilswe.task.errors import (  # noqa: E402
    REASON_BLOCKED_METADATA_MISSING,
    REASON_DEPENDENCY_NOT_READY,
    TaskError,
)
from evilswe.task.registry import TaskRegistry  # noqa: E402

IDENTITY_CONFIG = os.path.join(REPO_ROOT, "config", "identity-attributes.json")

WORKER_ATTRIBUTES = {
    "soul": {"ref": "soul://pending", "version": 1},
    "department": "software",
    "role": "engineer",
    "level": "P5",
    "capability": ["python", "task-scheduling"],
    "memory": {"namespace": "worker/task-demo"},
    "permission": ["repo:read"],
    "model": ["primary-model"],
}


def print_timeline(title, task_id, history):
    print("  [%s] 时间线（%s，%d 条）：" % (title, task_id, len(history)))
    for index, entry in enumerate(history):
        print(
            "    %2d) %s  %-12s -> %-13s actor=%-34s reason=%s"
            % (
                index + 1,
                entry.get("at", ""),
                entry.get("from") or "(new)",
                entry.get("to", ""),
                entry.get("actor", ""),
                entry.get("reason", ""),
            )
        )


def main():
    base_dir = tempfile.mkdtemp(prefix="evilswe-task-demo-")
    print("演示存储目录：%s" % base_dir)
    ok = True

    # ---- 1. 微核装配 ----
    identity = IdentityRegistry(
        store=JsonFileStore(os.path.join(base_dir, "identity")),
        catalog=AttributeCatalog.load(IDENTITY_CONFIG),
    )
    registry = TaskRegistry.bootstrap(root=base_dir, identity_registry=identity)
    worker = identity.create(attributes=dict(WORKER_ATTRIBUTES), label="任务演示-Worker")
    identity.transition(worker.worker_id, STATUS_STARTED)
    worker_id = worker.worker_id
    print("[INFO] 微核装配：kernel pid=%d worker=%s（status=started）"
          % (registry.kernel_pid, worker_id))

    # ---- 2. 单任务全生命周期 ----
    print("\n[场景 1] 单任务全生命周期：创建→发布→认领→运行→暂停→恢复→完成")
    single = registry.create(
        title="单任务全生命周期演示",
        project="proj-demo",
        initiator="pm-demo",
        priority=1,
    )
    registry.publish(single.task_id)
    claimed = registry.claim(single.task_id, worker_id)
    if claimed.status != STATUS_RUNNING:
        print("[FAIL] 认领后状态异常：%s" % claimed.status)
        ok = False
    registry.report_status(
        single.task_id,
        worker_id,
        status=STATUS_RUNNING,
        progress={"step": 1},
        artifact_refs=[{"git_sha": "a" * 40, "doc_version": "v1"}],
    )
    registry.pause(single.task_id)
    paused = registry.get(single.task_id)
    if paused.status != STATUS_PAUSED:
        print("[FAIL] 暂停未生效：%s" % paused.status)
        ok = False
    paused_artifacts = list(paused.artifact_refs)
    resumed = registry.resume(single.task_id)
    if resumed.status != STATUS_RUNNING or resumed.artifact_refs != paused_artifacts:
        print("[FAIL] 恢复未复原产物或状态：%s" % resumed.status)
        ok = False
    registry.complete(
        single.task_id,
        worker_id=worker_id,
        artifact_refs=[{"git_sha": "b" * 40, "doc_version": "v2"}],
    )
    single_history = registry.history(single.task_id)
    print_timeline("单任务", single.task_id, single_history)
    expected_tos = [
        "created",
        "pending_claim",
        "running",
        "paused",
        "running",
        "completed",
    ]
    actual_tos = [entry["to"] for entry in single_history]
    if actual_tos == expected_tos and registry.get(single.task_id).status == STATUS_COMPLETED:
        print("[OK] 单任务全生命周期跑通，状态迁移全程可查（含暂停/恢复产物保留）")
    else:
        print("[FAIL] 单任务生命周期序列异常：%s" % actual_tos)
        ok = False

    # ---- 3. 依赖任务对 ----
    print("\n[场景 2] 依赖任务对：B 依赖 A，A 完成前 B claim 被拒 dependency_not_ready")
    task_a = registry.create(
        title="依赖对-A（前置）", project="proj-demo", initiator="pm-demo", priority=2
    )
    registry.publish(task_a.task_id)
    task_b = registry.create(
        title="依赖对-B（依赖 A）",
        project="proj-demo",
        initiator="pm-demo",
        dependencies=[task_a.task_id],
        priority=2,
    )
    registry.publish(task_b.task_id)
    rejected_reason = None
    try:
        registry.claim(task_b.task_id, worker_id)
    except TaskError as exc:
        rejected_reason = exc.reason
    if rejected_reason == REASON_DEPENDENCY_NOT_READY:
        print("[OK] A 完成前 B claim 被拒：reason=%s" % rejected_reason)
    else:
        print("[FAIL] 依赖守卫未生效：reason=%s" % rejected_reason)
        ok = False
    if registry.get(task_b.task_id).status != STATUS_PENDING_CLAIM:
        print("[FAIL] B 未保持待认领：%s" % registry.get(task_b.task_id).status)
        ok = False

    registry.claim(task_a.task_id, worker_id)
    registry.complete(
        task_a.task_id,
        worker_id=worker_id,
        artifact_refs=[{"git_sha": "c" * 40, "doc_version": "v1"}],
    )
    claimed_b = registry.claim(task_b.task_id, worker_id)
    if claimed_b.status != STATUS_RUNNING:
        print("[FAIL] A 完成后 B 未进入 running：%s" % claimed_b.status)
        ok = False
    registry.complete(
        task_b.task_id,
        worker_id=worker_id,
        artifact_refs=[{"git_sha": "d" * 40, "doc_version": "v1"}],
    )
    history_a = registry.history(task_a.task_id)
    history_b = registry.history(task_b.task_id)
    print_timeline("任务 A", task_a.task_id, history_a)
    print_timeline("任务 B", task_b.task_id, history_b)
    b_running_after_a_completed = False
    for entry in history_b:
        if entry["to"] == STATUS_RUNNING:
            b_running_after_a_completed = registry.get(task_a.task_id).status == STATUS_COMPLETED
    if b_running_after_a_completed and history_b[-1]["to"] == STATUS_COMPLETED:
        print("[OK] 依赖任务按序执行：B 仅在 A 完成后进入 running 并完成")
    else:
        print("[FAIL] 依赖任务顺序异常")
        ok = False

    # ---- 4. 阻塞元数据（NFR-009）----
    print("\n[场景 3] 阻塞元数据：缺 reason_code/responsible_department 拒绝进入 blocked")
    blocked_task = registry.create(
        title="阻塞演示", project="proj-demo", initiator="pm-demo"
    )
    registry.publish(blocked_task.task_id)
    registry.claim(blocked_task.task_id, worker_id)
    missing_reason = None
    try:
        registry.block(
            blocked_task.task_id,
            reason_code=BLOCK_REASON_TOOL_FAILURE,
            responsible_department="",
        )
    except TaskError as exc:
        missing_reason = exc.reason
    if missing_reason == REASON_BLOCKED_METADATA_MISSING:
        print("[OK] 缺 responsible_department 被拒：reason=%s" % missing_reason)
    else:
        print("[FAIL] 阻塞元数据守卫未生效：reason=%s" % missing_reason)
        ok = False
    dept = REASON_DEPARTMENTS[BLOCK_REASON_TOOL_FAILURE]
    blocked = registry.block(
        blocked_task.task_id,
        reason_code=BLOCK_REASON_TOOL_FAILURE,
        responsible_department=dept,
    )
    if (
        blocked.status == STATUS_BLOCKED
        and blocked.reason_code == BLOCK_REASON_TOOL_FAILURE
        and blocked.responsible_department == dept
    ):
        print(
            "[OK] 阻塞状态查询输出含 reason_code=%s responsible_department=%s"
            % (blocked.reason_code, blocked.responsible_department)
        )
    else:
        print("[FAIL] 阻塞查询缺少元数据")
        ok = False
    registry.resume(blocked_task.task_id)
    registry.complete(blocked_task.task_id, worker_id=worker_id)

    # ---- 5. 调度面快照 + 200 步调度开销 P95（NFR §4）----
    print("\n[场景 4] 调度面：并发上限背压可见 + 200 步调度开销 P95")
    registry2 = TaskRegistry.bootstrap(
        root=base_dir, identity_registry=identity
    )
    # 8 个并行运行 + 第 9 个排队（单项目并发上限）
    demo_tasks = []
    for index in range(9):
        task = registry2.create(
            title="并发演示-%d" % index,
            project="proj-concurrency",
            initiator="pm-demo",
            priority=0,
        )
        registry2.publish(task.task_id)
        demo_tasks.append(task)
    for task in demo_tasks[:8]:
        registry2.claim(task.task_id, worker_id)
    queued = registry2.claim(demo_tasks[8].task_id, worker_id)
    snap = registry2.snapshot()
    print(
        "       snapshot: running=%d queued=%d total=%d overflow=%d "
        "backpressure_count=%d"
        % (
            snap["running"],
            snap["queued"],
            snap["total"],
            snap["overflow"],
            snap["backpressure_count"],
        )
    )
    if (
        queued.status == STATUS_PENDING_CLAIM
        and snap["running"] == 8
        and snap["queued"] == 1
        and snap["total"] == 9
        and snap["backpressure_count"] >= 1
    ):
        print("[OK] 单项目第 9 个并行任务排队且 snapshot 背压可见（不静默丢弃）")
    else:
        print("[FAIL] 并发上限/背压未见效")
        ok = False

    # 200 次调度步骤（只计依赖判定+准入+记账）
    registry3 = TaskRegistry.bootstrap(root=base_dir, identity_registry=identity)
    for index in range(200):
        task = registry3.create(
            title="性能演示-%03d" % index,
            project="proj-perf",
            initiator="pm-demo",
        )
        registry3.publish(task.task_id)
        registry3.claim(task.task_id, worker_id)
        registry3.complete(task.task_id, worker_id=worker_id)
    stats = registry3.scheduling_stats()
    print(
        "       timing_stats: count=%d p50=%.3fms p95=%.3fms max=%.3fms（不含工具执行）"
        % (
            stats["count"],
            stats["p50_ms"],
            stats["p95_ms"],
            stats["max_ms"],
        )
    )
    if stats["count"] >= 200 and stats["p95_ms"] <= 2000.0:
        print("[OK] 调度开销满足 NFR §4 目标：200 步 P95=%.3fms ≤ 2000ms"
              % stats["p95_ms"])
    else:
        print("[FAIL] 调度开销超线：p95=%.3fms count=%d"
              % (stats["p95_ms"], stats["count"]))
        ok = False

    print("\n演示结论：%s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())