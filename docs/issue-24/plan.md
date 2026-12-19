# Issue #24 方案设计：五层持久化记忆（ADR-0004 方案 A 落地）

| 属性 | 内容 |
|---|---|
| Issue | #24 |
| 上游 | [spec.md](./spec.md)、[todo/09-task9-memory-layering.md](../../todo/09-task9-memory-layering.md) |
| 架构依据 | [ADR-0004](../adr/ADR-0004-memory-layering.md) §9（单库多命名空间、ACL 存储层强制、状态字段表达有效性）、[ADR-0005](../adr/ADR-0005-blackboard-context.md)（黑板消息→记忆沉淀通道） |
| 版本 | v1.0（2026-12-19） |

## 1. 总体结构

```
src/evilswe/memory/
├── constants.py   # 五层/状态闭集/来源类型/命名空间/ID 形态/召回默认值
├── errors.py      # MemoryError + 稳定原因码闭集
├── catalog.py     # config/memory-model.json 加载与结构校验（单一真值）
├── model.py       # 条目校验、层级↔范围映射、去重键（复用 persistence.validate_binding）
├── store.py       # 五命名空间存储（同一库文件 + tmp/fsync/os.replace 原子写）
├── manager.py     # 四类写入通道、分层召回、冲突识别/标记、失效管理
└── __init__.py    # 公共导出
```

调用关系单向：`manager → store/model/catalog`；对既有构件只调用公共 API 与常量
（`persistence.JsonPersistenceStore`/`validate_binding`/`WorkRecordLog`/`ArtifactCatalog`、
`blackboard.*`、`identity.clock.utc_now`），既有源码零改动（NFR-004）。

## 2. 存储：单库多命名空间

- `persistence.JsonPersistenceStore` 的 `NAMESPACES` 固定为
  `tasks/artifacts/work_records/checkpoints`，且 `_require_namespace` 拒绝未知空间。
  因此 memory 自带 `MemoryStore`：仍用同一库文件 `evilswe-state.json`，读取经
  `JsonPersistenceStore.load_document()`（沿用其 schema 校验与空文档形态），
  写入沿用同一原子写纪律（同目录 tmp + `fsync` + `os.replace`）。
- 五层各一命名空间：`memory_personal` / `memory_group` / `memory_department` /
  `memory_project` / `memory_organization`；`_require_namespace` 只接受这五个，
  其它（含既有 `tasks` 等）一律 `memory_invalid_namespace`。
- **归属在存储层强制**（ADR-0004 §9）：`put`/`put_many` 校验「条目层级 → 配置声明的
  命名空间」一致，越层写入抛 `memory_namespace_mismatch`——ACL 不依赖查询层过滤。
- 写失败时旧库不覆盖、临时文件必删（`finally` 清理），不产生半写记录（NFR-006）。
- 并发前提与持久化构件一致：单机单租户（OPC）、同库写入按单进程串行；跨进程并发写同一库文件
  不在本任务范围（与 `persistence` 既有设计同口径，nfr-baseline §1）。

## 3. 条目模型

| 字段 | 说明 |
|---|---|
| `entry_id` | `m_<32 hex>`，缺省生成 |
| `layer` / `scope` | 五层之一；`scope.kind` 必须等于该层配置的 `scope_kind`（personal→worker、group→group、department→department、project→project、organization→organization） |
| `content` | 非空正文（去首尾空白） |
| `topics` | 主题标签，冲突识别用（辅助判据） |
| `source` | `{kind, ref, ...}`：`kind` ∈ 六类来源闭集，`ref` 非空（可追溯） |
| `status` | `valid` / `expired` / `superseded` |
| `binding` | `git_sha`（40 hex）+ `doc_version`，直接复用 `persistence.model.validate_binding`（NFR-006 单一口径） |
| `verified` / `shareable` | 组织记忆跨项目准入（默认 `false`，仅 `verified` 进默认召回） |
| `superseded_by` / `conflict` / `history` | 取代关系与留痕（`create`/`expire`/`supersede`/`conflict_flag`） |

时间戳要求带时区的 ISO-8601（naive 时间不可与内部 UTC 比较，直接拒绝）。

## 4. 四类写入通道

| 通道 | API | 挂接主体 | 绑定来源 |
|---|---|---|---|
| 个人 | `settle_from_work_record(record, worker_id)` | `worker_id` | 调用方或 manager 默认 |
| 小组/部门 | `settle_from_blackboard_message(message, space)` | `space.source_object_id` | 黑板 `refs.doc_version`/`git_sha`（正式决策天然齐备） |
| 项目 | `link_project_artifact(artifact, project_id)` | `project_id` | 产物记录 `git_sha`/`doc_version` |
| 组织 | `register_organization_experience(content, actor, verified=…)` | `organization` | 调用方或默认 |

黑板沉淀映射由配置声明：`decision_record`/`knowledge_share`/`result_publication`
→ `department`/`group`，实际层由空间类型决定（`space_kind_layer`：`group→group`，
`department`/`cross_department→department`）；其它消息类型（讨论/进度等）不沉淀，
调用即 `memory_invalid_entry`（避免把临时上下文写成长效记忆）。

## 5. 分层召回（top-20）

