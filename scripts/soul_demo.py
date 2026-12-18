#!/usr/bin/env python3
"""M1 出口判据 ① SOUL 部分 + M2 出口判据 ⑤ 构件级演示：SOUL 加载、工作步、修订与热更新。

演示步骤（每次运行唯一临时目录，不污染工作区）：
1. 微核装配：IdentityRegistry + SoulRegistry（同一内核进程语义）；
2. 创建 Worker 身份并安装首版 SOUL（八要素完整，字段核对表逐项输出）；
3. 任务步循环 5 步：每步按当前 SOUL 职责声明执行（任务状态连续记录），
   步间隙热加载（load_current，不重启）；
4. 第 3 步进行中发生修订（revise → v2，携带修订原因/修订人/git sha），
   循环继续、pid 与 kernel_started_at 不变、uptime 单调连续（NFR-005）；
5. 版本链追溯：history() 升序输出 ≥2 版本及修订元数据（NFR-006）；
6. 负向证据：直接写旧版本号被拒绝（anonymous_overwrite）。

退出码 0 = 全部演示通过；非 0 = 存在失败项（输出差异）。
"""

import json
import os
import sys
import tempfile
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "src"))

from evilswe.identity.catalog import AttributeCatalog  # noqa: E402
from evilswe.identity.registry import IdentityRegistry  # noqa: E402
from evilswe.identity.store import JsonFileStore  # noqa: E402
from evilswe.soul.catalog import BASELINE_SOUL_FIELDS, SoulFieldCatalog  # noqa: E402
from evilswe.soul.errors import SoulError  # noqa: E402
from evilswe.soul.registry import SoulRegistry  # noqa: E402
from evilswe.soul.store import SoulFileStore  # noqa: E402

IDENTITY_CONFIG = os.path.join(REPO_ROOT, "config", "identity-attributes.json")
SOUL_FIELDS_CONFIG = os.path.join(REPO_ROOT, "config", "soul-fields.json")

HEADER_V1 = {
    "who_am_i": "软件开发部门平台组的一名持久 Worker",
    "professional_capabilities": "Python 标准库、JSON 持久化、状态机与版本链设计",
    "job_responsibilities": "维护 Worker 身份与生命周期构件",
    "accountable_outcomes": "身份构件交付：档案/状态机/持久化路径全绿",
    "work_standards": "所有变更经原子写落盘；迁移必带原因码",
    "completion_criteria": "单测全绿且跨实例演示退出码 0",
    "help_channels": "架构设计部门（设计口径）、平台组负责人（实现阻塞）",
    "escalation_items": "属性目录基线变更需所有者决策",
}

HEADER_V2_UPDATES = {
    "job_responsibilities": "维护 SOUL 表达与版本演进构件（v2：岗位调整后职责）",
    "accountable_outcomes": "SOUL 构件交付：安装/加载/修订/热更新路径全绿",
}

BODY_V1 = "岗位职责叙述（v1）：按初级职责维护身份构件。"
BODY_V2 = "岗位职责叙述（v2）：接管 SOUL 构件，保障修订可追溯与热更新。"


def bootstrap(root):
    identity = IdentityRegistry(
        store=JsonFileStore(os.path.join(root, "identity")),
        catalog=AttributeCatalog.load(IDENTITY_CONFIG),
    )
    soul = SoulRegistry(
        store=SoulFileStore(os.path.join(root, "soul")),
        catalog=SoulFieldCatalog.load(SOUL_FIELDS_CONFIG),
        identity_registry=identity,
    )
    return identity, soul


