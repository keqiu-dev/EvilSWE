#!/usr/bin/env python3
"""M1 出口判据 ④ / AC-08（任务级）演示：kill -9 注入 → 同 ID 恢复续跑 → 零重复。

演示步骤（每次运行唯一临时目录，不污染工作区）：
1. 装配：单库持久化 + 身份（含 SOUL 版本引用）+ 落盘任务注册表 + 恢复构件；
2. 执行前 1/2：子进程按步骤执行（每步心跳 + 成功即固化步骤标记与检查点）；
3. 注入中断：子进程 `SIGKILL` 自杀（等价 kill -9，退出码 -9），父进程作为内核
   监督者上报 `process_killed`；
4. 恢复续跑：从最近检查点重建上下文（身份 / SOUL 版本 / 任务快照 / 已完成步骤），
   沿用原 `task_id` 重新入队；
5. 幂等续跑：已确认步骤全部跳过（action 调用次数对比证明零重复），其余步骤执行；
6. 留证查询：中断-恢复时间线（各阶段时间戳、RTO、检查点时间戳序列与间隔、
   原因码与恢复状态、步骤去重比对）。

退出码 0 = 全部演示断言通过；非 0 = 存在失败项（输出差异）。
"""

import json
import os
import subprocess
import sys
import tempfile
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO_ROOT, "src")
sys.path.insert(0, SRC)

from evilswe.identity.catalog import AttributeCatalog  # noqa: E402
from evilswe.identity.registry import IdentityRegistry  # noqa: E402
from evilswe.identity.store import JsonFileStore  # noqa: E402
from evilswe.persistence.constants import CHECKPOINT_INTERVAL_SECONDS  # noqa: E402
from evilswe.persistence.manager import PersistenceManager  # noqa: E402
from evilswe.recovery.constants import (  # noqa: E402
    DETECTION_SCAN_INTERVAL_SECONDS,
    INTERRUPTION_PROCESS_KILLED,
    NFR009_VISIBLE_DELAY_SECONDS,
    RTO_BUDGET_SECONDS,
)
from evilswe.recovery.detector import InterruptionDetector  # noqa: E402
from evilswe.recovery.manager import RecoveryManager  # noqa: E402
from evilswe.recovery.steps import StepGuard  # noqa: E402
from evilswe.recovery.timeline import RecoveryTimeline  # noqa: E402
from evilswe.task.constants import STATUS_COMPLETED, STATUS_RUNNING  # noqa: E402
from evilswe.task.registry import TaskRegistry  # noqa: E402

IDENTITY_CONFIG = os.path.join(REPO_ROOT, "config", "identity-attributes.json")
TOTAL_STEPS = 4
KILL_AFTER_STEPS = 2
SHA_DEMO = "c" * 40

CHILD_PROGRAM = r"""
import json
import os
import signal
import sys

src, base_dir, task_id, kill_after, config_path = (
    sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5]
)
sys.path.insert(0, src)

from evilswe.identity.catalog import AttributeCatalog
from evilswe.identity.registry import IdentityRegistry
from evilswe.identity.store import JsonFileStore
from evilswe.persistence.manager import PersistenceManager
from evilswe.recovery.detector import InterruptionDetector
from evilswe.recovery.steps import StepGuard
from evilswe.recovery.timeline import RecoveryTimeline
from evilswe.task.registry import TaskRegistry

identity = IdentityRegistry(
    store=JsonFileStore(os.path.join(base_dir, "identity")),
    catalog=AttributeCatalog.load(config_path),
)
manager = PersistenceManager(base_dir)
registry = TaskRegistry(
    root=base_dir,
    store=manager.task_store(),
    identity_registry=identity,
    event_hook=manager.on_task_event,
    completion_validator=manager.validate_completion,
)
task = registry.get(task_id)
detector = InterruptionDetector(manager, task_registry=registry)
steps = StepGuard(manager, task_registry=registry, timeline=RecoveryTimeline(manager))
instance_id = "inst-" + str(os.getpid())

executed = []
for index in range(1, kill_after + 1):
    detector.record_heartbeat(task_id, instance_id=instance_id, worker_id=task.assignee)
    registry.report_status(
        task_id, task.assignee, status=None, progress={"step": index - 1},
        detail="executing step-%d" % index,
    )
    outcome = steps.run_step(task_id, "step-%d" % index, lambda index=index: index)
    executed.append("step-%d" % index)
    if not outcome["confirmed"]:
        print(json.dumps({"error": "step not confirmed"}), flush=True)
        sys.exit(3)

print(json.dumps({"instance_id": instance_id, "executed": executed}), flush=True)
# 等价于进程被 kill -9：不在任何收尾路径上退出
os.kill(os.getpid(), signal.SIGKILL)
"""


