# Issue #12 方案设计：任务生命周期与调度

| 属性 | 内容 |
|---|---|
| Issue | #12 |
| 上游需求 | [spec.md](./spec.md) |
| 架构依据 | ADR-0001（微核持任务表）、ADR-0002（实例与任务绑定）、[issue-10 plan.md](../issue-10/plan.md)（分层与依赖方向基线） |
| 实现基线 | [issue-8 plan.md §1](../issue-8/plan.md)（Python 3.8+ 标准库、catalog/model/store/lifecycle/registry 分层） |
| 版本 | v1.0（2026-12-18） |

## 1. 构件定位与依赖方向

```
task.constants ──> task.errors ──> task.model
task.model ──> task.lifecycle（规则表 + 守卫，无状态）
task.model ──> task.scheduler（依赖判定 / 准入账本 / 背压事件 / 计时）
task.model ──> task.store（内存实现，与 JsonFileStore 同形）
task.lifecycle + task.scheduler + task.store + identity.registry（只读校验）
        └──> task.registry（TaskRegistry 生命周期 API 门面）
```

- 仅新增 `src/evilswe/task/`，不改 `src/evilswe/identity/`；`TaskRegistry` 持有 `IdentityRegistry` 运行时引用（构造注入、鸭子类型），只调用 `get(worker_id)` 读取状态，无静态循环导入。
- `TaskScheduler` 只做依赖判定、容量准入与记账，不感知任务执行细节；store 只做结构化存取，不含事务/落盘。

## 2. 目录结构

```
src/evilswe/task/
├── __init__.py      # 包导出（常量、错误、模型、状态机、调度器、存储、注册表）
├── constants.py     # 任务 ID / 七态 / 容量上限 / 阻塞原因码闭集 + REASON_DEPARTMENTS
├── errors.py        # TaskError / TaskStoreError + 稳定原因码
├── model.py         # Task 数据类、校验、to_dict/from_dict、审计/报告条目
├── lifecycle.py     # TASK_TRANSITION_TABLE + TaskLifecycle（无状态规则表+守卫）
├── scheduler.py     # TaskScheduler：ready / admit / mark_running / release / promote / snapshot / timing
├── store.py         # InMemoryTaskStore（exists/save/load/list_task_ids/export）
└── registry.py      # TaskRegistry：create/publish/claim/assign/report_status/complete/fail/pause/resume/get/list/history/export
scripts/task_demo.py # 单任务时间线 + 依赖任务对时间线演示
tests/test_task_*.py
docs/issue-12/{spec,plan,task}.md
```

## 3. 数据设计

### 3.1 Task 结构（JSON 序列化）

```json
{
  "schema_version": 1,
  "task_id": "tsk_<32hex>",
  "project": "proj-1",
  "title": "任务标题",
  "initiator": "user-1",
  "assignee": "wkr_<32hex> | null",
  "status": "created",
  "dependencies": ["tsk_<32hex>"],
  "priority": 0,
  "description": "",
  "artifact_refs": [],
  "reason_code": null,
  "responsible_department": null,
  "progress": null,
  "transitions": [
    {"from": null, "to": "created", "at": "<UTC ISO-8601>", "actor": "kernel", "reason": "created"}
  ],
  "reports": [
    {"at": "...", "worker_id": "wkr_...", "status": "running", "progress": 0.5, "detail": "...", "artifact_refs": []}
  ],
  "created_at": "<UTC ISO-8601>",
  "updated_at": "<UTC ISO-8601>"
}
```

- `dependencies` 为任务 ID 列表（去重、无自依赖）；`priority` 为整数（高优先级先提升；布尔值拒绝）。
- `blocked` 状态下 `reason_code`/`responsible_department` 必填；离开 `blocked` 时清空当前值，旧值记入历史条目。
- `transitions` 条目至少含 `from/to/at/actor/reason`；进入 `blocked` 的条目附 `reason_code`/`responsible_department`；认领/分派条目附 `worker_id`。

### 3.2 七态状态机迁移表

| 迁移 | 语义 | 守卫 |
|---|---|---|
| `created → pending_claim` | 发布 | 无（进入平台准入账本） |
| `pending_claim → running` | 认领 / 分派 | 依赖全部 `completed`；身份存在且 `started`/`resumed`；容量允许（超限排队而非报错） |
| `running → paused` | 暂停 | 仅 `running` |
| `paused → running` | 恢复 | 项目运行槽可用；保留产物与历史 |
| `running → blocked` | 阻塞 | `reason_code`（闭集）与 `responsible_department` 均齐备 |
| `blocked → running` | 解除阻塞/恢复 | 项目运行槽可用；清当前阻塞元数据、历史留痕 |
| `running → completed` | 完成 | 仅 `running` |
| `pending_claim → failed` / `created → failed` / `running → failed` / `paused → failed` / `blocked → failed` | 失败 | 非终态 |

