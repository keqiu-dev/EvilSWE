# Issue #30 方案设计：成员交接构件

| 属性 | 内容 |
|---|---|
| Issue | #30 |
| 上游 | [spec.md](./spec.md)、[todo/11-task11-member-handover.md](../../todo/11-task11-member-handover.md) |
| 架构依据 | [ADR-0004](../adr/ADR-0004-memory-layering.md)（个人/组织记忆分层交接）、[ADR-0007](../adr/ADR-0007-department-lead.md)（负责人职责再绑定）、[ADR-0001](../adr/ADR-0001-microkernel-boundary.md)（新增构件而非改核） |
| 版本 | v1.0（2026-12-21） |

## 1. 总体结构

```
src/evilswe/handover/
├── constants.py   # 触发类型/七类段落/流程状态闭集/进行中任务口径/告警码
├── errors.py      # HandoverError + 稳定原因码闭集
├── catalog.py     # config/handover-model.json 加载与结构校验（单一真值、fail-closed）
├── model.py       # 交接包/交接单结构校验、版本绑定（复用 persistence.validate_binding）、checksum
├── store.py       # 自持目录 handover-state.json + tmp/fsync/os.replace 原子写
├── manager.py     # trigger/pack/bind/transfer/confirm/record_first_item/check_zero_loss/authorize 门面
└── __init__.py    # 公共导出
```

调用关系单向：`manager → store/model/catalog`；对既有构件只调用公共 API——
`identity`（状态/属性/任务索引）、`task`（`list`）、`persistence`
（`ArtifactCatalog.list`、`CheckpointManager.load_latest`）、`memory`（`list`）、
`context`（`summarize`）、`blackboard`（`export_decisions` / `messages`）、
`organization`（`snapshot` 取未撤销对象 / `adjust` / `assign_lead`）。既有源码零改动
（NFR-004；唯一例外见 §7）。

## 2. 交接包七类内容项与采集来源

| 段落 | 采集来源 | 必需 |
|---|---|---|
| `design_decisions` | 黑板 `export_decisions`（结论 + `doc_version`/`git_sha`）+ 决策前同空间讨论/知识/评审消息渲染为判断依据 | 是 |
| `user_feedback` | 黑板 `user_participation` 消息（讨论 + 决策请求三要素） | 是 |
| `interface_contracts` | `ArtifactCatalog` 中 `kind ∈ interface_contract_kinds` 的契约文档（path + 版本绑定） | 是 |
| `in_progress_tasks` | `TaskRegistry.list(project, status ∈ in_progress_statuses)` + `CheckpointManager.load_latest` | 是 |
| `personal_memory` | `MemoryManager.list(personal, valid)` 过滤归属离岗成员 + 已校验组织记忆引用 | 是 |
| `context_summary` | `ContextManager.summarize` 逐进行中任务五段确定性摘要 | 是 |
| `permissions_todo` | 身份 `permission` + 组织成员/负责人岗位 + `pending_operations` + 离岗成员负责的任务 | 是 |

打包时逐段校验必需段落是否为空；缺失段落写入 `missing_sections`、`complete=false`，
并告警 `handover_incomplete_package`（不静默通过）。不完整交接包拒绝绑定新成员。

## 3. 流程状态机

```
triggered ──pack(完整)──▶ packed ──bind──▶ bound ──transfer──▶ transferred ──confirm──▶ confirmed
     │                      │                 │
     └──pack(缺失)──▶ incomplete ◀──零丢失缺失─┘
                         │
                         └──pack(补齐)──▶ packed
```

- 迁移闭集写在 `constants.FLOW_TRANSITIONS`，配置必须与之一致（不一致即 `handover_config_error`）。
- 每次迁移追加 `transitions[{from,to,at,actor,reason}]`，换人不打断追溯链（NFR-002）。
- 越序操作（未 bind 即 transfer、未 transfer 即 confirm、已 bind 再 pack）抛 `handover_invalid_state`。

## 4. 零丢失校验

`check_zero_loss(handover_id)` 以稳定引用键比对「实时来源集合 − 交接包集合」：

| 段落 | 键 |
|---|---|
| `design_decisions` | 决策消息 `message_id` |
| `user_feedback` | 用户参与消息 `message_id` |
| `in_progress_tasks` | `task_id` |
| `personal_memory` | 个人记忆 `entry_id` |

缺失非 0 → 写入 `record.zero_loss`（报告对象含 `sections`/`missing_count`/`missing_items`/`passed`）、告警 `handover_zero_loss`，`packed` 状态迁移为
`incomplete`；重新打包补齐后缺失归零。`pack` 默认执行一次比对，打包时缺失 0。

## 5. 权限移交与越权

`transfer` 顺序执行：

1. 新成员 `permission = 既有权限 ∪ 离岗成员权限`（`IdentityRegistry.update_attributes`）；
2. 组织岗位再绑定：把新成员并入原部门/小组；若离岗成员为负责人，先并入新成员
   → `assign_lead(new)` 留痕 `lead_history` → 移除旧成员；非负责人直接替换成员；
3. 离岗成员 `permission = []`（权限回收）。

权限读取失败 fail-closed、移交中途失败补偿回滚（不直穿原始异常、不留半移交）：

- `get_attributes` 读取失败抛 `handover_identity_unavailable`，不降级为空集
  （旧实现读取失败静默返回 `[]`，会令 `transfer` 变成「授予空集 + 回收旧成员」且无告警）；
