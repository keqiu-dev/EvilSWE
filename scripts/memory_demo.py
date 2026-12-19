#!/usr/bin/env python3
"""五层持久化记忆演示（Issue #24 / M2 出口判据 ③）。

不改任何微核代码，仅用 `config/memory-model.json` + memory 构件公开 API 完成：

1. 五层记忆各完成一次写入与召回（个人/小组/部门/项目/组织），打印写入→召回日志；
2. 四类写入通道：`WorkRecordLog` 工作记录、黑板决策/知识/结果、工程产物、组织经验登记；
3. 分层召回合并 top-20 与时延统计（1 万条量级，nfr-baseline §4 ≤1.5 s）；
4. 冲突识别：召回结果与当前已确认设计（doc_version）比对并标记提示；
5. 失效管理：过期/被取代条目标记失效、保留可追溯、默认召回排除；
6. 微核零改动校验（NFR-004）。

运行：`python3 scripts/memory_demo.py`（仓库根目录，退出码 0 即通过）。
"""

import json
import math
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
from evilswe.memory import (  # noqa: E402
    LAYERS,
    MemoryCatalog,
    MemoryManager,
    MemoryStore,
)
from evilswe.memory.model import validate_entry  # noqa: E402
from evilswe.organization.baseline import (  # noqa: E402
    BaselineUnavailable,
    require_baseline_ref,
)
from evilswe.persistence import (  # noqa: E402
    ArtifactCatalog,
    JsonPersistenceStore,
    WorkRecordLog,
)

MEMORY_CONFIG = os.path.join(ROOT, "config", "memory-model.json")
BLACKBOARD_CONFIG = os.path.join(ROOT, "config", "blackboard-model.json")

DEMO_GIT_SHA = "a" * 40
DESIGN_DOC_VERSION = "v1.4"
WORKER = "wkr_" + "a" * 32
TOTAL_ENTRIES = 10000
SAMPLES = 40
ALLOWED_PREFIXES = (
    "src/evilswe/organization/",
    "src/evilswe/blackboard/",
    "src/evilswe/memory/",
)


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
    kernel = [p for p in changed if not any(p.startswith(x) for x in ALLOWED_PREFIXES)]
    return "clean(base=%s)" % ref[:7] if not kernel else "dirty:%s" % ",".join(kernel)


def recall_context():
    return {
        "worker_id": WORKER,
        "groups": ["grp_platform"],
        "department": "dept_software",
        "project": "proj-1",
    }


