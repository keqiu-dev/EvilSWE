# Issue #34 方案设计：需求分析构件

| 属性 | 内容 |
|---|---|
| Issue | #34 |
| 上游 | [spec.md](./spec.md)、[todo/13-task13-requirements-analysis.md](../../todo/13-task13-requirements-analysis.md) |
| 架构依据 | [ADR-0001](../adr/ADR-0001-microkernel-boundary.md)（构件落位）、[ADR-0005](../adr/ADR-0005-blackboard-context.md)（对话通道复用）、[ADR-0009](../adr/ADR-0009-promotion-model-allocation.md)（模型档位，本任务只保留 seam） |
| 版本 | v1.0（2026-12-21） |

## 1. 总体结构

```
config/requirements-analysis.json     # 规则目录单一真值（线索词 / 推测规则 / 歧义标记 / 冲突模态 / 缺失维度 / 非功能类目 / 量化阈值模式 / 验收模板）
src/evilswe/requirements/
├── constants.py   # 命名空间、ID 前缀与形态、条目类别/状态、原因码不变量、配置默认路径
├── errors.py      # RequirementsError + 稳定原因码闭集（NFR-003：异常附原因码与依据）
├── catalog.py     # 配置加载与结构校验（失败关闭：缺段/类型错/空规则即拒绝）
├── model.py       # 条目模型（需求/假设/澄清项/验收条件/验收示例/文档）与校验、checksum、ID 生成
├── analyzer.py    # RE-002 明确需求 / RE-003 推测假设 / RE-004 歧义·冲突·遗漏 / RE-006 分类
├── dialogue.py    # RE-005 业务场景澄清提问（经黑板用户对话通道）
├── acceptance.py  # RE-008 验收条件 + 验收示例（成对）
├── store.py       # 自持命名空间（同库 evilswe-state.json）+ tmp/fsync/os.replace 原子写
├── manager.py     # 文档组装 / 落库 / 渲染 / 修订输入（RE-007）/ 完整性统计
└── __init__.py    # 公共导出
```

调用关系单向：`manager → analyzer / acceptance / dialogue / store / model / catalog`。
对既有构件**只调用公共 API**：`blackboard`（`request_user_decision` / `add_user_discussion` /
`chat_view`）、`persistence`（同库文档读写与原子写纪律）、`model`（可选注入的权限核验 seam，
默认不调用、不消耗配额）。既有微核源码零改动（NFR-004；唯一例外见 §7）。

## 2. 数据模型（四个命名空间）

| 记录 | 命名空间 | 关键字段 | 防半写 |
|---|---|---|---|
| 需求文档 `reqdoc_*` | `requirements_documents` | document_id、version、version_history、source、items（需求条目）、assumptions、issues、acceptance（criteria/examples）、dialogue（dialogue_id / space_id / asked / answered / pending 摘要镜像）、classification、nfr_policy、generated_at | checksum |
| 对话流 `reqdlg_*` | `requirements_dialogue` | document_id、space_id、user、questions[]（issue_id/kind/question/body/message_id/seq/at）、answers[]（issue_id/answer/message_id/seq/at）、summary（asked/answered/pending） | checksum |
| 修订输入 `revreq_*` | `requirements_revisions` | revision_id、document_id、base_version、feedback、affected_requirement_ids、target（`task-14`）、status（`pending_versioning`） | checksum |

检查点 / 任务 / 产物 / 工作记录与 github、memory、context 命名空间**原样保留**：本构件自带
`requirements_*` 命名空间，`RequirementsStore` 复用 `JsonPersistenceStore.load_document()` 的
schema 校验与原子写纪律。

条目类别与状态闭集：`functional` / `non_functional`；需求状态 `confirmed` / `hypothesis`；
澄清项类别 `ambiguity` / `conflict` / `gap`；澄清状态 `pending` / `clarified`。

## 3. 关键流程

### 3.1 一句话输入 → 分析结果（RE-002/003/004/006）

1. `analyze(statement)`：先按 `clause_separators` 切分子句（空串/纯空白 → `requirements_empty_input`）。
2. **明确需求（RE-002）**：子句含 `explicit_cues` 任一命中即为一条功能需求，`status=confirmed`、
   `trace_id=REQ-00N`、`source_clause` 保留原文；同一子句重复不重复登记（幂等去重）。
3. **潜在需求（RE-003）**：`latent_rules` 逐条匹配触发词；命中即登记假设条目，字段含
   `assumption=true`、`basis`（推测理由：触发词 + 输入缺口）、`verify_by`（待验证项）、
   `question`。**无 basis 的假设不得登记**（NFR-003 硬约束，校验层拒绝）。