- 终态（`completed`/`failed`）任何迁移 → `terminal_state`；重复 `complete` 以 `duplicate_completion` 拒绝。
- `paused → completed`、`created → running`、`pending_claim → paused` 等不在表内 → `illegal_transition`。
- 状态机无状态：`TaskLifecycle.check/apply/can_transition` 只读任务对象与上下文，便于任务 06 恢复流程复用。

### 3.3 原因码闭集

- 生命周期/调度错误：`illegal_transition`、`terminal_state`、`duplicate_completion`、`task_not_found`、`duplicate_task`、`invalid_task_id`、`invalid_task`、`dependency_not_ready`、`dependency_not_found`、`dependency_cycle`、`worker_not_found`、`identity_not_active`、`invalid_worker_id`、`worker_mismatch`、`blocked_metadata_missing`、`block_reason_invalid`、`project_capacity_exceeded`、`platform_capacity_exceeded`、`task_store_error`。
- `worker_mismatch` 复用口径（不新增原因码）：① 排队中任务已被他人认领时的重复认领/分派；② `report_status` 上报 Worker ≠ `assignee`；③ `complete`/`fail` 的 `worker_id` ≠ `assignee`。三者均不改写执行方、不落状态迁移。
- 阻塞原因码闭集（`BLOCK_REASON_CODES`）与 `REASON_DEPARTMENTS` 映射：
  `waiting_dependency → project`、`awaiting_human_decision → project`、`resource_exhausted → operations`、`tool_failure → operations`、`external_dependency → operations`、`permission_required → operations`、`identity_unavailable → hr`。
- 阻塞元数据校验：`reason_code` 必须在闭集内，`responsible_department` 必须非空字符串；两者缺一即 `blocked_metadata_missing`。

## 4. 调度与容量账本设计

### 4.1 容量口径（对齐 NFR §1）

- **平台任务对象上限 32（含排队）**：已准入活动对象 = `pending_claim + running + paused + blocked`；`total` 为该集合计数，必须 ≤32。
- **第 33 个对象**：仍写入 store（状态 `pending_claim`，不丢弃），登记到 overflow 背压队列，记录 `platform_capacity_exceeded` 事件；`snapshot()` 分列 `queued/running/total` 与 `overflow`，`backpressure_events` 可查；容量释放后按优先级+FIFO 准入 overflow。
- **单项目运行上限 8**：仅计 `running`；第 9 个认领保持 `pending_claim` 并进入运行队列，记录 `project_capacity_exceeded` 事件；释放运行槽后自动提升。
- **不抢占**：排队任务按 `(priority 降序, 认领序号升序)` 选取，绝不打断 `running` 任务。
- **背压事件**：`{seq, at, task_id, project, scope, reason, queued_depth, running}`，环形保留最近 100 条，`backpressure_count` 为累计数。

### 4.2 账本状态

`TaskScheduler` 维护：
- `_entries[task_id]`：已准入对象 `{project, priority, seq, status}`；
- `_run_queue`：已认领但因项目并发上限等待运行的任务（含 assignee）；
- `_overflow[task_id]`：平台容量超限未准入对象 `{project, priority, seq, run_requested}`；
- `_running_by_project`、`_seq`、`_backpressure_events`、`_backpressure_count`、`_step_timings`。

`admit(task, request_run=False)` 返回决策 `{admitted, queued, scope, reason}`：
- 平台超限 → `admitted=False, queued=True, scope="platform", reason="platform_capacity_exceeded"`；
- 项目运行超限（`request_run=True`）→ `admitted=True, queued=True, scope="project", reason="project_capacity_exceeded"`；
- 可运行 → `admitted=True, queued=False`。

### 4.3 提升与槽位释放

- `complete/fail/pause/block` 释放运行槽（暂停/阻塞保留平台对象，完成/失败移除对象）后调用注册表 `_promote_queued()`：先由 `is_promotable` 谓词复验候选任务的依赖就绪与 `pending_claim → running` 状态机可迁移，再交 `scheduler.promote_available(is_promotable=...)` 提交账本（先补准入 overflow，再从 `_run_queue` 取项目槽可用的最高优先级可提升任务），最后执行状态迁移并落 store；未就绪任务保留在运行队列、跳过提升，不阻断释放槽位的调用方；状态迁移若在账本提交后意外失败，调用 `scheduler.demote_to_queued()` 回滚账本条目，保持账本与 store 状态一致。
- 提升任务的 `assignee` 在认领/分派请求时已记录；不改变历史与产物引用。
- `resume` 从 `paused`/`blocked` 恢复时先只读预检平台对象容量与项目运行槽，全部通过后才提交状态与账本；项目无槽或平台已满时记录对应背压事件并拒绝，任务保持原状态且账本不残留条目。
- **账本外恢复对象**（跨实例从 store 还原的 `paused`/`blocked` 任务）：先在 `scheduler.can_admit_object(task)` 只读预检平台 ≤32 准入（已在账本内幂等放行），通过后提交账本时调用 `scheduler.admit_object(task)`（overflow 补准入时同步移出 overflow 防重复计数）；已准入对象达 32 时记录 `platform_capacity_exceeded` 并拒绝，`total` 不越限。

