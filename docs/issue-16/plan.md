# Issue #16 方案设计：持久化与检查点

| 属性 | 内容 |
|---|---|
| Issue | #16 |
| 上游需求 | [spec.md](./spec.md) |
| 架构依据 | [ADR-0004](../adr/ADR-0004-memory-layering.md)（单库多命名空间 + 状态/版本字段）、[ADR-0001](../adr/ADR-0001-microkernel-boundary.md)（持久化层微核内聚） |
| 实现基线 | [issue-12 plan.md](../issue-12/plan.md)（task store seam）、[issue-8 plan.md](../issue-8/plan.md)（tmp+rename 原子写） |
| 版本 | v1.0（2026-12-19） |

## 1. 构件定位与依赖方向

```
persistence.constants ──> persistence.errors
persistence.errors ──> persistence.store（原子写单库）
persistence.store ──> persistence.model（绑定校验/序列化）
persistence.store + persistence.model ──> persistence.artifacts / work_records
persistence.store + task.model ──> persistence.checkpoint
上述全部 ──> persistence.manager（门面：落库/检查点/恢复/绑定/钩子）
task.registry（可选 event_hook / completion_validator，鸭子类型回调）
        └── 由 persistence.manager 注入；task 不静态依赖 persistence
```

- 依赖方向单向：`persistence` 可引用 `task`（`Task.from_dict` / `TaskError` / 常量），`task` 不 import `persistence`，仅暴露通用回调 seam。
- `TaskRegistry` 新增可选构造参数 `event_hook` 与 `completion_validator`；既有调用不传时行为不变。
- 复用 `identity.store` 的原子写纪律（tmp + flush + fsync + `os.replace` + 失败清理），但本构件为单库多命名空间，不依赖 external 服务（ADR-0004 单机前提）。

## 2. 目录结构

```
src/evilswe/persistence/
├── __init__.py        # 包导出（常量、错误、存储、模型、产物/工作记录、检查点、门面）
├── constants.py       # schema/命名空间/检查点间隔上限/产物绑定字段/ID 前缀
├── errors.py          # PersistenceError + 稳定原因码
├── store.py           # JsonPersistenceStore（原子写、命名空间 CRUD、文档校验）
├── model.py           # 产物绑定校验、is_bound、规范化
├── artifacts.py       # ArtifactCatalog（record/get/list/scan/孤儿计数）
├── work_records.py    # WorkRecordLog（record/list）
├── checkpoint.py      # CheckpointManager（mark_step/write/maybe/load_latest/recover）
├── task_store.py      # PersistentTaskStore（与 InMemoryTaskStore 同形）
└── manager.py         # PersistenceManager（门面 + task 钩子 + 完成态门禁）
scripts/persistence_demo.py
tests/test_persistence_*.py
docs/issue-16/{spec,plan,task}.md
```

## 3. 落盘 schema（单库多命名空间）

库文件：`<root>/evilswe-state.json`

```json
{
  "schema_version": 1,
  "namespaces": {
    "tasks": {
      "tsk_<32hex>": {"schema_version": 1, "task_id": "...", "status": "running", "artifact_refs": [], "...": "..."}
    },
    "artifacts": {
      "art_<32hex>": {
        "schema_version": 1,
        "artifact_id": "art_<32hex>",
        "task_id": "tsk_<32hex>",
        "kind": "code|test|doc|...",
        "name": "文件名/产物名",
        "path": "可选路径",
        "git_sha": "<40hex>",
        "doc_version": "v1.0",
        "created_at": "<UTC ISO-8601>"
      }
    },
    "work_records": {
      "wr_<32hex>": {
        "schema_version": 1,
        "record_id": "wr_<32hex>",
        "task_id": "tsk_<32hex>",
        "kind": "transition|...",
        "at": "<UTC ISO-8601>",
        "payload": {"from": "running", "to": "completed", "...": "..."}
      }
    },
    "checkpoints": {
      "cp_000000000001": {
        "schema_version": 1,
        "checkpoint_id": "cp_000000000001",
        "seq": 1,
        "task_id": "tsk_<32hex>",
        "at": "<UTC ISO-8601>",
        "timestamp": 1700000000.0,
        "interval_seconds": 60,
        "completed_steps": ["step-1", "step-2"],
        "task": {"...": "任务状态快照（Task.to_dict）"},
        "artifact_refs": ["..."],
        "checksum": "<sha256>"
      }
    }
  }
}
```

