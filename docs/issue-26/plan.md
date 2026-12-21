# Issue #26 方案设计：面向任务的上下文管理（ADR-0005 方案 A 落地）

| 属性 | 内容 |
|---|---|
| Issue | #28（前序同任务 #26：需求/方案沿用 #26 评审结论，PR #27 由 #28 承接验收与合入） |
| 上游 | [spec.md](./spec.md)、[todo/10-task10-context-management.md](../../todo/10-task10-context-management.md) |
| 架构依据 | [ADR-0005](../adr/ADR-0005-blackboard-context.md)（任务上下文 = 事件流按任务切片投影；上下文装配按任务重放）、[ADR-0004](../adr/ADR-0004-memory-layering.md)（记忆召回为上下文取数源、单库多命名空间与原子写纪律） |
| 版本 | v1.0（2026-12-19） |

## 1. 总体结构

```
src/evilswe/context/
├── constants.py   # 区块名闭集/快照 ID 形态/context_snapshots 命名空间/默认预算与 top-20
├── errors.py      # ContextError + 稳定原因码闭集（含 context_cross_project_denied）
├── catalog.py     # config/context-model.json 加载与结构校验（单一真值）
├── model.py       # 任务上下文/快照结构校验、checksum、绑定版本比对（复用 persistence.validate_binding）
├── store.py       # context_snapshots 命名空间存储（同库文件 + tmp/fsync/os.replace 原子写）
├── manager.py     # assemble/snapshot/rebuild/summarize 门面（多源取数→裁剪→快照→摘要）
└── __init__.py    # 公共导出
```

调用关系单向：`manager → store/model/catalog`；对既有构件只调用公共 API 与常量
（`memory.MemoryManager.recall`、`blackboard.BlackboardManager.task_view/export_decisions`、
`blackboard.BlackboardManager.record_decision`、`persistence.ArtifactCatalog.list`、
`persistence.JsonPersistenceStore.load_document`、
`organization.baseline.is_component_path`），既有源码零改动（NFR-004；唯一例外见 §8）。
任务归属查询经构造参数 `task_registry`/`task_lookup` 注入（`TaskRegistry.get` 返回任务
`project`），缺失或不可解析一律 fail-closed。

## 2. 组装流水线（assemble）

```
assemble(task_id, recall_context=None)
  → 边界校验：project 必填；recall_context.project ≠ 绑定 project 即抛
    ContextError(context_cross_project_denied)；再校验 task_id 归属项目
    （task_registry/lookup 缺省/查询失败/项目不一致一律拒绝），拒绝先于任何取数
    （越权路径不产生部分上下文）
  → memories  ：memory.recall(recall_context, top_k=20)（默认排除非 valid；
    obsolete.exclude_invalid_memory=false 时保留非 valid，obsolete 清单/stats 同步为 0）
  → 黑板单次取数：一次遍历各空间消息，供事件投影/决策导出复用（不重复读取）
  → task_events：用同一次取数按任务回放事件流（ADR-0005 方案 A）
  → decisions ：从同一次取数按 decision_record + 任务关联（refs.task_id /
    payload.task_id 命中）导出（与 export_decisions 同形），basis = 决策消息前
    同空间最近一条 discussion/knowledge_share 的渲染文本（确定性重放，无模型参与）
  → documents：artifacts.list(task_id) 过滤 kind ∈ 文档类闭集
  → 过期识别：include_invalid 全量审计（top_k = 记忆总数，不复用 top-20 窗口）
    差集 → invalid_memories；documents 绑定（doc_version/git_sha）落后当前基线
    → stale_documents；均标记 obsolete、按配置默认排除
    （说明：默认口径下 valid top-20 与全量审计分两次 recall——任务 09 recall 的
    去重/排序语义以 valid 集合为输入，若合并为单次 include_invalid 召回，失效条目
    可能先占去重键/窗口而改变召回结果；代价与缓解见 §11）
  → 裁剪：预算 catalog.budget.total_entries；按 pruning.order（默认
    memories→task_events→documents）从尾部裁减，decisions 硬保留
  → 输出 TaskContext（四区块 + binding + obsolete 清单 + stats + checksum）
```

- 四区块结构（`blocks`）：`decisions`（结论 + `basis` 判断依据 + `doc_version`/`git_sha`
  版本绑定，NFR-006 游离决策 0——决策全部带绑定才可入上下文）、`task_events`（seq/kind/
  actor/at/text 事件流）、`memories`（召回条目含层/来源/范围/状态）、`documents`
  （任务文档产物含绑定版本）。
- `checksum`：对组装内容（不含 generated_at）规范化 JSON 序列化取 sha256，随快照落盘，
  重建时复算比对（半写/漂移即回落 reassemble）。

## 3. 快照与跨会话重建（snapshot / rebuild）

