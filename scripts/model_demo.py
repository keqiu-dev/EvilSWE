#!/usr/bin/env python3
"""M1 出口判据 ① 模型部分 + ③ 演示：一次成功模型调用 + 一次越权拒绝留证。

演示步骤（每次运行唯一临时目录，不污染工作区）：
1. 微核装配：IdentityRegistry + ModelRegistry（mock provider + 短期凭据窗口）；
2. 合法调用链路：按身份 model 属性解析可用模型，完成一次调用，返回结果 +
   token 入/出 + 耗时，记账条目含 NFR-007 字段与归属 task/worker/project；
3. 越权拒绝：无授权模型调用被权限核验拒绝，拒绝记录含对象+版本+请求范围+
   依据引用+证据指针（M1 出口判据 ③ 证据）。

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
from evilswe.model.constants import NFR_007_FIELDS  # noqa: E402
from evilswe.model.errors import ModelPermissionDenied  # noqa: E402
from evilswe.model.registry import ModelRegistry  # noqa: E402

IDENTITY_CONFIG = os.path.join(REPO_ROOT, "config", "identity-attributes.json")
MODEL_CATALOG_CONFIG = os.path.join(REPO_ROOT, "config", "model-catalog.json")
DEMO_TASK_ID = "tsk_" + "1" * 32

WORKER_ATTRIBUTES = {
    "soul": {"ref": "soul://pending", "version": 1},
    "department": "software",
    "role": "engineer",
    "level": "P5",
    "capability": ["python", "model-invocation"],
    "memory": {"namespace": "worker/model-demo"},
    "permission": [
        "repo:read",
        "model:invoke:primary-model",
        "project:proj-demo",
        "task:" + DEMO_TASK_ID,
    ],
    "model": ["primary-model", "code-model"],
}


def main():
    base_dir = tempfile.mkdtemp(prefix="evilswe-model-demo-")
    print("演示存储目录：%s" % base_dir)
    ok = True

    identity = IdentityRegistry(
        store=JsonFileStore(os.path.join(base_dir, "identity")),
        catalog=AttributeCatalog.load(IDENTITY_CONFIG),
    )
    registry = ModelRegistry.bootstrap(
        identity_registry=identity, config_path=MODEL_CATALOG_CONFIG
    )
    worker = identity.create(attributes=dict(WORKER_ATTRIBUTES), label="模型演示-Worker")
    worker_id = worker.worker_id
    print(
        "[INFO] 微核装配：worker=%s；身份 model=%s；permission 含 model:invoke:primary-model"
        % (worker_id, WORKER_ATTRIBUTES["model"])
    )

    # ---- 1. 合法调用链路 ----
    print("\n[场景 1] 合法调用链路：身份 model 属性解析 + 权限核验 + 短期凭据 + mock 调用")
    available = registry.available_model_ids(worker_id)
    print("  可用模型集：%s" % available)
    if available != ["primary-model", "code-model"]:
        print("[FAIL] 可用模型解析异常：%s" % available)
        ok = False
    try:
        result = registry.invoke(
            worker_id,
            "primary-model",
            "请为一次微核模型调用生成演示记录",
            project="proj-demo",
            task_id=DEMO_TASK_ID,
        )
    except Exception as exc:  # noqa: BLE001 - 演示失败需输出差异并返回非 0
        print("[FAIL] 合法调用失败：%s" % exc)
        return 1
    print("  返回结果：%s" % result.result)
    print(
        "  计量：input_tokens=%d output_tokens=%d duration_ms=%.3f call_id=%s"
        % (result.input_tokens, result.output_tokens, result.duration_ms, result.call_id)
    )
    print(
        "  归属：task_id=%s worker_id=%s project=%s"
        % (result.task_id, result.worker_id, result.project)
    )

    records = registry.list_records()
    if len(records) != 1:
        print("[FAIL] 调用记账条数异常：%d" % len(records))
        ok = False
        record = {}
    else:
        record = records[0]
        missing = [field for field in NFR_007_FIELDS if field not in record]
        if missing or record.get("task_id") != DEMO_TASK_ID or record.get("worker_id") != worker_id:
            print("[FAIL] 记账字段缺失或归属不符：%s" % (missing or record))
            ok = False
        else:
            print(
                "[OK] 调用已记账（NFR-007 字段齐全）：model=%s 单价(入/出)=%s/%s "
                "cost=%s status=%s evidence_ref=%s"
                % (
                    record["model"],
                    record["input_price"],
                    record["output_price"],
                    record["cost"],
                    record["status"],
                    record["evidence_ref"],
                )
            )

    # ---- 2. 越权拒绝留证 ----
    print("\n[场景 2] 越权拒绝：无授权模型 code-model 调用被拒绝并留证（M1 判据 ③）")
    denied_reason = None
    try:
        registry.invoke(
            worker_id,
            "code-model",
            "越权调用演示（身份未授予 model:invoke:code-model）",
            project="proj-demo",
            task_id=DEMO_TASK_ID,
        )
    except ModelPermissionDenied as exc:
        denied_reason = exc.reason
        print("  拒绝原因码：%s" % exc.reason)
    if denied_reason is None:
        print("[FAIL] 越权调用未被拒绝")
        ok = False

    denials = registry.list_denials()
    if len(denials) != 1:
        print("[FAIL] 拒绝留证条数异常：%d" % len(denials))
        ok = False
    else:
        denial = denials[0]
        print(
            "  拒绝记录：denial_id=%s reason=%s"
            % (denial["denial_id"], denial["reason"])
        )
        print(
            "  被拒对象：type=%s id=%s version=%s"
            % (
                denial["object"]["type"],
                denial["object"]["id"],
                denial["object"]["version"],
            )
        )
        print("  请求范围：%s" % denial["requested_scope"])
        print(
            "  依据引用：object=%s:%s@%s rule=%s evidence_ref=%s"
            % (
                denial["basis"]["object"]["type"],
                denial["basis"]["object"]["id"],
                denial["basis"]["object"]["version"],
                denial["basis"]["rule"],
                denial["evidence_ref"],
            )
        )
        if (
            denial["object"]["version"]
            and denial["basis"]["object"]["version"]
            and denial["evidence_ref"].startswith("evd_")
            and denial["object"]["id"] == "code-model"
        ):
            print("[OK] 越权调用被拒且留证字段齐备（对象+版本+请求范围+依据+证据指针）")
        else:
            print("[FAIL] 拒绝留证字段不完整：%s" % denial)
            ok = False

    # ---- 3. 调记账本导出（M5 成本台账数据源预演） ----
    print("\n[场景 3] 账本导出：调用记账 + 拒绝留证")
    snapshot = registry.export()
    if (
        snapshot["count"] == 1
        and len(snapshot["records"]) == 1
        and len(snapshot["denials"]) == 1
        and snapshot["records"][0]["call_id"] == result.call_id
    ):
        print(
            "[OK] export() 含 1 条调用记账 + 1 条拒绝留证（schema_version=%s）"
            % snapshot["schema_version"]
        )
    else:
        print("[FAIL] 导出内容异常：%s" % snapshot)
        ok = False

    if ok:
        print("\n[OK] M1 出口判据 ① 模型部分 + ③ 演示通过")
        print("模型调用与权限核验演示：PASS")
        return 0
    print("模型调用与权限核验演示：FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())