- 检查点校验和：对 `{"artifact_refs": ..., "completed_steps": ..., "task": ...}`（含顶层产物引用）做 canonical JSON（`sort_keys=True, separators=(",", ":")`）sha256；加载时重算比对，不匹配判 `checkpoint_corrupt`（篡改顶层 `artifact_refs` 同样被拒）。
- 检查点键按序号零填充 12 位；最近检查点 = 指定 task 的最大 `seq`。单库写保证状态与检查点共用同一原子替换边界。
- 保留策略：`max_checkpoints` 可选（默认 `None` 不清理；正整数时每次写入后按任务清理更早序号，保留最新 N 个）。
- 写失败回退：任何 `OSError/TypeError/ValueError` 归并 `persistence_store_error`；旧库不被覆盖，临时文件清理。

## 4. 检查点与恢复设计

- `CheckpointManager(store, interval_seconds=60, now_fn=time.time, max_checkpoints=None)`：
  - 构造校验 `0 < interval_seconds <= CHECKPOINT_INTERVAL_SECONDS(60)`（违反 NFR-001 上限即 `invalid_checkpoint_interval`）；`max_checkpoints` 若非 `None` 须为正整数（否则 `invalid_persistence_record`）。
  - `mark_step(task_id, step_id)`：内存维护每任务步骤集合（步骤随检查点固化）。
  - `write_checkpoint(task_or_dict, now=None)`：生成下一个 seq，快照任务、步骤、产物引用、校验和，原子写 `checkpoints`；配置 `max_checkpoints` 时按任务保留最新 N 个、清理更早序号。
  - `maybe_checkpoint(task_or_dict, now=None)`：无历史或 `now - last.timestamp >= interval` 才写。
  - `load_latest(task_id=None)`：无检查点返回 `None`；结构/校验和异常抛 `checkpoint_corrupt`。
  - `recover(task_id=None)`：加载最近检查点 → 将 `checkpoint["task"]` 写回 `tasks` 命名空间（恢复到最近检查点）→ 把 `completed_steps` 回灌内存步骤集合（保证重启后继续运行写出的新检查点步骤标记不丢失）→ 返回 `{checkpoint_id, seq, task_id, at, timestamp, task, completed_steps, artifact_refs}`；无检查点返回 `None`；损坏时先抛错不写库。
- `PersistenceManager`：
  - 组成 `store`、`artifacts`、`work_records`、`checkpoints`、`task_store`。
  - `record_artifact` 委派产物目录（强制绑定）。
  - `on_task_event(event_type, task_dict, payload)`：写工作记录；`transition` 事件自动 `mark_step`（标记格式 `transition:<seq>:<to>`，`seq` = 迁移后 `transitions` 长度，`to` = 目标状态）并调用 `checkpoints.maybe_checkpoint(task_dict)`（按 NFR-001 间隔）。
  - `validate_completion(task_dict, artifact_refs)`：逐条 `is_bound`，任一不满足抛 `PersistenceError(artifact_unbound)`，供 `TaskRegistry.complete` 在状态迁移前阻断。
  - `recover(task_id=None)` 委派检查点恢复。

## 5. task 模块接入（最小改动）