def run():
    clock = Clock()
    root = tempfile.mkdtemp(prefix="evilswe-memory-demo-")
    catalog = MemoryCatalog.load(MEMORY_CONFIG)
    store = MemoryStore(root, catalog=catalog)
    manager = MemoryManager(
        store=store,
        catalog=catalog,
        now_fn=clock,
        git_sha=lambda: DEMO_GIT_SHA,
        default_doc_version=DESIGN_DOC_VERSION,
    )

    print("== 0. 配置与库形态 ==")
    print("  配置：%s（top_k=%d，P95 预算=%.0f ms）"
          % (os.path.relpath(MEMORY_CONFIG, ROOT), catalog.top_k, catalog.p95_budget_ms))
    print("  五层命名空间：%s" % ", ".join(catalog.namespace_for(layer) for layer in LAYERS))

    print("\n== 1. 四类写入通道（既有构件公共 API，零改核） ==")
    persistence = JsonPersistenceStore(root)
    work_record = WorkRecordLog(persistence, now_fn=clock).record(
        "tsk_09", "transition", payload={"to": "running", "note": "五层记忆切片开工"}
    )
    personal = manager.settle_from_work_record(
        work_record, WORKER, topics=["记忆分层"], content="先落检查点再开工：原子写 + 可恢复"
    )
    print("  个人记忆 ← WorkRecordLog %s → %s（层=%s，scope=%s）"
          % (work_record["record_id"], personal["entry_id"], personal["layer"], personal["scope"]))
    clock.advance(1)

    blackboard = BlackboardManager(BlackboardStore(os.path.join(root, "blackboard")),
                                   BlackboardCatalog.load(BLACKBOARD_CONFIG), clock=clock)
    blackboard.create_department_space("dept_software", "软件开发部门", members=[WORKER])
    blackboard.create_department_space("grp_platform", "平台组", members=[WORKER],
                                       space_kind="group")
    decision = blackboard.record_decision(
        "space_dept_software", WORKER, "五层记忆采用单库多命名空间（ADR-0004 方案 A）",
        doc_version=DESIGN_DOC_VERSION, git_sha=DEMO_GIT_SHA,
    )
    department = manager.settle_from_blackboard_message(
        decision, blackboard.get_space("space_dept_software"), topics=["记忆分层"]
    )
    print("  部门记忆 ← 黑板 decision_record %s → %s（层=%s，绑定 doc_version=%s）"
          % (decision["message_id"], department["entry_id"], department["layer"],
             department["binding"]["doc_version"]))
    clock.advance(1)

    knowledge = blackboard.share_knowledge(
        "space_grp_platform", WORKER, "原子写口径", "tmp + fsync + os.replace，失败不留半写记录"
    )
    group = manager.settle_from_blackboard_message(
        knowledge, blackboard.get_space("space_grp_platform"), topics=["原子写"]
    )
    print("  小组记忆 ← 黑板 knowledge_share %s → %s（层=%s，scope=%s）"
          % (knowledge["message_id"], group["entry_id"], group["layer"], group["scope"]))
    clock.advance(1)

    result_message = blackboard.publish_result(
        "space_grp_platform", WORKER, "tsk_09", ["art_" + "b" * 32]
    )
    group_result = manager.settle_from_blackboard_message(
        result_message, blackboard.get_space("space_grp_platform"), topics=["协作成果"]
    )
    print("  小组记忆 ← 黑板 result_publication %s → %s（层=%s）"
          % (result_message["message_id"], group_result["entry_id"], group_result["layer"]))
    clock.advance(1)

    artifacts = ArtifactCatalog(persistence, now_fn=clock)
    artifact = artifacts.record(
        "tsk_09", "src/evilswe/memory/store.py", "code",
        git_sha=DEMO_GIT_SHA, doc_version=DESIGN_DOC_VERSION,
    )
    project = manager.link_project_artifact(artifact, "proj-1", topics=["记忆分层"])
    print("  项目记忆 ← ArtifactCatalog %s → %s（层=%s，scope=%s）"
          % (artifact["artifact_id"], project["entry_id"], project["layer"], project["scope"]))
    clock.advance(1)

    organization = manager.register_organization_experience(
        "已验证实践：新增构件只复用既有构件公共 API 与原子写纪律",
        actor="dept_architecture",
        topics=["复用"],
        verified=True,
        ref="org_registration:reuse-atomic-write",
    )
    print("  组织记忆 ← 组织经验登记 → %s（层=%s，verified=%s）"
          % (organization["entry_id"], organization["layer"], organization["verified"]))
    clock.advance(1)

    print("\n== 2. 五层一次合并召回（top-20 口径） ==")
    recalled = manager.recall(recall_context())
    print("  召回：count=%d candidates=%d deduped=%d by_layer=%s"
          % (recalled["count"], recalled["candidates"], recalled["deduped"],
             json.dumps(recalled["by_layer"], ensure_ascii=False, sort_keys=True)))
    for entry in recalled["entries"]:
        print("    写入→召回 [%s] %s 内容=%s 来源=%s/%s 范围=%s/%s 状态=%s"
              % (entry["layer"], entry["entry_id"], entry["content"],
                 entry["source"]["kind"], entry["source"]["ref"],
                 entry["scope"]["kind"], entry["scope"]["id"], entry["status"]))
    recalled_layers = {entry["layer"] for entry in recalled["entries"]}
    assert recalled_layers == set(LAYERS), "五层写入→召回未齐备：%s" % sorted(recalled_layers)
    assert recalled["count"] >= 5
    for entry in recalled["entries"]:
        assert entry["source"]["ref"] and entry["scope"]["id"] and entry["status"]
    print("  条目三字段（来源/适用范围/有效状态）齐备：OK")

    print("\n== 3. 冲突识别（历史经验 vs 当前已确认设计） ==")
    current_design = {
        "doc_version": "v2.0",
        "git_sha": "b" * 40,
        "topics": ["记忆分层", "原子写"],
    }
    report = manager.flag_conflicts(recalled, current_design)
    print("  比对条目 %d 条，命中冲突 %d 条（当前设计 doc_version=%s）"
          % (report["checked"], report["count"], current_design["doc_version"]))
    for item in report["conflicts"]:
        print("    冲突标记：%s（层=%s，记忆 doc_version=%s）"
              % (item["entry_id"], item["layer"], item["entry_doc_version"]))
    print("  Worker 提示：%s" % report["hint"])
    assert report["count"] >= 1, "历史经验与当前设计的冲突未被标记"
    same_version = manager.detect_conflicts(
        manager.recall(recall_context()),
        {"doc_version": DESIGN_DOC_VERSION, "topics": ["记忆分层", "原子写"]},
    )
    print("  同版本反例：冲突 %d 条（不误报）" % same_version["count"])
    assert same_version["count"] == 0, "同 doc_version 不应判冲突"

    print("\n== 4. 失效管理（标记不删除，默认召回排除） ==")
    before = manager.recall(recall_context())["count"]
    expired = manager.expire(personal["entry_id"], reason="经验已被新方案取代")
    superseded_old = manager.add_entry(
        {
            "layer": "department",
            "content": "旧规范：记忆只召回 top-10",
            "topics": ["召回"],
            "source": {"kind": "work_record", "ref": "wr_demo_old"},
            "scope": {"kind": "department", "id": "dept_software"},
            "binding": {"git_sha": DEMO_GIT_SHA, "doc_version": DESIGN_DOC_VERSION},
            "created_at": clock(),
        }
    )
    clock.advance(1)
    superseded_new = manager.add_entry(
        {
            "layer": "department",
            "content": "新规范：记忆召回合并后统一取 top-20",
            "topics": ["召回"],
            "source": {"kind": "work_record", "ref": "wr_demo_new"},
            "scope": {"kind": "department", "id": "dept_software"},
            "binding": {"git_sha": DEMO_GIT_SHA, "doc_version": DESIGN_DOC_VERSION},
            "created_at": clock(),
        }
    )
    manager.supersede(superseded_old["entry_id"], superseded_new["entry_id"], reason="口径升级")
    after = manager.recall(recall_context())
    print("  失效前召回 %d 条 → 失效后 %d 条（新增新规范 +1；排除计 %s）"
          % (before, after["count"],
             json.dumps(after["excluded"], ensure_ascii=False, sort_keys=True)))
    print("  状态留痕：个人记忆=%s，旧规范=%s（均未物理删除）"
          % (expired["status"], manager.get(superseded_old["entry_id"])["status"]))
    audit = manager.recall(recall_context(), include_invalid=True)
    print("  审计召回（include_invalid=True）：count=%d（失效条目仍可追溯）" % audit["count"])
    assert manager.get(personal["entry_id"]) is not None, "失效条目被物理删除"
    ids = [entry["entry_id"] for entry in after["entries"]]
    assert personal["entry_id"] not in ids and superseded_old["entry_id"] not in ids
    assert superseded_new["entry_id"] in ids, "替代条目未进入召回"
    assert audit["count"] > after["count"], "失效条目未按审计口径召回"
    assert after["count"] >= 1 and after["count"] < audit["count"]

    print("\n== 5. 1 万条规模 top-20 召回时延（nfr-baseline §4 ≤1.5 s） ==")
    perf_root = tempfile.mkdtemp(prefix="evilswe-memory-perf-")
    perf_store = MemoryStore(perf_root, catalog=catalog)
    perf = MemoryManager(perf_store, catalog=catalog, now_fn=clock,
                         git_sha=lambda: DEMO_GIT_SHA)
    per_layer = TOTAL_ENTRIES // len(LAYERS)
    seed_started = time.perf_counter()
    base_seconds = 1766131200
    for layer in LAYERS:
        mapping = {}
        for index in range(per_layer):
            created = time.strftime(
                "%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(base_seconds + index)
            )
            payload = {
                "layer": layer,
                "content": "%s 记忆样本 %05d：分层召回与合并去重口径" % (layer, index),
                "topics": ["记忆召回"],
                "source": {"kind": "work_record", "ref": "wr_%s_%05d" % (layer, index)},
                "scope": {
                    "kind": catalog.scope_kind_for(layer),
                    "id": {
                        "personal": WORKER,
                        "group": "grp_platform",
                        "department": "dept_software",
                        "project": "proj-1",
                        "organization": "org",
                    }[layer],
                },
                "status": "valid",
                "verified": layer == "organization",
                "binding": {"git_sha": DEMO_GIT_SHA, "doc_version": DESIGN_DOC_VERSION},
                "created_at": created,
            }
            entry = validate_entry(payload, catalog)
            mapping[entry["entry_id"]] = entry
        perf_store.put_many(catalog.namespace_for(layer), mapping)
    seed_elapsed = time.perf_counter() - seed_started
    print("  落库 %d 条（五层各 %d 条）耗时 %.2f s" % (TOTAL_ENTRIES, per_layer, seed_elapsed))

    latencies = []
    result = None
    for _ in range(SAMPLES):
        perf.invalidate_cache()  # 每次采样走「库文件解析 + 全层过滤」最坏路径
        started = time.perf_counter()
        result = perf.recall(recall_context())
        latencies.append((time.perf_counter() - started) * 1000.0)
        assert result["count"] == catalog.top_k
        assert result["candidates"] == TOTAL_ENTRIES
    latencies.sort()
    p50 = latencies[len(latencies) // 2]
    p95 = latencies[max(0, math.ceil(0.95 * len(latencies)) - 1)]
    print("  top-20 召回：samples=%d p50=%.1f ms p95=%.1f ms 预算=%.0f ms"
          % (len(latencies), p50, p95, catalog.p95_budget_ms))
    assert p95 <= catalog.p95_budget_ms, "top-20 召回 P95 超出基线"
    print("  top-20 截断与分层来源标注：OK（by_layer=%s）"
          % json.dumps(result["by_layer"], ensure_ascii=False, sort_keys=True))

    print("\n== 6. 覆盖率与零改核证据 ==")
    counts = manager.counts()
    print("  五层条目分布：%s" % json.dumps(counts, ensure_ascii=False, sort_keys=True))
    assert all(counts[catalog.namespace_for(layer)] >= 1 for layer in LAYERS)
    status = kernel_change_check()
    print("  kernel_change_check: %s" % status)
    assert not status.startswith("dirty"), "NFR-004 违约：既有微核源码被改动"

    print("\n五层记忆演示 PASS：五层写入→召回、四类通道、分层合并 top-20、"
          "冲突标记、失效排除与召回时延基线全部达标。")
    return 0


if __name__ == "__main__":
    sys.exit(run())