### 4.4 调度开销计时

- 注册表在发布准入、认领/分派判定、恢复判定（`resume` 含平台/项目准入与记账）处用 `time.perf_counter()` 包裹「依赖判定 + 准入 + 记账」，`finally` 内记录到 `scheduler.record_step(seconds)`；不包裹模型调用/工具执行/身份归档 IO。
- `timing_stats()` 返回 `count / min_ms / p50_ms / p95_ms / max_ms`（nearest-rank P95）；200 次调度步骤 P95 ≤2000 ms。

## 5. 存储 seam 与导出契约

- `InMemoryTaskStore` 方法与 `identity.store.JsonFileStore` 同形：`exists(task_id)`、`save(task_dict)`、`load(task_id)`、`list_task_ids()`，另加 `export()`。
- `save/load/export` 均做深拷贝；非法 `task_id` 抛 `invalid_task_id`，非法载荷/结构抛 `task_store_error`，缺失 `load` 返回 `None`。
- `TaskRegistry.export()` 返回 `{"schema_version": 1, "count": N, "tasks": [...]}`（`tasks` 按 `task_id` 升序的深拷贝）；任务 05 落盘实现替换 store 时不改上层 API 与快照结构（契约由 `test_task_model.py` 覆盖）。

## 6. 关键决策

| 决策 | 选项 | 选择 | 理由 |
|---|---|---|---|
| 阻塞态是否独立 | 独立 `blocked` / `running` 附加字段 | 独立 `blocked` | AC 要求阻塞查询输出带元数据，独立态可查询/统计/拒绝直跳 |
| 平台容量与溢出口径 | 拒建 / 无界超 32 / 32 准入 + overflow 背压队 | 32 准入 + overflow | 同时满足「total ≤32（含排队）」与「超限排队不静默丢弃」；overflow 单独可见 |
| 超限处置 | 抛错 / 排队 + 事件 | 排队 + 事件 | 并发纪律：可见背压，不静默丢弃 |
| 抢占 | 支持 / 不支持 | 不支持（优先级+FIFO 排队） | todo/03 待决事项 M1 基线 |
| 持久化 | 本任务落盘 / 留 seam | 内存 seam + export 契约 | 落盘归任务 05，避免越界与二次改造 |
| 识别身份 | 静态 import identity / 运行时引用 | 运行时引用（鸭子类型） | 对齐 issue-10 依赖方向，identity 保持不感知 task |

## 7. 测试策略（seam）

- 全部在 `TaskRegistry` 公开 API 与 `TaskScheduler` / store 公开 API 上断言，不触碰私有字段。
- 用例文件与主题：
  - `test_task_model.py`：任务 ID 形态、字段/往返、非法结构、export 契约、store 同形接口。
  - `test_task_lifecycle.py`：全生命周期可查（create→publish→claim→complete，history 时间戳/actor）、未知 ID、非法迁移（终态、paused→completed）、重复完成、身份不存在/未启动、排队中任务的认领方不可被覆盖（`worker_mismatch`）、`complete`/`fail` 执行方校验。
  - `test_task_dependencies.py`：B 依赖 A 按序（`dependency_not_ready` → A 完成后可认领）、依赖不存在、依赖环/自依赖、未知依赖。
  - `test_task_scheduler.py`：单项目第 9 个排队+背压、平台 33 个对象 overflow+背压事件+total 口径、提升/不抢占、提升前依赖复验（未就绪保留排队并跳过）、snapshot 分列、账本外 paused 对象恢复的平台/项目容量预检与账本无残留（≤32）。
  - `test_task_blocked_pause.py`：blocked 元数据齐备/缺失拒绝、闭集原因码、暂停仅 running、resume 复原产物与历史、`pending_claim` 上报 running 的真迁移/排队语义。
  - `test_task_performance.py`：200 次调度步骤 P95 ≤2 s 且计时口径不含执行时间。
- 临时隔离：`tests/support.py` 新增 `make_task_registry(testcase, identity_registry=None, base_dir=None)`（临时 IdentityRegistry + memory store）、`make_started_worker(identity_registry, label=..., **attr_overrides)` 与 `make_published_task(registry, ...)` 辅助。
- TDD：每个竖切片先提交失败测试（红），再提交最小实现（绿）。

## 8. 风险与对策

| 风险 | 对策 |
|---|---|
| 内存 store 与任务 05 落盘口径漂移 | 方法同形 + `export()` JSON 快照契约先落测试 |
| 平台 ≤32 口径被误读为仅运行中 | `snapshot()` 分列 `queued/running/total`，测试断言 `total=queued+running+paused+blocked≤32` |
| 调度开销误计入工具执行 | 计时只包依赖判定+准入+记账；测试用零耗时任务 |
| 依赖环导致死锁 | 创建/追加依赖时 DFS 环检测，`dependency_cycle` 拒绝 |
| 暂停/恢复丢产物 | resume 只追加历史、不重建对象；测试断言产物引用与历史保留 |