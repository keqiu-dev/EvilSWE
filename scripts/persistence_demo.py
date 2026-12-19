#!/usr/bin/env python3
"""M1 出口判据 ② 落库部分演示：落库查询 / 间隔检查点 / 重启恢复 / 产物绑定。

演示步骤（每次运行唯一临时目录，不污染工作区）：
1. 持久化装配：单库多命名空间 + TaskRegistry 钩子 + 完成态产物绑定门禁；
2. 落库：任务创建/发布/认领、产物记录（git sha + 文档版本）、工作记录；
3. 检查点：模拟时钟按 NFR-001 间隔（≤60 s）写检查点，输出时间戳序列与间隔；
4. 重启恢复：新实例读取最近检查点与已完成步骤，比对状态与产物零丢失；
5. 完成态门禁：未绑定产物阻断完成，绑定后允许完成；游离产物计数 0。

退出码 0 = 全部演示通过；非 0 = 存在失败项（输出差异）。
"""

import os
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

from evilswe.identity.catalog import AttributeCatalog  # noqa: E402
from evilswe.identity.registry import IdentityRegistry  # noqa: E402
from evilswe.identity.store import JsonFileStore  # noqa: E402
from evilswe.persistence.constants import CHECKPOINT_INTERVAL_SECONDS  # noqa: E402
from evilswe.persistence.manager import PersistenceManager  # noqa: E402
from evilswe.task.errors import (  # noqa: E402
    REASON_ARTIFACT_UNBOUND,
    TaskError,
)
from evilswe.task.registry import TaskRegistry  # noqa: E402

IDENTITY_CONFIG = os.path.join(REPO_ROOT, "config", "identity-attributes.json")
SHA_DEMO = "d" * 40
SHA_DOC = "e" * 40


def make_registry(manager, identity):
    return TaskRegistry.bootstrap(
        root=manager.root,
        store=manager.task_store(),
        identity_registry=identity,
        event_hook=manager.on_task_event,
        completion_validator=manager.validate_completion,
    )


