# Issue #8 需求文档：Worker 身份与生命周期管理（K-001/K-002）

| 属性 | 内容 |
|---|---|
| Issue | #8 · 完成任务 `todo/01-task1-worker-identity-lifecycle.md` |
| 里程碑 | M1 · 出口判据 ①（身份部分） |
| 需求来源 | [SRS v1.0 §4.2](../srs-v1.0.md)（十项属性与身份管理需求）、[SRS v1.0 §12](../srs-v1.0.md)（K-001 身份管理 / K-002 生命周期管理） |
| 架构依据 | [ADR-0001](../adr/ADR-0001-microkernel-boundary.md) 方案 A、[ADR-0002](../adr/ADR-0002-worker-runtime-model.md) 方案 B |
| 适用指标 | NFR-004、NFR-005、NFR-006、NFR-009 |
| 版本 | v1.0（2026-12-15） |

## 1. 目标

在微核内核侧实现 Worker 身份与生命周期管理：

1. **身份**：Worker 拥有持久化的唯一标识与十项属性（Identity、SOUL、Department、Role、Level、Capability、Memory、Permission、Model、Experience），属性可落盘、可跨运行实例恢复。
2. **生命周期**：一个 Worker 身份跑通「创建 → 启动 → 暂停 → 恢复 → 退出 → 回收」六态状态机，每条合法迁移有守卫条件，非法迁移被拒绝并返回原因码。
3. **档案运维**：按身份 ID 读取完整档案、修改单个/多个属性，变更不触发微核重启。

完成判据 = 任务文档「验收标准」五项全部有可重复证据（见 §6）。

## 2. 范围

### 2.1 做

| 编号 | 工作项 | 出处 |
|---|---|---|
| R1 | 十项属性的字段定义、存储 schema 与唯一标识 | 任务 01「工作范围」1 |
| R2 | 六态生命周期状态机：合法迁移、守卫条件、原因码；非法迁移拒绝 | 任务 01「工作范围」2、K-002 |
| R3 | 身份档案查询与属性修改（调岗 / 晋升等） | 任务 01「工作范围」3、§4.2 身份管理需求 |
| R4 | Experience 挂接历史任务索引（明细由任务 03 承载） | 任务 01「工作范围」4 |
| R5 | 属性目录配置化：新增属性只改配置、不改内核代码 | NFR-004 |
| R6 | 跨实例重启读回十项属性的演示证据 | 任务 01「输出」3、M1 判据 ② 身份部分 |
| R7 | 单测 + CI 自检 + `scripts/check_docs.py` 门禁 | 任务 01「开发环境」 |

### 2.2 不做（明确边界）

| 编号 | 排除项 | 承担任务 |
|---|---|---|
| X1 | SOUL 语义解析与版本演进 | 任务 02（本任务只存 SOUL 挂接标识） |
| X2 | 任务生命周期、认领与调度 | 任务 03（本任务只存 Experience 任务索引） |
| X3 | 权限核验逻辑与越权拒绝 | 任务 04（本任务只存 Permission 属性） |
| X4 | 检查点 / 中断恢复机制 | 任务 05（本任务只保证身份档案可持久化被读取） |
| X5 | Worker 运行实例（子进程/容器）的创建与回收实现 | ADR-0002 结论：实例是身份临时载体；本任务实现身份侧与生命周期状态迁移 |

## 3. 术语

| 术语 | 本任务口径 |
|---|---|
| 身份档案（profile） | 一个 Worker 的十项属性 + 唯一标识 + 生命周期状态的完整持久化记录 |
| 属性目录（attribute catalog） | 声明「有哪些身份属性、类型为何、是否必填、是否可改」的配置文件，是 NFR-004 的扩展点 |
| 运行实例（instance） | 内核进程的一次启动；身份档案跨实例存续，实例只是载体 |
| 原因码（reason code） | 状态机拒绝一次迁移时返回的稳定字符串标识，对应可观测性所需的「阻塞态必带原因码」（NFR-009） |

## 4. 功能需求

### 4.1 身份模型（R1）

- FR-1.1 每个 Worker 有且仅有一个 `worker_id`，在创建时生成，此后不可变更。
- FR-1.2 身份档案包含十项属性，属性名与 [SRS §4.2](../srs-v1.0.md) 表一致：`identity`、`soul`、`department`、`role`、`level`、`capability`、`memory`、`permission`、`model`、`experience`。
- FR-1.3 十项属性全部持久化；`extension` 允许承载配置化新增属性（NFR-004），但不替代十项基线属性。
- FR-1.4 序列化格式稳定可读（JSON），跨实例读回后十项属性值与写入前逐项相等。

### 4.2 属性目录配置化（R5 / NFR-004）

- FR-2.1 属性清单、类型、必填性与可变性由配置文件声明，内核代码不硬编码属性名清单。
- FR-2.2 新增一个属性 = 向配置追加一条声明（必填性与默认值可选），**无需修改内核代码**；配置变更后既有档案仍可读（缺失的非必填属性取默认值）。
- FR-2.3 声明为不可变（`mutable=false`）的属性，修改请求被拒绝并返回原因码。
- FR-2.4 配置非法（缺必需字段、类型未知、重名）→ 加载失败并给出定位信息，不以默认值静默兜底。

### 4.3 生命周期状态机（R2）