```
recall(context, top_k=20, include_invalid=False)
  → store.snapshot() 建内存索引（写操作使其失效）
  → 逐层过滤：status == valid（include_invalid 时放行）且 scope 命中
  → 合并去重（规范化 content 为键，冲突时保留层权重更高/更新者）
  → 稳定多趟排序：层权重降序 → created_at 倒序 → entry_id 升序
  → 截断 top_k → {entries, count, top_k, candidates, deduped, by_layer, excluded}
```

- 层权重（配置声明）：personal 5 > group 4 > department 3 > project 2 > organization 1
  ——越贴近当前执行主体越优先；统一排序保证任务 10 拿到的是跨层合并结果。
- 范围过滤：`worker` 只召回本人；`group`/`department` 需命中上下文成员；`project`
  跨项目默认拒绝（NFR-008）；`organization` 默认只召回 `verified` 条目。
- 返回结果带 `excluded` 统计（失效/越范围/未验证组织记忆），召回链路可观测。

## 6. 冲突识别与失效管理

- `detect_conflicts(recalled, current_design)`：`current_design` = 一个或多个
  `{doc_version, git_sha, topics}`；判据**全部由 `config/memory-model.json` 的
  `conflict` 段驱动**——`conflict.topic_field`（默认 `topics`）决定参与比对的主题字段，
  其交集决定比较范围；`conflict.primary_fields`（默认 `doc_version` + `git_sha`）为主判据，
  交集非空时逐项比较，**全部一致即不判冲突**，任一项不一致即冲突（故 `doc_version` 相同
  但 `git_sha` 变化同样判冲突）。设计侧未给出的主判据字段不参与比较，避免用缺省值误报。
- 每条条目至多记录一条冲突（命中首个不一致设计即止），避免同一经验被多条设计重复标记。
- `flag_conflicts(...)`：在检测基础上为命中条目写 `conflict` 标记（含 `hint`）并追加
  `conflict_flag` 留痕，返回提示载荷供 Worker 展示；不改写既有确认结论。
- `expire(entry_id, reason)` → `status=expired`；`supersede(entry_id, superseded_by)` →
  `status=superseded` + 反向指针（要求同层、替代条目存在）。两者都保留条目与
  `history`，物理删除未实现；默认召回只取 `valid`，审计可 `include_invalid=True`。

## 7. 性能

- 召回路径 = 「库文件解析（冷路径）→ 内存索引过滤 → 排序截断」。每次采样前调用
  `_invalidate()` 强制冷路径（含 JSON 解析），不做热缓存粉饰。
- 实测（1 万条、五层各 2000、40 次采样，Python 3.14）：p50 ≈0.33 s、P95 ≈0.35 s，
  预算 1.5 s（nfr-baseline §4），余量 ≥4×。
- 落库：`put_many` 按层批量写（每层一次原子替换），避免逐条 O(n²) 重写。

## 8. 测试 seam

| seam | 用例文件 | 断言面 |
|---|---|---|
| `MemoryCatalog.from_dict/load` | `test_memory_model.py` | 配置闭集一致性、非法配置拒绝 |
| `validate_entry` | `test_memory_model.py` | 三字段齐备、层级↔范围一致、绑定/状态/来源校验 |
| `MemoryStore.put/put_many/snapshot` | `test_memory_store.py` | 命名空间隔离、越层拒绝、同库互操作、原子写 |
| `MemoryManager.settle_*`/`link_*`/`register_*` | `test_memory_channels.py` | 四类通道端到端（真实 `WorkRecordLog`/黑板/`ArtifactCatalog`） |
| `MemoryManager.recall` | `test_memory_recall.py`、`test_memory_performance.py` | 分层合并、去重、top-20、范围过滤、时延 |
| `detect_conflicts`/`flag_conflicts`/`expire`/`supersede` | `test_memory_conflict.py` | 冲突正反例、失效排除与可追溯 |
| `git diff <base> -- src/evilswe` | `test_memory_no_kernel_change.py` | 仅 `src/evilswe/memory/` 新增 |

## 9. 关键设计决策

| 决策 | 选项 | 选择 | 理由 |
|---|---|---|---|
| 存储归属 | 扩展 `persistence.NAMESPACES` / memory 自带存储 | memory 自带 `MemoryStore`，共用同一库文件 | `NAMESPACES` 固定且 `_require_namespace` 拒绝未知空间；扩展需改既有模块，违背零改核 |
| 有效性表达 | 物理删除 / 状态字段 + 版本关系 | 状态字段 + 版本关系 | 任务 09「不物理删除，保留可追溯」；ADR-0004 §1 |
| 召回截断 | 逐层截断 / 合并后统一排序 | 合并后统一排序取 top-20 | 任务 10 需要跨层合并结果；逐层截断会丢失全局排序 |
| 冲突主判据 | 代码内写死版本字段 / 配置声明判据字段 | `conflict.primary_fields`（`doc_version` + `git_sha`）为主、`conflict.topic_field` 交集收窄范围，两者均来自配置 | NFR-006 绑定是既有事实源；判据字段由配置声明，改配置即改口径，不在代码内硬编码第二份清单（模型目录是单一真值）；全文语义比对引入不确定性且本任务不引入向量能力 |
| 组织记忆准入 | 全量召回 / 默认拒绝未验证 | 默认仅召回 `verified` | SRS §17.1.6 默认基线「已验证实践可复用」；细化留待增补说明 |

## 10. 风险与缓解

见 [spec.md §5](./spec.md#5-风险与缓解)；新增工程风险为「越层写入」，由存储层归属校验
与 `test_memory_store.py` 用例覆盖。