# Issue #26 需求文档：面向任务的上下文管理

| 属性 | 内容 |
|---|---|
| Issue | #28 · 完成任务 `todo/10-task10-context-management.md`（前序同任务 Issue #26，方案与实现由 PR #27 持续承载） |
| 里程碑 | M2 · 出口判据 ④ 的交接支撑项（新成员 ≤10 min 接手依赖上下文重建） |
| 需求来源 | [SRS v1.0 §5.4](../srs-v1.0.md)（上下文管理七项）、[milestones.md §2](../milestones.md) M2 判据 ④ 交接、AC-04 交接 |
| 非功能依据 | NFR-004（配置化不改核）、NFR-006（决策条目绑定版本、游离决策 0）、NFR-008（跨项目知识默认拒绝）、NFR-009（上下文变化可观测）、NFR-010（新成员摘要支撑 ≤10 min 接手，任务 11 验收口径） |
| 架构依据 | [ADR-0005](../adr/ADR-0005-blackboard-context.md)（方案 A：任务上下文 = 事件流按任务切片投影；正式决策从讨论流沉淀为带引用的可引用事件）、[ADR-0004](../adr/ADR-0004-memory-layering.md)（记忆分层与上下文获取的衔接） |
| 上游任务文档 | [todo/10-task10-context-management.md](../../todo/10-task10-context-management.md) |
| 前置依赖 | 任务 05 持久化（Issue #16 / PR #17）、任务 08 黑板（Issue #22 / PR #23）、任务 09 记忆（Issue #24 / PR #25），均已合入 `main` |
| 版本 | v1.0（2026-12-19） |

## 1. 目标

实现面向任务的上下文管理构件：按任务 ID 聚合「记忆召回 top-20 + 黑板事件流 + 任务文档 +
关键决策」形成分层任务工作上下文，支撑 SRS §5.4 七项要求：

1. **上下文组装**：消费任务 09 `MemoryManager.recall(context, top_k=20)`（默认排除非 valid）、
   任务 08 黑板 `task_view`（事件流）与 `export_decisions`（正式决策），按任务文档绑定
   （`doc_version` + `git_sha`）汇总为四区块分层上下文。
2. **关键决策保留**：决策条目（结论 + 判断依据 + 版本绑定）在裁剪中最高优先级、硬保留，
   预算压力下先裁其他区块，决策条目丢失 0。
3. **跨会话续作**：上下文快照写入持久化存储新命名空间 `context_snapshots`（与 `checkpoints`
   同库、同一原子写纪律），按 `task_id` 取最新快照重建，缺快照回落重新组装。
4. **过期识别**：失效/被取代记忆不进入默认上下文；文档/绑定版本落后于当前基线
   （旧 `doc_version` 或非当前 `git_sha`）的条目标记 `obsolete` 并默认排除。
5. **新成员摘要**：基于已组装上下文以确定性模板生成工作现状摘要
   （目标/进展/关键决策/待办/未决问题），不调用模型。
6. **项目边界**：组装按 `project` 隔离过滤，并在取数前校验 `task_id` 归属项目；
   跨项目记忆、跨项目任务与他项目快照默认拒绝（NFR-008，抛错留痕，越权路径不产生
   部分上下文）。

成功标准 = 跨会话重建完整 + 裁剪压力下决策丢失 0 + 越权请求 100% 拒绝 + 新成员摘要可读 +
`python3 scripts/check_docs.py` 退出码 0 + `sh scripts/ci_check.sh` 全绿（13 步，含零依赖未定义名静态检查）。

## 2. 范围

### 2.1 做

| 编号 | 工作项 | 出处 |
|---|---|---|
| R1 | `config/context-model.json`：区块来源、预算配比、优先级与裁剪顺序、决策硬保留、过期判据、项目隔离开关 | Spec Technical Approach、NFR-004 |
| R2 | `src/evilswe/context/{constants,errors,catalog,model,store,manager,__init__}.py` | Spec Affected Modules |
| R3 | `context_snapshots` 快照存储：与 `evilswe-state.json` 同库、tmp/fsync/`os.replace` 原子写、带 task_id 与 checksum | todo/10 §工作范围 3、ADR-0004 方案 A |
| R4 | 组装门面 `assemble/snapshot/rebuild/summarize`（多源取数 → 归一化 → 优先级裁剪 → 快照/重建 → 摘要） | todo/10 §工作范围 1~6 |
| R5 | 过期识别：`status != valid` 记忆与绑定落后文档标记 `obsolete` 并默认排除 | todo/10 §工作范围 4 |
| R6 | 项目边界：`project` 不匹配或 `task_id` 归属他项目即抛 `ContextError(context_cross_project_denied)`，拒绝路径无部分上下文 | todo/10 §工作范围 6、NFR-008 |
| R7 | `tests/test_context_*.py` 七类用例（组装/决策/快照/过期/边界/摘要/零改核） | Spec Acceptance Criteria |
| R8 | `scripts/context_demo.py`（跨两次会话重建演示）+ `scripts/check_undefined_names.py` + `ci_check.sh` 第 2/13 步与最后一步 + README/文档 | todo/10「输出」 |