def main():
    base_dir = tempfile.mkdtemp(prefix="evilswe-soul-demo-")
    print("演示存储目录：%s" % base_dir)
    ok = True

    # ---- 1. 微核装配 + 身份创建 ----
    identity, soul = bootstrap(base_dir)
    print("[INFO] 微核装配：kernel pid=%d started_at=%s uptime=%.3fs"
          % (soul.kernel_pid, soul.kernel_started_at, soul.uptime_seconds()))
    worker = identity.create(
        attributes={
            # 占位指针（结构自洽即可）：安装首版后由 SOUL 构件同步为真实指针
            "soul": {"ref": "soul://pending", "version": 1},
            "department": "software",
            "role": "engineer",
            "level": "P5",
            "capability": ["python", "json-persistence"],
            "memory": {"namespace": "worker/soul-demo"},
            "permission": ["repo:read"],
            "model": ["primary-model"],
        },
        label="SOUL-演示-Worker",
    )
    print("[INFO] 已创建身份 %s（status=%s）" % (worker.worker_id, worker.status))
    # 身份创建时 soul 指针可为占位：安装首版后由 SOUL 构件同步为真实指针
    soul.install(
        worker.worker_id,
        header=HEADER_V1,
        body=BODY_V1,
        revision_by="org-admin",
        git_sha=None,  # 走解析链：显式参数 > 环境变量 > git rev-parse HEAD
    )

    # ---- 2. 启动加载 + 八要素字段核对表（验收项 1） ----
    current = soul.load_current(worker.worker_id)
    reference = identity.get_soul_reference(worker.worker_id)
    print("[INFO] 启动加载当前版本：ref=%s version=%d（身份 API 引用一致：%s）"
          % (current.ref, current.version, reference == {"ref": current.ref, "version": current.version}))
    field_table = []
    for field in BASELINE_SOUL_FIELDS:
        value = current.header.get(field)
        present = isinstance(value, str) and bool(value.strip())
        field_table.append((field, present))
        print("       %-28s %s" % (field, "OK" if present else "MISSING"))
    if all(present for _, present in field_table):
        print("[OK] 八要素字段完整（%d/%d，SRS §4.3）" % (len(field_table), len(field_table)))
    else:
        print("[FAIL] 八要素字段缺失")
        ok = False

    # ---- 3. 任务步循环：修订落盘 + 步间隙热加载（NFR-005，验收项 3、5） ----
    pid_before = soul.kernel_pid
    started_before = soul.kernel_started_at
    uptime_before = soul.uptime_seconds()

    task_log = []
    loaded_versions = []
    for step in range(1, 6):
        task_log.append({"step": step, "phase": "running", "soul_version": current.version})
        if step == 3:
            # 运行中的外部修订（模拟「仅替换 SOUL」）：进程不重启、循环不中断
            revised = soul.revise(
                worker.worker_id,
                header=HEADER_V2_UPDATES,
                body=BODY_V2,
                revision_reason="岗位调整：由身份构件转岗 SOUL 构件（热更新演练）",
                revision_by="hr-bot",
            )
            task_log.append({"step": step, "phase": "revision-applied", "soul_version": revised.version})
            print("[INFO] 第 %d 步进行中修订落盘：v1 → v%d（reason/by/git_sha 见版本链）"
                  % (step, revised.version))
        current = soul.load_current(worker.worker_id)  # 任务步间隙热加载
        loaded_versions.append(current.version)
        task_log.append({"step": step, "phase": "done", "soul_version": current.version})
        time.sleep(0.01)

    pid_after = soul.kernel_pid
    started_after = soul.kernel_started_at
    uptime_after = soul.uptime_seconds()

    if pid_before == pid_after and started_before == started_after and uptime_after >= uptime_before:
        print("[OK] NFR-005：仅替换 SOUL 未触发微核重启（pid=%d 不变、started_at 不变、"
              "uptime %.3fs → %.3fs 单调连续）" % (pid_after, uptime_before, uptime_after))
    else:
        print("[FAIL] NFR-005：微核进程身份发生变化 pid %d→%d" % (pid_before, pid_after))
        ok = False

    running_steps = [e["step"] for e in task_log if e["phase"] == "running"]
    done_steps = [e["step"] for e in task_log if e["phase"] == "done"]
    if running_steps == list(range(1, 6)) and done_steps == list(range(1, 6)):
        print("[OK] 任务不中断：5 个任务步全部连续完成（running/done 状态记录连续）")
    else:
        print("[FAIL] 任务步中断：running=%s done=%s" % (running_steps, done_steps))
        ok = False
    if loaded_versions == [1, 1, 2, 2, 2]:
        print("[OK] 热更新生效：步间隙加载序列 %s（第 3 步修订后间隙切到 v2）" % loaded_versions)
    else:
        print("[FAIL] 热更新序列异常：%s" % loaded_versions)
        ok = False

    # ---- 4. 版本链追溯（验收项 2） ----
    history = soul.history(worker.worker_id)
    print("[INFO] 版本链（%d 个版本，升序）：" % len(history))
    for doc in history:
        print("       v%-2d by=%-10s reason=%s" % (doc.version, doc.revision_by, doc.revision_reason))
        print("       git_sha=%s created_at=%s" % (doc.git_sha, doc.created_at))
    if len(history) >= 2 and all(
        doc.revision_reason.strip() and doc.revision_by.strip() and doc.git_sha.strip()
        for doc in history
    ):
        print("[OK] 修订产生新版本且历史可查（≥2 版本，含修订原因/修订人/git sha，NFR-006）")
    else:
        print("[FAIL] 版本链追溯不完整")
        ok = False
    if history[0].body == BODY_V1 and history[0].header["job_responsibilities"] == HEADER_V1["job_responsibilities"]:
        print("[OK] 历史版本内容未被修订改写（v1 原样保留）")
    else:
        print("[FAIL] 历史版本内容被改写")
        ok = False

    # ---- 5. 负向证据：匿名覆盖历史版本被拒绝（验收项 4） ----
    victim = history[-1].to_dict()
    victim["version"] = 1
    victim["body"] = "被篡改的历史"
    try:
        soul.store.save_version(victim)
        print("[FAIL] 匿名覆盖未被拒绝（负向用例失效）")
        ok = False
    except SoulError as exc:
        if exc.reason == "anonymous_overwrite":
            print("[OK] 匿名覆盖历史版本被拒绝（reason=%s，NFR-006 负向用例）" % exc.reason)
        else:
            print("[FAIL] 拒绝原因异常：%s" % exc.reason)
            ok = False

    # ---- 6. 恢复路径：新注册表实例（同一存储）读回当前版本 ----
    _, recovered = bootstrap(base_dir)
    doc = recovered.load_current(worker.worker_id)
    if doc.version == 2 and doc.header["job_responsibilities"] == HEADER_V2_UPDATES["job_responsibilities"]:
        print("[OK] 恢复路径：新注册表实例按指针读回当前版本（v2）")
    else:
        print("[FAIL] 恢复路径读回异常：v%s" % doc.version)
        ok = False

    print("\n任务状态连续记录：%s" % json.dumps(task_log, ensure_ascii=False))
    print("演示结论：%s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