def main():
    base_dir = tempfile.mkdtemp(prefix="evilswe-persistence-demo-")
    print("演示存储目录：%s" % base_dir)
    ok = True

    clock = [0.0]
    manager = PersistenceManager(base_dir, now_fn=lambda: clock[0])
    identity = IdentityRegistry(
        store=JsonFileStore(os.path.join(base_dir, "identity")),
        catalog=AttributeCatalog.load(IDENTITY_CONFIG),
    )
    worker = identity.create(
        attributes={
            "soul": {"ref": "soul://demo/worker", "version": 1},
            "department": "software",
            "role": "engineer",
            "level": "P5",
            "capability": ["python", "persistence"],
            "memory": {"namespace": "worker/persistence-demo"},
            "permission": ["repo:read", "repo:write"],
            "model": ["primary-model"],
        },
        label="持久化演示-Worker",
    )
    worker_id = worker.worker_id
    identity.transition(worker_id, "started")
    registry = make_registry(manager, identity)

    # ---- 1. 任务状态与产物落库 ----
    print("\n[场景 1] 任务状态与产物落库")
    task = registry.create(
        title="持久化演示任务", project="proj-demo", initiator="pm-demo"
    )
    registry.publish(task.task_id)
    registry.claim(task.task_id, worker_id)
    artifact_code = manager.record_artifact(
        task.task_id, "src/evilswe/persistence/manager.py", "code",
        SHA_DEMO, "v1.0",
    )
    artifact_doc = manager.record_artifact(
        task.task_id, "docs/issue-16/spec.md", "doc", SHA_DOC, "v1.0",
    )
    registry.report_status(
        task.task_id,
        worker_id,
        status="running",
        progress={"step": 1},
        artifact_refs=[
            {"git_sha": SHA_DEMO, "doc_version": "v1.0"},
        ],
        detail="任务执行中落库",
    )
    print("  任务：%s 状态=%s 产物引用=%d 条"
          % (task.task_id, registry.get(task.task_id).status,
             len(registry.get(task.task_id).artifact_refs)))
    print("  产物记录：%s(%s) / %s(%s)"
          % (artifact_code["artifact_id"], artifact_code["git_sha"][:7],
             artifact_doc["artifact_id"], artifact_doc["doc_version"]))
    records = manager.work_records.list(task.task_id)
    print("  工作记录：%d 条（含状态迁移）" % len(records))
    if not any(item["kind"] == "transition" for item in records):
        print("[FAIL] 工作记录缺少状态迁移事件")
        ok = False

    # ---- 2. 检查点间隔（NFR-001） ----
    print("\n[场景 2] 检查点按固定间隔写入（NFR-001：≤%d s）"
          % CHECKPOINT_INTERVAL_SECONDS)
    manager.mark_step(task.task_id, "step-1")
    for now in (30.0, 60.0, 90.0, 120.0):
        clock[0] = now
        manager.tick()
    checkpoints = manager.list_checkpoints(task.task_id)
    timestamps = [cp["timestamp"] for cp in checkpoints]
    gaps = [
        timestamps[i] - timestamps[i - 1]
        for i in range(1, len(timestamps))
    ]
    print("  检查点序列（seq/timestamp/interval_seconds）：")
    for cp in checkpoints:
        print("    seq=%d at=%s interval=%s steps=%s"
              % (cp["seq"], cp["at"], cp["interval_seconds"],
                 cp["completed_steps"]))
    print("  时间戳序列：%s；间隔：%s" % (timestamps, gaps))
    if not timestamps or any(gap > CHECKPOINT_INTERVAL_SECONDS for gap in gaps):
        print("[FAIL] 检查点间隔超过 NFR-001 基线")
        ok = False

    # ---- 3. 重启恢复 ----
    print("\n[场景 3] 重启恢复：新实例读取最近检查点与已完成步骤")
    before_seq = checkpoints[-1]["seq"]
    before_artifacts = sorted(item["artifact_id"] for item in manager.artifacts.list())
    restarted_manager = PersistenceManager(base_dir)
    recovered = restarted_manager.recover(task.task_id)
    restarted_registry = make_registry(restarted_manager, identity)
    if recovered is None:
        print("[FAIL] 重启后未读取到检查点")
        return 1
    reloaded = restarted_registry.get(task.task_id)
    print("  最近检查点：seq=%d status=%s progress=%s"
          % (recovered["seq"], recovered["task"]["status"],
             recovered["task"]["progress"]))
    print("  已完成步骤标记：%s" % recovered["completed_steps"])
    if recovered["seq"] != before_seq or reloaded.status != "running":
        print("[FAIL] 恢复状态与最近检查点不一致")
        ok = False
    if "step-1" not in recovered["completed_steps"]:
        print("[FAIL] 已完成步骤标记不完整")
        ok = False
    if restarted_manager.checkpoints.completed_steps(task.task_id) != recovered["completed_steps"]:
        print("[FAIL] 恢复后步骤标记未回灌检查点管理器")
        ok = False
    after_artifacts = sorted(
        item["artifact_id"] for item in restarted_manager.artifacts.list()
    )
    lost = sorted(set(before_artifacts) - set(after_artifacts))
    loss_rate = len(lost) / float(len(before_artifacts)) if before_artifacts else 0.0
    scan = restarted_manager.artifacts.scan()
    print("  产物总数=%d 已绑定=%d 游离=%d 丢失率=%.3f"
          % (scan["total"], scan["bound"], scan["orphan_count"], loss_rate))
    if loss_rate != 0.0 or scan["orphan_count"] != 0:
        print("[FAIL] 产物丢失或存在游离产物")
        ok = False

    # ---- 4. 完成态产物绑定门禁 ----
    print("\n[场景 4] 完成态门禁：未绑定产物阻断完成")
    try:
        restarted_registry.complete(
            task.task_id,
            worker_id=worker_id,
            artifact_refs=[{"name": "无绑定产物"}],
        )
        print("[FAIL] 未绑定产物未被门禁阻断")
        ok = False
    except TaskError as exc:
        if exc.reason != REASON_ARTIFACT_UNBOUND:
            print("[FAIL] 门禁原因码异常：%s" % exc.reason)
            ok = False
        else:
            print("  已阻断：reason=%s；当前状态=%s"
                  % (exc.reason, restarted_registry.get(task.task_id).status))
    done = restarted_registry.complete(
        task.task_id,
        worker_id=worker_id,
        artifact_refs=[{"git_sha": SHA_DEMO, "doc_version": "v1.0"}],
    )
    print("  绑定产物后完成：状态=%s 产物引用=%d 条"
          % (done.status, len(done.artifact_refs)))
    if done.status != "completed":
        print("[FAIL] 绑定产物后未能完成")
        ok = False

    print("\n演示结果：%s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())