- FR-3.1 六态：`created`（创建）、`started`（启动）、`paused`（暂停）、`resumed`（恢复）、`exited`（退出）、`reclaimed`（回收）。
- FR-3.2 合法迁移集合（每条都有守卫）：

  | 迁移 | 语义 | 守卫条件 |
  |---|---|---|
  | `created → started` | 启动 | 十项必填属性齐备 |
  | `started → paused` | 暂停 | 无未完成的外部操作挂起中 |
  | `paused → resumed` | 恢复 | 身份档案可读 |
  | `resumed → paused` | 再次暂停 | 同 `started → paused` |
  | `started → exited` | 退出 | 无进行中的任务（Experience 无 `in_progress` 条目） |
  | `resumed → exited` | 退出 | 同上 |
  | `paused → exited` | 暂停态直接退出 | 同上 |
  | `exited → reclaimed` | 回收 | 无未交接任务（Experience 无 `pending_handover` 条目） |

- FR-3.3 每条合法迁移有单元测试覆盖（正向）；每条守卫不满足时必须拒绝而非放行。
- FR-3.4 非法迁移（如 `exited → started`、`created → paused`、`created → reclaimed`）被拒绝，返回稳定原因码 `illegal_transition`，并且 `from`/`to` 状态在错误中可读。
- FR-3.5 `reclaimed` 为终态：源状态为 `reclaimed` 时的任何迁移都被拒绝（`terminal_state`）；目标为 `reclaimed` 但源不是 `exited` 时属「不在合法迁移表内」，返回 `illegal_transition`。
- FR-3.6 每次迁移写入一条审计记录（`from`、`to`、`at`、`actor`、`reason`），保证经历可追溯。
- FR-3.7 原因码清单（稳定字符串，实现以常量导出）：`illegal_transition`、`terminal_state`、`incomplete_profile`、`pending_operation`、`active_tasks_present`、`handover_pending`、`immutable_attribute`、`worker_not_found`、`duplicate_worker`、`invalid_attribute`、`invalid_worker_id`、`catalog_invalid`、`store_error`。

### 4.4 档案查询与修改（R3 / NFR-005）

- FR-4.1 按 `worker_id` 读取完整档案；未知 ID 返回 `worker_not_found`。
- FR-4.2 支持按属性集合读取子集（如只读 `department` + `level`）。
- FR-4.3 支持修改属性（调岗改 `department`、晋升改 `level`），返回变更前后值与审计条目。
- FR-4.4 属性修改在内核进程内完成并立即对后续读生效，**不重启内核进程**（NFR-005 口径：进程 uptime 连续）。
- FR-4.5 修改不可变属性（如 `identity`）被拒绝，返回 `immutable_attribute`。

### 4.5 Experience 历史任务索引（R4）

- FR-5.1 Experience 结构为「任务索引条目列表」，每条含 `task_id`、`status`、`bound_at`、`artifact_refs`（可选）。
- FR-5.2 任务索引可追加与结转状态（`in_progress` / `done` / `pending_handover`），明细字段由任务 03 扩展，本任务只保证索引可挂接、可持久化、可被状态机守卫读取。
- FR-5.3 索引条目与身份档案同一条记录落盘，跨实例读回后条目一致（NFR-006：档案与产物绑定，不产生游离记录；`artifact_refs` 承载 git sha 与文档版本）。

## 5. 非功能约束落点

| 指标 | 本任务的落点 |
|---|---|
| NFR-004 可扩展性 | 属性目录配置文件 + `extension` 承载新增属性；新增属性有测试证明「只改配置不改代码」 |
| NFR-005 可维护性 | 属性修改与生命周期迁移均在内核进程内完成；演示记录给出修改前后 uptime 连续证据 |
| NFR-006 一致性 | 档案条目携带 `artifact_refs`（git sha + 文档版本）；持久化写入原子（临时文件 + 原子替换） |
| NFR-009 可观测性 | 每次迁移立即落盘并带 `at` 时间戳与 `reason`；拒绝必带原因码；状态可见延迟由「写盘即读回一致」保证（数值口径见 [nfr-baseline.md](../nfr-baseline.md) NFR-009） |

## 6. 验收标准与证据映射

| 验收项（任务 01） | 证据 |
|---|---|
| 生命周期全路径用例通过，每条合法迁移有测试 | `tests/test_lifecycle_state_machine.py` 正向用例逐条覆盖 8 条合法迁移 |
| 非法迁移被拒绝并记录原因码 | 同文件负向用例：`illegal_transition` / `terminal_state` / 守卫原因码 |
| 身份档案跨实例恢复（重启后读回十项属性） | `tests/test_restart_recovery.py` + `scripts/identity_restart_demo.py` 输出的重启前后档案比对日志 |
| 身份变更不触发微核重启（uptime 连续） | `tests/test_nfr_invariants.py` + 演示脚本的 uptime 对比段 |
| 十项属性持久化且经历可追溯 | `tests/test_identity_model.py` / `test_identity_registry.py` + 存储 schema（`docs/issue-8/plan.md` §4） |

## 7. 待决事项

- 持久化引擎按 ADR-0002 在实现阶段落定为「进程内 JSON 文件存储（原子替换）」，不含外部服务。若任务 05 的检查点设计需要改为嵌入式库，由任务 05 负责人协商调整，本任务不改十项属性的 schema 字段名。