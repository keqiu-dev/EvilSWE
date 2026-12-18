# Issue #12 需求文档：任务生命周期与调度（K-003/K-004）

| 属性 | 内容 |
|---|---|
| Issue | #12 · 完成任务 `todo/03-task3-task-management-scheduling.md` |
| 里程碑 | M1 · 出口判据 ①（任务部分）；任务 04/05/06/07/08 的直接前置 |
| 需求来源 | [SRS v1.0 §12](../srs-v1.0.md)（K-003 任务管理 / K-004 调度）、[docs/milestones.md](../milestones.md) M1 出口判据 ① |
| 容量/性能依据 | [NFR 基线 §1](../nfr-baseline.md#1-容量基线所有指标的测量前提)（单项目并行 Worker ≤8、平台并行任务 ≤32 含排队）、[NFR 基线 §4](../nfr-baseline.md)（NFR-009 阻塞态必带原因码） |
| 上游任务文档 | [todo/03-task3-task-management-scheduling.md](../../todo/03-task3-task-management-scheduling.md) |
| 架构依据 | ADR-0001（微核持任务表，Worker 认领执行）、ADR-0002（Worker 运行实例与任务绑定） |
| 版本 | v1.0（2026-12-18） |

## 1. 目标

在微核侧实现任务管理与调度构件（K-003/K-004）：

1. **任务对象模型**：任务 ID（`tsk_`+uuid4 hex）、项目标识、发起方、执行方（认领身份 ID）、七态状态、产物引用、依赖列表、优先级、阻塞原因码与责任部门、状态审计历史。
2. **任务生命周期 API**：`create / publish / claim / assign / report_status / complete / fail / pause / resume / get / list / history / export`。
3. **调度器**：DAG 依赖就绪（依赖全部 `completed` 才可进入 `running`）、并发上限（单项目 ≤8 运行；平台 ≤32 任务对象含排队）、超限排队并留可见背压事件、不静默丢弃、不抢占（FIFO + 优先级排序）。
4. **阻塞与暂停恢复语义**：`blocked` 必带 `reason_code` + `responsible_department`（NFR-009）；`pause` 仅对 `running` 生效，`resume` 复原既有产物引用与历史。

完成判据 = 单任务全生命周期可查 + 依赖任务按序执行 + 并发上限/背压可见 + 阻塞元数据齐备 + 调度开销 P95 满足 NFR §4。

## 2. 范围

### 2.1 做

| 编号 | 工作项 | 出处 |
|---|---|---|
| R1 | `src/evilswe/task/` 分层：constants / errors / model / lifecycle / scheduler / store / registry | Spec §Affected Modules |
| R2 | 七态状态机 `created / pending_claim / running / paused / blocked / completed / failed`（后两态终态），非法迁移返回稳定原因码 | Spec Scope In |
| R3 | 任务生命周期 API：创建、发布、认领（校验 `IdentityRegistry` 身份存在且 `started`/`resumed`）、分派、状态上报（含 Worker 标识）、完成/失败、暂停/恢复、查询/历史/导出 | todo/03「工作范围」2 |
| R4 | 调度器：依赖就绪判定、依赖环检测、单项目 ≤8 运行、平台 ≤32 任务对象（含排队）、排队队列、背压事件与调度开销计时 | todo/03「工作范围」3、NFR §1/§4 |
| R5 | 阻塞元数据校验：`blocked` 必带 `reason_code` + `responsible_department`，缺一拒绝进入 | NFR-009、Spec Scope In |
| R6 | 内存 store seam：接口与 `JsonFileStore` 同形，提供 `export()` 快照契约（任务 05 替换为落盘实现） | Spec Technical Approach |
| R7 | 单测 `tests/test_task_*.py` + 演示 `scripts/task_demo.py` + `scripts/ci_check.sh` 第 5 步 + README/文档 | todo/03「输出」 |

### 2.2 不做（明确边界）

| 编号 | 排除项 | 承担任务 |
|---|---|---|
| X1 | 模型调用实现与调用记账 | 任务 04 |
| X2 | 持久化落盘与检查点 | 任务 05（本任务仅留同形 store seam + `export()`） |
| X3 | 中断恢复流程 | 任务 06 |
| X4 | 业务级任务分解（任务文档生成） | 任务 19（M4） |
| X5 | 抢占式调度（高优先级打断运行中任务） | M6 任务 27 再评估；M1 基线为「不抢占、只排队」 |
| X6 | 黑板任务消息同步 | 任务 08（M2） |

## 3. 术语

| 术语 | 本任务口径 |
|---|---|
| 任务对象（Task） | 一个可认领、执行、暂停/阻塞与完成的持久任务记录，含依赖、产物引用与状态历史 |
| 待认领（pending_claim） | 任务已发布进入调度面，等待 Worker 认领或被内核分派；亦承载因容量上限而排队的任务 |
| 平台任务对象容量 | `pending_claim`/`running`/`paused`/`blocked` 的已准入任务对象上限；超限对象进入背压队列并记事件 |
| 项目运行并发 | 同一项目 `running` 状态任务上限；超限认领进入排队并记背压事件 |
| 背压（backpressure） | 容量超限时的可见排队与事件记录，任务不被静默丢弃 |
| 阻塞元数据 | `blocked` 状态必带的 `reason_code` + `responsible_department`（NFR-009） |
| 调度开销 | 依赖判定 + 准入 + 容量记账耗时，不含模型/工具执行时间（NFR §4 口径） |

## 4. 功能需求

### 4.1 任务对象模型（R1/R2）

- FR-1.1 `task_id` 形态 `^tsk_[0-9a-f]{32}$`，创建时生成，不可变。
- FR-1.2 字段：`task_id`、`schema_version`、`project`、`title`、`initiator`、`assignee`、`status`、`dependencies`、`priority`、`description`、`artifact_refs`、`reason_code`、`responsible_department`、`progress`、`transitions`、`reports`、`created_at`、`updated_at`。
- FR-1.3 `to_dict` / `from_dict` 往返不丢字段；坏结构（非对象、非法 ID、非法状态、非法依赖、类型错误）抛稳定原因码异常。
- FR-1.4 七态状态机：`created`、`pending_claim`、`running`、`paused`、`blocked`、`completed`、`failed`；`completed`/`failed` 为终态。
- FR-1.5 合法迁移表（每条迁移有守卫）：
  `created → pending_claim`（发布）、`pending_claim → running`（认领/分派，依赖就绪 + 身份可认领）、`running → paused`、`running → blocked`（阻塞元数据齐备）、`running → completed`、`running → failed`、`paused → running`（恢复）、`paused → failed`、`blocked → running`（解除阻塞/恢复）、`blocked → failed`、`pending_claim → failed`、`created → failed`。
- FR-1.6 非法迁移拒绝并返回稳定原因码：终态再迁移 `terminal_state`；`paused → completed` 直跳、`created → running` 等不在表内迁移 `illegal_transition`；状态非法 `illegal_transition`。
- FR-1.7 每次状态迁移追加审计条目 `{from, to, at, actor, reason, ...}`，`history()` 逐条可查；时间戳为 UTC ISO-8601。

### 4.2 生命周期 API（R3）

- FR-2.1 `create`：创建 `created` 状态任务；校验标题/项目/发起方非空、依赖存在、无自依赖与依赖环、无重复任务 ID。
- FR-2.2 `publish`：`created → pending_claim`，进入平台准入账本；容量满则落背压队列并记 `platform_capacity_exceeded` 事件。
- FR-2.3 `claim`：仅 `pending_claim` 可认领；校验 `worker_id` 形态（`wkr_`）与 `IdentityRegistry`：身份不存在 `worker_not_found`，存在但状态不在 `started`/`resumed` 则 `identity_not_active`；依赖未全部 `completed` 拒绝 `dependency_not_ready`。任务已有 `assignee`（含因容量排队停在 `pending_claim`）时，其他 Worker 认领返回 `worker_mismatch`，不覆盖执行方、不新增历史；同一 Worker 重复认领幂等。
- FR-2.4 `assign`：内核分派，语义同 `claim`（校验依赖与身份、已有 `assignee` 冲突返回 `worker_mismatch`），`actor` 默认 `kernel`。
- FR-2.5 `report_status`：Worker 状态上报（必带 `worker_id`），记录进度/产物引用/报告；`status="blocked"` 需阻塞元数据，`status="paused"` 触发暂停；`completed`/`failed` 委托给 `complete`/`fail`。`status="running"` 在 `pending_claim` 任务上等同认领并进入运行（真迁移 + 真占运行槽）；容量不足时任务保持 `pending_claim` 排队并记背压事件，上报记录的状态按实际状态落（不落 `running`）。
- FR-2.6 `complete`：仅 `running → completed`；`paused → completed` 直跳被拒；重复完成回报返回 `duplicate_completion`（终态其他迁移返回 `terminal_state`）；`worker_id` 与 `assignee` 不一致返回 `worker_mismatch`，任务状态与历史不变。
- FR-2.7 `fail`：任一非终态 → `failed`；终态再失败被拒 `terminal_state`；`worker_id` 与 `assignee` 不一致返回 `worker_mismatch`。
- FR-2.8 `pause`：仅 `running → paused`；其他状态被拒 `illegal_transition`/`terminal_state`。释放运行并发槽并推动排队任务。
- FR-2.9 `resume`：`paused → running`（及 `blocked → running`），复原既有 `artifact_refs`、`reports` 与 `transitions`（只追加不清零）；先只读预检平台对象容量（账本外对象跨实例恢复，已准入对象达 32 时返回 `platform_capacity_exceeded` 并记背压事件）与项目运行槽（无槽返回 `project_capacity_exceeded` 并记背压事件），全部通过后才提交状态与账本；任一校验拒绝时任务保持原状态且账本不残留条目。
- FR-2.10 查询：`get`（未知 ID → `task_not_found`）、`list(project, status)`、`history`、`export`（快照约定见 FR-6.1）。

### 4.3 调度器（R4）

- FR-3.1 依赖就绪：`ready(task)` 当且仅当任务全部依赖处于 `completed`；任一依赖缺失/未完成均不 ready。
- FR-3.2 环检测：创建任务或追加依赖时若形成环（含自依赖）→ `dependency_cycle`；依赖不存在 → `dependency_not_found`。
- FR-3.3 平台容量：已准入活动任务对象（`pending_claim`/`running`/`paused`/`blocked`）≤32；第 33 个对象不丢弃，状态保持 `pending_claim` 并进入 overflow 背压队列，记录 `platform_capacity_exceeded` 事件。
- FR-3.4 项目容量：单项目 `running` ≤8；第 9 个并行认领保持 `pending_claim` 进入运行队列并记录 `project_capacity_exceeded` 事件，不报错丢失。
- FR-3.5 不抢占：释放槽位后按优先级降序、FIFO 顺序（同优先级按认领/发布序号）提升排队任务；提升前复验依赖就绪与状态机可迁移，未就绪任务保留在运行队列并跳过（不阻断释放槽位调用方）；不打断 `running` 任务。
- FR-3.6 `snapshot()` 分列 `queued` / `running` / `total`（及 `paused`、`blocked`、`overflow`、按项目分布、最近背压事件、队列），其中 `total` = 已准入活动任务对象数 = `queued + running + paused + blocked` ≤32；`overflow` 单独可见。
- FR-3.7 调度开销：只计依赖判定 + 准入 + 记账时间（不含工具执行），提供 `timing_stats()` 的 P95（毫秒）；200 次调度步骤 P95 ≤2000 ms。

### 4.4 阻塞与暂停语义（R5）

- FR-4.1 进入 `blocked` 必须同时提供闭集内 `reason_code` 与非空 `responsible_department`；缺一返回 `blocked_metadata_missing`，不得进入该状态。
- FR-4.2 `REASON_DEPARTMENTS` 给出原因码 → 责任部门映射（constants 单一来源）；查询 `blocked` 任务/`snapshot`/状态上报输出均含 `reason_code` 与 `responsible_department`。
- FR-4.3 离开 `blocked` 时清空当前阻塞元数据，历史条目不丢（本次解除原因与旧元数据可在历史中追溯）。

### 4.5 存储 seam 与快照（R6）

- FR-5.1 `InMemoryTaskStore` 接口与 `JsonFileStore` 同形：`exists / save / load / list_task_ids`（+ `export`）；写入/读取返回深拷贝，外部修改不污染存储。
- FR-5.2 本任务不落盘；`TaskRegistry` 与 store 均提供 `export()`，返回 `{"schema_version": 1, "count": N, "tasks": [...]}`（按 `task_id` 升序），任务 05 可直接替换 store 实现。
- FR-5.3 存储读写失败/非法载荷返回稳定原因码 `task_store_error`。

## 5. 非功能约束

- NFR-009：阻塞态必带原因码与责任部门；状态查询/上报/历史可观测。
- NFR §1：单项目并发行 ≤8、平台任务对象（含排队）≤32；超出排队 + 背压可见，不静默丢弃。
- NFR §4：200 次调度步骤 P95 ≤2 s（只计依赖判定 + 准入 + 记账）。
- NFR-006：产物引用在任务模型中保留，暂停/恢复不清零。
- 零依赖：仅用 Python 3.8+ 标准库，与既有构件一致。

## 6. 验收标准

- [ ] 单任务全生命周期：创建→发布→认领→运行→完成，`history()` 逐条可查（时间戳 + 迁移 + 操作者）。
- [ ] 依赖按序：B 依赖 A 时 A 完成前 B 的 `claim` 被拒 `dependency_not_ready`，A 完成后 B 可认领。
- [ ] 并发上限：单项目第 9 个并行任务排队 + `snapshot()` 背压可见；平台第 33 个任务对象排队 + 背压事件可见，无静默丢弃；`total` 口径 ≤32 且含排队。
- [ ] 阻塞：`blocked` 查询输出含 `reason_code` 与 `responsible_department`，缺一拒绝进入。
- [ ] 暂停恢复：`pause` 仅对 `running` 生效，`resume` 复原既有产物引用与历史，不清零。
- [ ] 调度开销：200 次调度步骤 P95 ≤2 s。
- [ ] 错误路径：终态再迁移、`paused → completed` 直跳、未知 ID、未启动或不存在身份认领、依赖环检测、重复完成回报。
- [ ] 演示 `python3 scripts/task_demo.py` 退出码 0（单任务时间线 + 依赖任务对时间线）。
- [ ] `python3 scripts/check_docs.py` 退出码 0；`sh scripts/ci_check.sh` 五步全绿。