4. **歧义/冲突/遗漏（RE-004）**：
   - 歧义：子句含 `ambiguity_markers` 且未给出量化阈值 → `ambiguity` 项（同一子句已由非功能
     量化口径歧义覆盖时不再重复登记）；
   - 冲突：`conflict_topics` 同一主题在两子句里分别命中 `conflict_modals.positive` 与 `negative`
     → `conflict` 项（引用两条子句）；
   - 遗漏：`expected_aspects` 的线索词全篇未命中 → `gap` 项（引用维度名）；
   - 未归类子句：既未命中 `nfr_rules` 线索词、也未命中 `explicit_cues` 且未被上述歧义覆盖的
     子句**不静默丢弃**，登记 `ambiguity` 项留痕（`subject=未归类子句`、
     `requirement_ref=document`、`clauses=[子句原文]`），待业务确认是否属于功能需求。
   每项生成业务场景澄清问题，并附`basis`（为什么判定为歧义/冲突/遗漏/未归类）。
5. **分类（RE-006）**：命中 `explicit_cues` 的明确需求子句归 `functional`；命中 `nfr_rules`
   线索词的子句归 `non_functional`（带 `nfr_code`/`nfr_name`）；两类线索均未命中的子句按上条
   登记歧义项留痕（若全篇无任何可归类条目仍 fail-closed `requirements_no_explicit_item`）。
   非功能项抽 `quantifier_pattern`：
   - 命中 → `quantified` 取**用户原文片段**（`quantified_from="user_input"`）；
   - 未命中 → `quantified=None` + `quantified_from=None`，并登记 `ambiguity`（目标项目量化口径缺失）。
   **不预置 EvilSWE 自身基线数值**：本模块源码与配置不含任何阈值常量，`nfr_policy="target_project_only"`。

### 3.2 澄清对话（RE-005）

`RequirementsDialogue(blackboard, space_id, user, clock=None)`：

1. `ask(issue)` / `ask_many(issues)` 逐条经 `blackboard.request_user_decision(...)` 发布
   （`blocked_reason="requirements_clarification"`、`waiting_on=<user>`、
   `attempted_paths=["规则目录线索命中", "需求原文分句判定"]`）——三要素齐备（NFR-009 延伸）。
2. `answer(issue_id, answer)` 经 `blackboard.add_user_discussion(...)` 记录用户答复，条目转 `clarified`；
   空答复拒绝（`requirements_empty_answer`）。
3. 对话留痕落在 `requirements_dialogue` 记录：`questions[]` / `answers[]` / `summary`
   （asked / answered / pending），文档 `dialogue` 字段镜像同一摘要；**无回复保持 `pending`**，不阻塞
   文档产出（对话流留痕即证据，M3 判据 ② 的前半段）。`manager.open_dialogue(document_id)` 幂等：
   同一文档已有对话记录时复用既有记录，不重复发问、不堆积 `reqdlg_*` 记录。
4. 黑板未注入 → `RequirementsError(requirements_dialogue_unavailable)`；不做静默降级（RE-005 是验收项）。

### 3.3 验收条件与示例（RE-008）

`build_acceptance(items, catalog)`：每条需求生成**一条验收条件 + 一条验收示例**（一对一）：

| 需求类别 | 验收条件 then | 验收示例 |
|---|---|---|
| `functional` | 可观测结果（含需求摘要） | 输入 = 原文子句，期望输出 = 完成并返回可观测结果 |
| `non_functional`（已量化） | 观测值满足用户给出的量化阈值 | 输入 = 量化口径与阈值，期望 = 观测值达标 |
| `non_functional`（未量化） | 阈值待澄清（不预置基线） | 输入 = 缺失量化口径，期望 = 待澄清后再验收 |

非功能未量化项的 `measurable=False`，配套澄清项存在（歧义/遗漏），保证「不预置基线」可核验。
`pair_count` 必须满足 `criteria == examples` 且逐条 `example.criterion_id` 命中，漂移即报错。

### 3.4 文档组装与追溯（NFR-002 / NFR-006）

`RequirementsManager.analyze(statement)`：

1. `analyzer.analyze` → 条目集合；`acceptance.build_acceptance` → 验收集合；
2. 组装文档：`document_id=reqdoc_<32hex>`、`version="v1.0"`、`version_history=[{v1.0, initial_analysis}]`、
   `nfr_policy="target_project_only"`、`trace`（需求→假设/澄清项/验收条件的反向索引）；