- 存储：`context_snapshots` 命名空间与 `checkpoints` 同库（`evilswe-state.json`）。
  `JsonPersistenceStore.NAMESPACES` 固定四命名空间且 `_require_namespace` 拒绝未知空间，
  故 context 自带 `ContextSnapshotStore`（与 memory 的 `MemoryStore` 同模式）：读取复用
  `JsonPersistenceStore.load_document()`（沿用 schema 校验与空文档形态），写入沿用同一
  原子写纪律（同目录 tmp + `fsync` + `os.replace`），既有模块零改动。
- `snapshot(task_id, checkpoint_id=None)`：先组装，快照记录
  `{schema_version, snapshot_id: ctxsnap_<12 位序号>, seq, task_id, checkpoint_id, project,
    binding, checksum, context, created_at}` 校验后落盘；序号按库内最大 seq 递增。
  传入 `checkpoint_id` 时校验其存在于 `checkpoints` 命名空间且 `task_id` 与快照一致，
  引用的检查点缺失/归属不一致抛 `context_invalid_context` 且不写快照（任务 05 通道
  引用完整性；`checkpoint_id=None` 时不要求关联）。
- `rebuild(task_id)`：取该任务最新快照（seq 最大）→ 校验（结构、checksum、project 归属、
  task_id 一致）→ 通过即 `source=snapshot`；缺快照或校验失败 → 回落 `assemble`
  （`source=reassembled`，可观测）。任务 06 恢复流程消费本入口。
- 写失败时旧库不覆盖、临时文件必删（`finally` 清理），不产生半写记录（NFR-006）。
- 并发前提与持久化构件一致：单机单租户（OPC）、同库写入按单进程串行（nfr-baseline §1）。

## 4. 过期识别（obsolete）

| 来源 | 判据 | 处置 |
|---|---|---|
| 记忆 | `status != valid`（`expired`/`superseded`） | 默认不进入上下文；`obsolete.invalid_memories` 留清单（含状态） |
| 文档 | 绑定 `doc_version` ≠ 当前基线 `doc_version` 或 `git_sha` ≠ 当前 `git_sha` | 标记 `obsolete` 并默认排除；`obsolete.stale_documents` 留清单（含实际绑定） |
| 决策 | — | 不排除：决策是已决事实，绑定版本随条目呈现（供摘要与复核） |

判据开关由 `config/context-model.json` 的 `obsolete` 段声明（`exclude_invalid_memory` /
`exclude_stale_document`），改配置即改口径（NFR-004）。

## 5. 项目边界（NFR-008）

- `ContextManager` 构造时绑定单一 `project`（由内核调度装配当前会话项目传入）。
- `assemble` 的 `recall_context.project` 缺省补绑定值；显式给出且不一致即抛
  `ContextError(context_cross_project_denied)`；同时按注入的任务查询校验 `task_id`
  归属项目（project 一致但任务属于他项目同样拒绝）——拒绝先于任何取数，越权路径不
  产生部分上下文（不写快照、不返回半成品）。`rebuild` 采用快照前同样先绑定校验
  `_require_project()` 与任务归属。
- 任务关联决策写入：黑板 `record_decision(..., task_id=)` 兼容扩展可写
  `refs.task_id`（既有调用零改动）；`ContextManager.record_decision` 在校验任务归属后
  经该正式 API 写入，决策进入对应任务 `decisions` 区块（带 basis/版本绑定）。
- 记忆召回的跨项目隔离由 `MemoryManager.recall` 的 scope 校验双保险（项目层
  `scope_id == context.project` 才放行）；黑板决策/事件按任务切片，他项目快照在
  `rebuild` 校验 `project` 归属后**拒绝采用（抛错，不回落组装）**——回落组装
  会用本会话重读他项目任务的黑板事件，本身就是越权路径。

## 6. 新成员摘要（summarize）

确定性模板（五段固定，段落名由 `summary.sections` 声明，渲染无模型参与、可复算）：

| 段 | 来源 |
|---|---|
| 目标 | `task_events` 中 `task_published` 的 title（无则「（黑板未见任务发布消息）」） |
| 进展 | 最近一条 `progress_report` 的进度与备注 |
| 关键决策 | `decisions` 全量（结论 + 版本绑定 + 判断依据摘录），硬保留保证完整 |
| 待办 | `result_publication` 未出现 → 「成果未发布」；出现 → 列最近评审结论（`review_feedback`） |
| 未决问题 | `user_participation(role=decision_request)` 的阻塞原因/等待对象/已尝试路径 |

`summarize(context=None, task_id=None)`：输入已组装上下文（或现场组装），输出
`{text, sections}`；任务 11 交接包消费该产物（NFR-010 ≤10 min 接手）。

## 7. 配置（config/context-model.json）