### 2.2 不做（明确边界）

| 编号 | 排除项 | 承担任务 |
|---|---|---|
| X1 | 记忆存储/召回本体（只消费其 API） | 任务 09（已交付） |
| X2 | 交接包完整流程（摘要 + 快照是其核心内容） | 任务 11 |
| X3 | 模型调用与窗口格式化（组装结果为输入件） | 任务 04 |
| X4 | 修改既有构件既有语义（仅允许向后兼容公共 API 扩展：黑板 `record_decision` 可选 `task_id`，既有调用零改动；以及零改核白名单 `organization/baseline.py` 的 `COMPONENT_DIRS` 单点增列 `context`，与任务 09 纳入 memory 的先例同口径） | NFR-004 |
| X5 | 语义检索 / 向量召回 / 模型生成摘要 | ADR-0004/0005 已否决 |
| X6 | 任务恢复调度（恢复流程调用方） | 任务 06 |

## 3. 术语

- **任务上下文（TaskContext）**：按 `task_id` 聚合的四区块结构（`memories`/`task_events`/
  `decisions`/`documents`），带项目归属与基线绑定（`git_sha` + `doc_version`）。
- **区块（block）**：上下文的一层来源切面；决策区块（`decisions`）含结论
  （`decision`）、判断依据（`basis`，由黑板事件流重放确定）与版本绑定。
- **裁剪（pruning）**：预算压力下按配置声明的顺序裁减区块条目；决策区块硬保留（丢失 0）。
- **过期（obsolete）**：失效/被取代记忆，或绑定版本落后于当前基线的文档条目；默认排除并留清单。
- **快照（snapshot）**：随检查点保存的组装结果副本，落 `context_snapshots` 命名空间，带
  `task_id`、`checkpoint_id`、绑定版本与 checksum；跨会话凭快照重建。
- **重建（rebuild）**：按 `task_id` 取最新快照校验后还原上下文；缺快照或校验失败回落重新组装。
- **新成员摘要（summary）**：由已组装上下文经确定性模板渲染的接手现状报告，五段固定结构。

## 4. 验收标准

| # | 判据 | 命令/证据 |
|---|---|---|
| 1 | 既有与新增测试全部通过 | `python3 -m unittest discover -s tests -p "test_*.py"` → `Ran N tests`（N>0）、`OK` |
| 2 | 新增 context 七类用例 | `tests/test_context_{assembly,decisions,snapshot,obsolete,boundary,summary,no_kernel_change}.py` 全绿 |
| 3 | 跨会话重建：中断后凭快照重建，关键决策与依据完整 | `python3 scripts/context_demo.py`（两次会话比对输出，退出码 0） |
| 4 | 决策优先保留：裁剪压力下决策条目丢失 0 | `tests/test_context_decisions.py` 断言 |
| 5 | 过期排除：失效/被取代记忆与旧版本文档不进入默认上下文 | `tests/test_context_obsolete.py` |
| 6 | 项目边界：跨项目请求 100% 拒绝且无部分上下文 | `tests/test_context_boundary.py`（NFR-008 口径） |
| 7 | 新成员摘要生成并可读 | `tests/test_context_summary.py` + 演示样例输出 |
| 8 | 既有微核源码零改动 | `tests/test_context_no_kernel_change.py`（构件白名单经 `organization/baseline.py` 唯一真值） |
| 9 | 文档门禁与 CI | `python3 scripts/check_docs.py` 退出码 0；`sh scripts/ci_check.sh` → `CI 结果：PASS`（13 步；含零依赖未定义名静态检查） |

## 5. 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 预算裁剪导致信息丢失 | 中 | 决策硬保留（`pruning.keep_decisions` 必须为 true，配置关掉即配置错误）+ 裁剪顺序可配置 + 用例覆盖 |
| 快照与检查点版本漂移 | 中 | 快照带任务绑定与 checksum；重建校验失败即回落 reassemble（`source=reassembled` 可观测） |
| 跨项目越权 | 高 | 组装前统一隔离过滤，拒绝即抛错且不产生部分上下文，边界用例 100% 拒绝 |
| 复用三模块造成耦合 | 低 | 只调公共 API（`recall`/`task_view`/`export_decisions`/`ArtifactCatalog.list`），禁止改核，零改核用例守护 |
| 摘要模板可读性退化 | 低 | 五段固定结构 + 确定性渲染（可复算、可测）；模板段落由配置声明 |
