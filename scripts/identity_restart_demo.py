#!/usr/bin/env python3
"""M1 出口判据 ① 身份部分演示：一个 Worker 身份跨运行实例完整读回十项属性。

演示步骤（每次运行唯一临时目录，不污染工作区）：
1. 实例 A（进程 1 语义）：创建 Worker，落盘十项属性；
2. 跑通完整六态生命周期（创建→启动→暂停→恢复→退出→回收）；
3. 实例 B（新注册表 + 新 store 实例）：按身份 ID 读回十项属性并逐项比对；
4. 子进程（真正独立解释器）：再次读回并比对，作为「跨实例」证据；
5. 属性修改（调岗 / 晋升）前后记录内核 pid 与 uptime，证明变更不触发内核重启（NFR-005）。

退出码 0 = 全部比对通过；非 0 = 存在不一致（输出差异）。
"""

import json
import os
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

from evilswe.identity.catalog import BASELINE_ATTRIBUTES, AttributeCatalog  # noqa: E402
from evilswe.identity.registry import IdentityRegistry  # noqa: E402
from evilswe.identity.store import JsonFileStore  # noqa: E402

CHILD_READER = """
import json, sys
sys.path.insert(0, sys.argv[1])
from evilswe.identity.catalog import AttributeCatalog
from evilswe.identity.registry import IdentityRegistry
from evilswe.identity.store import JsonFileStore

registry = IdentityRegistry(
    store=JsonFileStore(sys.argv[2]), catalog=AttributeCatalog.load(sys.argv[3])
)
profile = registry.get(sys.argv[4])
print(json.dumps({"pid": __import__("os").getpid(), "attributes": profile.attributes,
                  "status": profile.status}, ensure_ascii=False, sort_keys=True))
"""


def new_registry(base_dir):
    return IdentityRegistry(
        store=JsonFileStore(base_dir),
        catalog=AttributeCatalog.load(os.path.join(REPO_ROOT, "config", "identity-attributes.json")),
    )


def compare_attributes(label, expected, actual):
    mismatched = [
        name for name in BASELINE_ATTRIBUTES
        if json.dumps(expected.get(name), sort_keys=True)
        != json.dumps(actual.get(name), sort_keys=True)
    ]
    if mismatched:
        print("[FAIL] %s：属性不一致 %s" % (label, ",".join(mismatched)))
        for name in mismatched:
            print("   期望 %s = %s" % (name, expected.get(name)))
            print("   实际 %s = %s" % (name, actual.get(name)))
        return False
    print("[OK] %s：十项属性逐项一致（%d 项）" % (label, len(BASELINE_ATTRIBUTES)))
    return True


def main():
    base_dir = tempfile.mkdtemp(prefix="evilswe-identity-demo-")
    print("演示存储目录：%s" % base_dir)
    ok = True

    # ---- 1. 实例 A：创建身份 ----
    kernel_a = new_registry(base_dir)
    print("[INFO] 实例 A pid=%d uptime=%.3fs" % (kernel_a.kernel_pid, kernel_a.uptime_seconds()))
    worker = kernel_a.create(
        attributes={
            "soul": {"ref": "soul://default/engineer", "version": 1},
            "department": "software",
            "role": "engineer",
            "level": "P5",
            "capability": ["python", "code-review"],
            "memory": {"namespace": "worker/demo"},
            "permission": ["repo:read", "repo:write"],
            "model": ["primary-model", "fallback-model"],
        },
        label="演示-Worker",
    )
    print("[INFO] 已创建身份 %s（status=%s）" % (worker.worker_id, worker.status))
    created_attributes = json.loads(json.dumps(worker.attributes))

    # ---- 2. 完整六态生命周期 ----
    path = ["started", "paused", "resumed", "exited", "reclaimed"]
    for target in path:
        kernel_a.transition(worker.worker_id, target, actor="demo", reason="M1 判据 ① 全路径演示")
    profile = kernel_a.get(worker.worker_id)
    observed = [entry["to"] for entry in profile.transitions]
    expected_path = ["created"] + path
    if observed == expected_path and profile.status == "reclaimed":
        print("[OK] 六态生命周期全路径：%s" % " → ".join(observed))
    else:
        print("[FAIL] 生命周期路径不符：%s（期望 %s）" % (observed, expected_path))
        ok = False

    # ---- 3. 实例 B：新注册表实例读回 ----
    kernel_b = new_registry(base_dir)
    print("[INFO] 实例 B pid=%d（与实例 A 同一进程，模拟重载）" % kernel_b.kernel_pid)
    reloaded = kernel_b.get(worker.worker_id)
    ok = compare_attributes("实例 B 读回身份档案", created_attributes, reloaded.attributes) and ok
    if reloaded.status == "reclaimed":
        print("[OK] 实例 B 读回生命周期状态：%s" % reloaded.status)
    else:
        print("[FAIL] 实例 B 读回生命周期状态异常：%s" % reloaded.status)
        ok = False

    # ---- 4. 子进程（独立解释器）读回 ----
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD_READER,
            os.path.join(REPO_ROOT, "src"),
            base_dir,
            os.path.join(REPO_ROOT, "config", "identity-attributes.json"),
            worker.worker_id,
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if completed.returncode != 0:
        print("[FAIL] 子进程读取失败：%s" % completed.stderr.strip())
        ok = False
    else:
        child = json.loads(completed.stdout)
        print("[INFO] 子进程 pid=%d（独立运行实例）" % child["pid"])
        ok = compare_attributes("子进程跨实例读回", created_attributes, child["attributes"]) and ok

    # ---- 5. 属性修改不触发内核重启（NFR-005） ----
    pid_before = kernel_a.kernel_pid
    started_before = kernel_a.kernel_started_at
    uptime_before = kernel_a.uptime_seconds()
    kernel_a.update_attributes(worker.worker_id, {"department": "architecture"}, actor="hr")
    kernel_a.update_attributes(worker.worker_id, {"level": "P6"}, actor="hr")
    uptime_after = kernel_a.uptime_seconds()
    pid_after = kernel_a.kernel_pid
    started_after = kernel_a.kernel_started_at

    if pid_before == pid_after and started_before == started_after and uptime_after >= uptime_before:
        print(
            "[OK] NFR-005：身份变更未触发内核重启（pid=%d 不变，started_at=%s 不变，"
            "uptime %.3fs → %.3fs 连续）" % (pid_after, started_after, uptime_before, uptime_after)
        )
    else:
        print(
            "[FAIL] NFR-005：内核身份发生变化 pid %d→%d，started_at %s→%s"
            % (pid_before, pid_after, started_before, started_after)
        )
        ok = False

    changed = new_registry(base_dir).get(worker.worker_id)
    if changed.attributes["department"] == "architecture" and changed.attributes["level"] == "P6":
        print("[OK] 调岗/晋升变更已落盘（department=%s, level=%s）"
              % (changed.attributes["department"], changed.attributes["level"]))
    else:
        print("[FAIL] 属性变更未正确落盘")
        ok = False

    print("\n演示结论：%s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())