| 段 | 声明 | 校验 |
|---|---|---|
| `recall` | `top_k`（默认 20） | 正整数 |
| `blocks` | 四区块声明的 `priority` | 四区块齐备；`decisions` 优先级最高 |
| `pruning` | `keep_decisions`、`order` | `keep_decisions` 必须为 true（验收要求决策丢失 0，关闭即配置错误 fail-closed）；`order` 为其余三区块的排列 |
| `budget` | `total_entries` | 正整数；超预算才触发裁剪 |
| `obsolete` | `exclude_invalid_memory`、`exclude_stale_document` | 布尔 |
| `boundary` | `project_isolation` | 必须为 true（NFR-008 项目边界恒开、不可配置关闭；置 false 即配置错误 fail-closed） |
| `summary` | `sections` | 五段齐备（目标/进展/关键决策/待办/未决问题） |
| `document_block` | `document_kinds` 文档类闭集 | 非空列表（如 spec/plan/task/doc/design） |

## 8. 零改核与唯一例外

- 既有微核源码零改动（NFR-004）；新增落位 `src/evilswe/context/`。
- **唯一例外**：`organization/baseline.py` 的 `COMPONENT_DIRS` 增列 `"context"`——
  该常量是零改核白名单的唯一真值来源（memory 构件落地时的审查修复先例 6d989f6
  「零改核白名单集中到共享基线并纳入 memory 构件」，blackboard 落地时同理）；不增列则
  `src/evilswe/context/` 新增会被零改核门禁误判为改核。仅此一处、语义为「新增构件
  落位声明」，不改任何既有逻辑。
- **公共 API 兼容扩展**：黑板 `record_decision` 新增可选参数 `task_id=None` 并在
  传入时写入 `refs.task_id`（既有 5 参调用行为不变），`export_decisions` 暴露
  `task_id` 字段；上下文层 `record_decision` 借此完成任务关联决策写入。

## 9. 测试 seam

| seam | 用例文件 | 断言面 |
|---|---|---|
| `ContextCatalog.from_dict/load` | `test_context_assembly.py` | 缺省路径加载、配置结构校验、keep_decisions/project_isolation 关闭即拒、order 非法即拒、非法 task 原因码 |
| `ContextManager.assemble` | `test_context_assembly.py` | 四区块齐备、top-20 消费、拒绝路径无部分上下文 |
| 裁剪硬保留 | `test_context_decisions.py` | 预算压力下决策 0 丢失、basis/绑定齐备 |
| `snapshot/rebuild` | `test_context_snapshot.py` | 同库跨实例重建、checksum 校验、检查点引用完整性（缺失/跨任务拒绝）、缺快照回落 reassemble |
| 过期识别 | `test_context_obsolete.py` | 失效/被取代记忆与旧版本文档排除并留 obsolete 清单 |
| 项目边界 | `test_context_boundary.py` | 跨项目请求 100% 拒绝（抛错 + 无快照写入） |
| `summarize` | `test_context_summary.py` | 五段齐备、确定性（同输入同输出）、可读性字段非空 |
| `git diff` 基线 | `test_context_no_kernel_change.py` | 仅 `src/evilswe/context/` 新增 + 白名单单点增列 |
| 未定义名静态门禁 | `test_check_undefined_names.py`、`scripts/check_undefined_names.py` | 零依赖 AST 拦截未定义名；仓库当前零命中 |

## 10. 关键设计决策

| 决策 | 选项 | 选择 | 理由 |
|---|---|---|---|
| 上下文组织 | 事件重放 / 组装快照 | 组装快照 + 源可追溯 | ADR-0005 方案 A：投影按任务切片，快照服务跨会话；纯重放无法承载记忆区块 |
| 快照存储 | 新库 / 复用持久化新命名空间 | `context_snapshots`（同库） | 任务 05 通道与原子写纪律现成；与 memory 落地同模式（NAMESPACES 闭集 → 自带 store） |
| 决策保留 | 等权裁剪 / 高优先 + 硬保留 | 硬保留（丢失 0） | 验收明确决策条目丢失 0；`keep_decisions=false` 直接判配置错误 |
| 摘要生成 | 调模型 / 确定性模板 | 确定性模板 | 本任务不做模型调用（任务 04）；模板可复算、可测 |
| 判断依据来源 | 决策消息新增字段 / 事件流重放摘录 | 重放摘录（`basis`） | 黑板消息不可变（ADR-0005），不改既有消息模型；按 seq 确定性取决策前最近一条讨论/知识共享 |
| 过期判据 | 只看状态 / 状态 + 绑定版本比对 | 状态（记忆）+ 绑定（文档） | 记忆有效性以 status 表达（任务 09 口径）；文档以绑定落后基线表达；决策是已决事实不排除 |

## 11. 风险与缓解

见 [spec.md §5](./spec.md#5-风险与缓解)；新增工程风险为「越权组装产生部分上下文」，
由拒绝先于取数 + `test_context_boundary.py` 用例覆盖。另记两项实现取舍：
① 默认配置下 `assemble` 对 `memory.recall` 取数两次（valid top-20 + include_invalid
全量审计），换取任务 09 召回去重/排序语义不变；若后续 10k 条目下召回成本成为瓶颈，
由记忆构件提供「valid top-20 + invalid 审计」合一 API 后再收敛（NFR-004 不改核口径）；
② `checkpoint_id` 引用完整性只做存在性与任务归属校验，不反向修改检查点记录。