3. 追溯校验（`verify_traceability`）：每条需求有 `trace_id`、假设有 `requirement_ref` + `basis`、
   澄清项有 `requirement_ref`（`document` 作用域除外）、验收条件有 `requirement_ref`、示例有 `criterion_id`
   → **游离条目 0**；
4. `store.put("requirements_documents", document_id, doc)`（checksum 校验 + 原子写），返回文档；
5. `render_markdown(doc)`：章节「需求条目 / 待验证假设 / 歧义·冲突·遗漏 / 验收条件与示例 / 版本」，
   供演示与任务 14 的版本管理对象读取。

### 3.5 敏捷修订输入（RE-007 输入侧）

`build_revision_input(document_id, feedback)` → `revreq_*` 记录：`base_version`、`feedback`、
`affected_requirement_ids`（需求文本与反馈的线索词交集）、`target="task-14"`、`status="pending_versioning"`。
**只产出修订输入，不改版本**（版本管理与影响分析归任务 14）。

## 4. 失败关闭与错误路径

| 场景 | 原因码 |
|---|---|
| 空输入 / 仅空白 | `requirements_empty_input` |
| 无明确需求可提取（全是语气词，无线索词） | `requirements_no_explicit_item` |
| 黑板通道未装配（RE-005 不可用） | `requirements_dialogue_unavailable` |
| 未登记澄清项即回答 | `requirements_unknown_issue` |
| 澄清答复为空 | `requirements_empty_answer` |
| 假设缺依据（NFR-003） | `requirements_missing_basis` |
| 条目/文档结构非法、checksum 漂移、游离条目 > 0 | `requirements_invalid_record` |
| 配置缺失/结构非法/空规则 | `requirements_config_error` |
| 库文件写盘失败（原子写失败，旧库不被覆盖） | `requirements_store_error` |
| 文档/修订号不存在 | `requirements_not_found` |

## 5. 测试 seam（先红后绿，一竖切片一提交）

| 切片 | seam | 断言要点 |
|---|---|---|
| 1 | `RequirementsCatalog.load` / `RequirementsStore` | 配置必填段、类型与空规则 fail-closed；命名空间自持 + checksum + 原子写 |
| 2 | `RequirementsManager.analyze` 的 `items` | 一句话 → ≥1 条功能需求、trace_id 连续、幂等去重 |
| 3 | `analyze` 的 `assumptions` | 推测带 `status=hypothesis` + `basis` + `verify_by`；无依据不登记 |
| 4 | `analyze` 的 `issues` + `dialogue` | 歧义/冲突/遗漏各至少一条；未归类子句留痕；同子句歧义去重；提问经黑板（重复开启复用记录）；回答后 `clarified`；无回复 `pending` |
| 5 | `analyze` 的 `classification` | 功能/非功能分类、NFR 类目、量化阈值仅取自原文、缺失即歧义 |
| 6 | `acceptance` + 文档 | 验收条件与示例一对一；追溯 ID 齐备、游离 0；版本号与版本历史 |
| 7 | `build_revision_input` | 修订输入含 `base_version`/`target=task-14`/`pending_versioning`，不改原文档版本 |
| 8 | `test_requirements_no_kernel_change.py` | 零改核（白名单单点增列 `requirements`） |

## 6. 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 全量单测 | `python3 -m unittest discover -s tests -p "test_*.py"` | `Ran N tests`（N>0）且 `OK` |
| 新增需求单测 | `python3 -m unittest discover -s tests -p "test_requirements_*.py" -v` | 全部通过 |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| 静态检查 | `python3 scripts/check_undefined_names.py` | 退出码 0 |
| 演示 | `python3 scripts/requirements_demo.py` | 退出码 0；一句话 → 文档 + 验收条件证据 |
| CI | `sh scripts/ci_check.sh` | 16 步全绿，`CI 结果：PASS` |

## 7. 范围守卫

- 不实现需求版本管理与变更影响分析（任务 14）、架构设计（M4）、GitHub 侧需求关联（GH-010）。
- 不修改 `src/evilswe/{identity,soul,task,model,persistence,recovery,organization,blackboard,memory,context,handover,github}`
  源码（唯一例外：`organization/baseline.py` 的 `COMPONENT_DIRS` 单点增列 `requirements`）。
- 不扩展 `evilswe-state.json` 既有命名空间语义；需求构件自持 `requirements_*` 三个命名空间 + 原子写。
- 不预置任何 NFR 基线数值：量化阈值只能来自用户原文。