- `task/errors.py`：新增稳定原因码 `REASON_ARTIFACT_UNBOUND = "artifact_unbound"`，加入 `REASON_CODES` 与包导出（不改变既有原因码）。
- `task/lifecycle.py`：`TaskLifecycle(..., transition_hook=None)`；`apply` 追加审计条目后调用 `transition_hook(task, entry)`（仅登记待发事件，不做 IO）。
- `task/registry.py`：
  - 构造/`bootstrap` 新增可选 `event_hook`（`(event_type, task_dict, payload)`）与 `completion_validator`（`(task_dict, artifact_refs)`）。
  - `_pending_events` 收集状态迁移；`_save` 在 `store.save` 成功之后逐个派发 `event_hook`（保证"先落盘、后通知"），无 hook 时清空不泄露内存；`create` 记录 `created` 事件。
  - **事件快照取落盘前的最终任务状态**：`transition_hook` 只登记 `(事件类型, Task 引用, 迁移条目)`，`_save` 在落盘后统一 `task.to_dict()` 交给钩子——`apply()` 内固化快照会漏掉调用方在 `apply()` 之后追加的本次新增 `artifact_refs` / `reports`，使按间隔写出的检查点缺少产物引用，`recover()` 用该检查点覆盖任务库即丢已持久化产物（NFR-006/丢失率 0）。
  - `complete()`：在 `machine.apply` 之前计算 `added_refs` 与候选 `artifact_refs`，调用 `completion_validator`；`TaskError` 原样上抛，其它异常统一包装为 `TaskError(reason=artifact_unbound)`（附带 `cause` 与门禁证据字段）；失败直接抛错，任务状态/历史不迁移；成功先把本次 `artifact_refs` 追加进任务、再迁移，保证迁移事件与检查点快照含本次产物。
  - `_report_blocked()`（`block`/`report_status(blocked)` 共用）：上报记录使用迁移条目时间戳，故 `artifact_refs`/`progress`/`reports` 仍在 `apply()` 之后追加；由 `_save` 的最终态快照保证 blocked 迁移事件与检查点不丢本次产物与上报。
  - 落盘与调度账本同事务：`publish/claim/assign/report_status(blocked)/complete/fail/pause/resume` 的账本变更与 `_save` 包在 `scheduler.ledger_transaction()` 内，落盘失败时账本回滚（条目录/队列/溢出/计数/背压/序号），不留「账本 running 而 store 仍 paused/running」分叉；`_pending_events` 由装饰器在异常时清空，未落盘迁移不派发事件。
  - 既有 `InMemoryTaskStore` 调用与错误语义不变，全部既有测试保持通过。

## 6. 测试策略（seam）

- seam 全部走公开 API：`JsonPersistenceStore`、`PersistentTaskStore`、`ArtifactCatalog`、`CheckpointManager`、`PersistenceManager`、`TaskRegistry`（含钩子/门禁）。
- `tests/test_persistence_store.py`：单库落盘往返、任务/产物/工作记录查询完整、绑定字段校验、游离产物计数 0、原子写失败回退与临时文件清理、非法库/载荷错误码。
- `tests/test_persistence_recovery.py`：冷启动无检查点返回 None、检查点间隔模拟时钟序列 ≤60 s 与越界配置拒绝、损坏/半写检查点拒绝加载且不覆盖任务库（含篡改顶层 `artifact_refs`）、`max_checkpoints` 保留清理、子进程 `SIGKILL` 后新实例恢复到最近检查点且步骤标记完整、重启前后持久化产物集合一致（丢失率 0）、**完成态迁移触发的检查点在 `recover` 后仍保留本次新增 `artifact_refs`**。
- `tests/test_persistence_task_integration.py`：持久化 store 接入 `TaskRegistry` 后全生命周期跨实例读回、状态迁移写工作记录、按间隔写检查点、未绑定产物完成被 `artifact_unbound` 阻断且状态不变、绑定后完成成功、各生命周期动作落盘失败时调度账本回滚且无未落盘事件/步骤标记、**间隔到期时 `complete`/`block` 写出的检查点快照含本次新增 `artifact_refs`（`reports` 段同样保留），`recover` 后任务库不丢该产物**。
- TDD：先提交失败测试（红），再提交最小实现（绿）。

## 7. 风险与对策

| 风险 | 对策 |
|---|---|
| kill 落在写盘中途 | tmp + fsync + `os.replace` 原子替换；加载端校验结构/校验和；半写临时文件不参与读取 |
| 检查点间隔配置越界 | 构造校验 `0 < interval <= 60`，越界稳定原因码拒绝 |
| 任务与检查点状态分叉 | 每次任务保存原子落库；恢复以最近检查点快照覆盖任务库到检查点状态 |
| 完成态夹带未绑定产物 | `complete()` 迁移前门禁逐条校验既有 + 新增 `artifact_refs` |
| 与既有 task 语义冲突 | 回调与门禁均为可选参数，默认关闭；既有测试全量回归 |