- 组织快照读取（`_snapshot_organizations`）与授予新成员 / 组织再绑定 / 回收旧成员同处 `try` 内：
  任一阶段失败（`IdentityError`/`OrganizationError` 等）按快照补偿回滚已生效的身份权限与
  组织成员/负责人（回滚失败记入 `rollback_errors`；快照阶段失败时未发生写入、不执行回滚），
  写入 `handover_transfer_failed` 告警证据后，抛稳定原因码——
  身份侧 `handover_identity_unavailable`、组织侧 `handover_organization_sync_failed`、
  其它 `handover_transfer_failed`；
- 失败后交接单保持 `bound`、`transfer` 为空，不推进到 `transferred`。
- 未装配 `IdentityRegistry` 时**不执行**移交：授予/回收无处落地，旧实现跳过两步却照写
  `transfer` 证据并迁移 `transferred`（旧成员权限仍在、新成员为空）——假成功。现于权限读取前
  fail-closed 抛 `handover_identity_unavailable`（阶段 `require_identity_registry`），
  保持 `bound` 并留 `handover_transfer_failed` 告警证据。
- 组织对象遍历**只取未撤销（active）对象**（`organization_manager.snapshot()`）：
  撤销只改 `status`、不清成员表，按全量遍历会对已撤销对象调 `adjust`/`assign_lead` 抛
  `already_revoked`，使移交必然失败；快照（回滚依据）、移交、`permissions_todo` 采集三处同口径。

`authorize(handover_id, worker, permission)`：移交/确认完成后离岗成员一律拒绝
（告警 `handover_legacy_permission_denied`），其余身份按权限清单校验；拒绝抛
`handover_permission_denied`（AC-04 越权用例）。

## 6. 版本绑定、原子写与计时

- 交接包 `binding = {git_sha, doc_version}` 经 `persistence.validate_binding` 校验
  （NFR-006）；`checksum = sha256(packed_at + sections + binding + missing_sections)`，
  读取路径复核 `packed_at` 格式与时区后按同口径重算，半写/漂移抛 `handover_checksum_mismatch`
  （打包时间属交接包自身字段，未覆盖时可被改而无任何校验）。
- 存储不复用 `evilswe-state.json` 命名空间（扩展 `NAMESPACES` 等于改核），改用组织构件
  同款自持目录 + `tmp + fsync + os.replace` 原子写。
- 计时用注入时钟：`confirm` 记录 `confirmed_at`，`record_first_item` 记录首个工作项
  `ref/at`，`elapsed = at - confirmed_at`；`elapsed > accept_limit_minutes*60` 即
  `handover_accept_timeout` 告警；时间倒流抛 `handover_timing_unavailable`。
- 首个工作项留证**只记一次**：`acceptance.first_item` 非空时再次调用 `record_first_item`
  抛 `handover_invalid_state`（拒绝重录），防止后一次记录静默覆盖首次达标证据、改写
  NFR-010 追溯链。

## 7. 零改核

`organization/baseline.py` 的 `COMPONENT_DIRS` 单点增列 `handover`（唯一例外，与
memory/context 构件落地口径一致）；`tests/test_handover_no_kernel_change.py` 以该函数为
白名单唯一真值，仅允许该行增列。

## 8. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 多源采集缺项 | 配置声明必需段落；缺项即 `incomplete` 并告警，拒绝绑定 |
| 旧身份仍可操作 | 移交同时回收权限 + `authorize` 对被移交旧成员硬拒绝 + 越权用例 |
| 交接包半写/版本漂移 | 原子写 + checksum + 版本绑定 |
| 改核 | 只调公共 API + 零改核用例 + 白名单单点增列 |
| 计时不可测 | 注入时钟 + 边界/倒流用例 |

## 9. 采集与读取口径硬化

- 接口约定采集**无条件按 `task_id` 收窄**到本次交接的进行中任务：无进行中任务时该段为空
  （旧实现 `if task_ids and ...` 在空集合时旁路过滤，会把他任务契约收进交接包）。
- 身份 ID 类型校验前置于「是否装配 `IdentityRegistry`」判断：未装配时非字符串
  `worker_id` 抛 `handover_invalid_worker`，不再以 `AttributeError` 泄漏内部异常。
- 检查点读取失败的宽泛异常不再静默吞掉：落 `evilswe.handover` WARNING
  （`handover_checkpoint_unreadable`），打包继续但留告警；当前任务项写入显式不可读标记
  `checkpoint: {"unreadable": true, "cause": <原因>}`，不再与「无检查点」的 `null` 同形。
- 读取路径 `validate_record` 增加状态-证据一致性校验：`packed/incomplete/bound/transferred/confirmed`
  分别要求 `package`/`transfer`/`acceptance` 已落库，缺失即 `handover_invalid_package`。
  证据必须是**非空对象**：`transfer={}` / `acceptance={}` 等空对象同样拒绝；
  任何已落库的证据对象为空或非对象即 `handover_invalid_package`。
- 接手确认的经验追加（`append_experience`）失败不再静默吞：落
  `evilswe.handover` WARNING（`handover_experience_append_failed`），确认照常完成
  （副作用不阻断状态迁移，但必须有留痕）。
- 权限读取 fail-closed：`_identity_permissions` 捕获 `IdentityError` 后抛
  `handover_identity_unavailable`（不再静默返回空集）；移交任一写入/组织同步失败
  按快照回滚身份权限与组织成员/负责人、留 `handover_transfer_failed` 告警证据，
  抛稳定原因码并保持 `bound` 状态不推进。