def build_stack(base_dir):
    identity = IdentityRegistry(
        store=JsonFileStore(os.path.join(base_dir, "identity")),
        catalog=AttributeCatalog.load(IDENTITY_CONFIG),
    )
    manager = PersistenceManager(base_dir)
    registry = TaskRegistry(
        root=base_dir,
        store=manager.task_store(),
        identity_registry=identity,
        event_hook=manager.on_task_event,
        completion_validator=manager.validate_completion,
    )
    return identity, manager, registry


def check(label, ok, detail=""):
    print(("  [OK] " if ok else "  [FAIL] ") + label + ((" " + detail) if detail else ""))
    return ok


def main():
    base_dir = tempfile.mkdtemp(prefix="evilswe-recovery-demo-")
    print("演示存储目录：%s" % base_dir)
    ok = True

    # ---- 1. 装配 ----
    print("\n[1/6] 装配：身份（含 SOUL 引用）+ 落盘任务 + 恢复构件")
    identity, manager, registry = build_stack(base_dir)
    worker = identity.create(
        attributes={
            "soul": {"ref": "soul://demo/recovery-worker", "version": 1},
            "department": "software",
            "role": "engineer",
            "level": "P5",
            "capability": ["python", "recovery"],
            "memory": {"namespace": "worker/recovery-demo"},
            "permission": ["repo:read", "repo:write"],
            "model": ["primary-model"],
        },
        label="中断恢复演示-Worker",
    )
    identity.transition(worker.worker_id, "started", actor="kernel", reason="demo_start")
    task = registry.create(title="AC-08 任务级恢复演示", project="proj-demo", initiator="pm-demo")
    registry.publish(task.task_id)
    registry.claim(task.task_id, worker.worker_id)
    print("  任务：%s；执行方：%s；SOUL 引用：%s"
          % (task.task_id, worker.worker_id, identity.get_soul_reference(worker.worker_id)))
    ok = check("任务进入 running", registry.get(task.task_id).status == STATUS_RUNNING) and ok

    # ---- 2. 子进程执行并注入中断 ----
    print("\n[2/6] 执行前 %d 步（每步心跳 + 步骤确认即写检查点），随后注入 kill -9"
          % KILL_AFTER_STEPS)
    started_at = time.time()
    completed = subprocess.run(
        [sys.executable, "-c", CHILD_PROGRAM, SRC, base_dir, task.task_id,
         str(KILL_AFTER_STEPS), IDENTITY_CONFIG],
        capture_output=True, text=True, timeout=120,
    )
    killed_at = time.time()
    ok = check("子进程被 SIGKILL 终止（退出码 -9）", completed.returncode == -9,
               "returncode=%s" % completed.returncode) and ok
    if completed.returncode != -9:
        print(completed.stderr[-2000:])
    child_report = json.loads(completed.stdout.strip().splitlines()[-1]) if completed.stdout.strip() else {}
    print("  子进程已确认步骤：%s；实例：%s"
          % (child_report.get("executed"), child_report.get("instance_id")))

    # ---- 3. 中断检测（监督者上报）----
    print("\n[3/6] 中断检测：内核监督者观察到进程被 kill，落中断事件与原因码")
    detector = InterruptionDetector(manager, task_registry=registry)
    interruption = detector.report_interruption(
        task.task_id, reason_code=INTERRUPTION_PROCESS_KILLED,
        instance_id=child_report.get("instance_id"),
    )
    payload = (interruption or (detector.latest_interruption(task.task_id) or {})).get("payload", {})
    print("  原因码=%s；中断时间=%.3f；检测时间=%.3f"
          % (payload.get("reason_code"), payload.get("interrupted_at") or 0.0,
             payload.get("detected_at") or 0.0))
    ok = check("中断原因码可查询（process_killed）",
               payload.get("reason_code") == INTERRUPTION_PROCESS_KILLED) and ok
    detection_delay = (payload.get("detected_at") or 0.0) - (payload.get("interrupted_at") or 0.0)
    ok = check("NFR-009 事件可见延迟 ≤%s s" % NFR009_VISIBLE_DELAY_SECONDS,
               0.0 <= detection_delay <= NFR009_VISIBLE_DELAY_SECONDS,
               "实测 %.3f s" % detection_delay) and ok

    # ---- 4. 恢复续跑（新实例，沿用原 task_id）----
    print("\n[4/6] 恢复续跑：重启后从最近检查点重建上下文并沿用原 task_id 入队")
    identity2, manager2, registry2 = build_stack(base_dir)
    recovery = RecoveryManager(manager2, task_registry=registry2, identity_registry=identity2)
    result = recovery.recover(task.task_id)
    print("  恢复结果：status=%s；检查点=%s；已完成步骤=%d 个"
          % (result.get("status"), result.get("checkpoint_id"),
             len((result.get("context") or {}).get("completed_steps") or [])))
    if result.get("recovered"):
        context = result["context"]
        print("  恢复上下文：task_id=%s；身份=%s（%s/%s）；SOUL 引用=%s"
              % (context["task_id"], context["identity"]["worker_id"],
                 context["identity"]["department"], context["identity"]["level"],
                 context["soul_reference"]))
        print("  任务快照：状态=%s；进度=%s；产物引用=%d 条"
              % (context["task"]["status"], context["task"].get("progress"),
                 len(context["artifact_refs"])))
    ok = check("恢复成功且沿用原 task_id", bool(result.get("recovered"))
               and result.get("task_id") == task.task_id) and ok
    ok = check("续跑后任务回到 running（未生成新任务）",
               registry2.get(task.task_id).status == STATUS_RUNNING
               and len(registry2.list_task_ids()) == 1) and ok

    # ---- 5. 幂等续跑（零重复）----
    print("\n[5/6] 幂等续跑：已确认步骤跳过，其余步骤执行（去重比对）")
    timeline = RecoveryTimeline(manager2)
    steps = StepGuard(manager2, task_registry=registry2, timeline=timeline)
    calls = []

    def action_for(step_id):
        def action():
            calls.append(step_id)
            return step_id

        return action

    skipped = []
    for index in range(1, TOTAL_STEPS + 1):
        step_id = "step-%d" % index
        outcome = steps.run_step(task.task_id, step_id, action_for(step_id))
        if outcome["skipped"]:
            skipped.append(step_id)
        print("  %s：%s" % (step_id, "已确认 → 跳过（不重复执行）"
                           if outcome["skipped"] else "未确认 → 执行并立即固化检查点"))
    duplicates = steps.duplicate_executions(task.task_id)
    ok = check("已确认步骤全部跳过（%d 个）" % len(skipped),
               skipped == ["step-%d" % i for i in range(1, KILL_AFTER_STEPS + 1)]) and ok
    ok = check("action 只对未确认步骤执行（调用 %d 次）" % len(calls),
               calls == ["step-%d" % i for i in range(KILL_AFTER_STEPS + 1, TOTAL_STEPS + 1)]) and ok
    ok = check("已确认步骤重复计数 = 0", duplicates == 0, "实测 %d" % duplicates) and ok

    done = registry2.complete(
        task.task_id, worker_id=worker.worker_id,
        artifact_refs=[{"git_sha": SHA_DEMO, "doc_version": "v1.0"}],
    )
    ok = check("恢复后可正常完成（状态 completed）", done.status == STATUS_COMPLETED) and ok
    again = recovery.recover(task.task_id)
    ok = check("终态任务不重复恢复", (not again["recovered"]) and again.get("reason") == "terminal_state") and ok

    # ---- 6. 留证查询 ----
    print("\n[6/6] 留证查询：中断-恢复时间线 + 检查点序列 + RTO")
    report = timeline.timeline(task.task_id)
    episode = (report.get("episodes") or [{}])[0]
    print("  episode#1：原因码=%s；中断=%.3f；检测=%.3f（延迟 %.3f s）；"
          "恢复开始=%.3f；首个确认步骤=%.3f；RTO=%.3f s；状态=%s"
          % (episode.get("interruption_reason_code"), episode.get("interrupted_at") or 0.0,
             episode.get("detected_at") or 0.0, episode.get("detection_delay_seconds") or 0.0,
             episode.get("recovery_started_at") or 0.0, episode.get("first_step_at") or 0.0,
             episode.get("rto_seconds") or 0.0, episode.get("recovery_status")))
    print("  检查点时间戳序列：%s" % [round(item, 3) for item in report["checkpoint_timestamps"]])
    print("  检查点间隔：%s（上限 %s s）"
          % ([round(item, 3) for item in report["checkpoint_intervals"]],
             CHECKPOINT_INTERVAL_SECONDS))
    print("  事件序列：%s" % report["event_kinds"])
    ok = check("时间线含中断→恢复开始→步骤跳过→恢复完成",
               {"interruption_detected", "recovery_started", "step_skipped",
                "recovery_completed"}.issubset(set(report["event_kinds"]))) and ok
    ok = check("恢复状态 = recovered", report["recovery_status"] == "recovered") and ok
    ok = check("RTO ≤ %s s（NFR-001）" % RTO_BUDGET_SECONDS,
               (episode.get("rto_seconds") or 0.0) <= RTO_BUDGET_SECONDS,
               "实测 %.3f s" % (episode.get("rto_seconds") or 0.0)) and ok
    ok = check("检查点间隔 ≤%s s" % CHECKPOINT_INTERVAL_SECONDS,
               report["max_checkpoint_gap"] <= CHECKPOINT_INTERVAL_SECONDS,
               "实测 %.3f s" % report["max_checkpoint_gap"]) and ok
    ok = check("检测扫描周期 ≤%s s（NFR-009）" % NFR009_VISIBLE_DELAY_SECONDS,
               DETECTION_SCAN_INTERVAL_SECONDS <= NFR009_VISIBLE_DELAY_SECONDS) and ok

    print("\n  AC-08（任务级）留证摘要：")
    print("  %s" % json.dumps({
        "task_id": task.task_id,
        "interruption_reason_code": episode.get("interruption_reason_code"),
        "interrupted_at": episode.get("interrupted_at"),
        "detected_at": episode.get("detected_at"),
        "recovery_started_at": episode.get("recovery_started_at"),
        "first_step_at": episode.get("first_step_at"),
        "rto_seconds": episode.get("rto_seconds"),
        "skipped_confirmed_steps": skipped,
        "executed_steps": calls,
        "duplicate_step_executions": duplicates,
        "checkpoint_timestamps": report["checkpoint_timestamps"],
        "final_status": registry2.get(task.task_id).status,
        "wall_clock_seconds": round(killed_at - started_at, 3),
    }, ensure_ascii=False, indent=2))

    print("\n演示结果：%s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())