# Issue #24 需求文档：五层持久化记忆

| 属性 | 内容 |
|---|---|
| Issue | #24 · 完成任务 `todo/09-task9-memory-layering.md` |
| 里程碑 | M2 · 出口判据 ③（五层记忆可写入与召回，top-20 检索 P95 ≤1.5 s） |
| 需求来源 | [SRS v1.0 §5.3](../srs-v1.0.md)（持久化记忆五层内容、来源/适用范围/有效状态、冲突识别）、[milestones.md §2](../milestones.md) M2 判据 ③ |
| 非功能依据 | [nfr-baseline.md §4](../nfr-baseline.md)「记忆召回」行（top-20 P95 ≤1.5 s）、NFR-004（配置化不改核）、NFR-006（绑定 git sha + 文档版本）、NFR-008（跨项目默认拒绝）、NFR-010（交接可导出，任务 11 用） |
| 架构依据 | [ADR-0004](../adr/ADR-0004-memory-layering.md)（方案 A：单库多命名空间，ACL 在存储层强制）、[ADR-0005](../adr/ADR-0005-blackboard-context.md)（黑板消息沉淀为记忆的通道） |
| 上游任务文档 | [todo/09-task9-memory-layering.md](../../todo/09-task9-memory-layering.md) |
| 前置依赖 | 任务 05 持久化（Issue #16 / PR #17）、任务 07 组织配置（Issue #20 / PR #21）、任务 08 黑板（Issue #22 / PR #23），均已合入 `main` |
| 版本 | v1.0（2026-12-19） |

## 1. 目标

实现个人/小组/部门/项目/组织五层持久化记忆的写入与召回，达成 M2 出口判据 ③：

1. **条目模型**：`layer`（五层）、`content`、`source`（类型 + 引用）、`scope`（适用范围：worker/group/department/project/organization）、`status`（`valid`/`expired`/`superseded`）、`binding`（`git_sha` + `doc_version`）、`topics`、`conflict`、`superseded_by`、时间戳与 `history`。
2. **存储**：单库多命名空间（ADR-0004 方案 A），五层各一 `memory_*` 命名空间，与持久化构件共用 `evilswe-state.json` 与同一原子写纪律；归属（层级↔命名空间↔范围类型）在存储层强制。
3. **写入通道**：个人 ← `WorkRecordLog` 工作记录；小组/部门 ← 黑板 `decision_record`/`knowledge_share`/`result_publication`；项目 ← `ArtifactCatalog` 工程产物引用；组织 ← 跨项目经验登记接口（供任务 30）。
4. **召回通道**：分层召回 → 合并去重 → 排序 → top-20，返回分层来源标注，默认排除非 `valid` 条目。
5. **冲突识别**：召回结果与当前已确认需求/设计比对，判据字段由 `config/memory-model.json` 的 `conflict.primary_fields`（`doc_version` + `git_sha`）声明、主题字段 `conflict.topic_field` 决定比较范围；命中即置冲突标记并给出 Worker 提示。
6. **失效管理**：`expire` / `supersede` 标记失效，不物理删除、保留 `history` 可追溯，默认召回排除。

成功标准 = 五层各一条写入→召回日志 + 1 万条规模 top-20 P95 ≤1.5 s + 条目三字段齐备 + 冲突标记用例 + 失效排除用例 + `python3 scripts/check_docs.py` 退出码 0 + `sh scripts/ci_check.sh` 输出 `CI 结果：PASS`。

## 2. 范围

### 2.1 做

| 编号 | 工作项 | 出处 |
|---|---|---|
| R1 | `config/memory-model.json` 声明五层、命名空间、来源类型、状态闭集、黑板消息沉淀映射、召回口径 | Spec Technical Approach、NFR-004 |
| R2 | `src/evilswe/memory/{constants,errors,catalog,model,store,manager,__init__}.py` | Spec Affected Modules |
| R3 | 五命名空间存储 + tmp/fsync/`os.replace` 原子写，复用 `persistence` 文档形态与 `validate_binding`/`is_bound` | ADR-0004 §9、NFR-006 |
| R4 | 四类写入通道 API（工作记录 / 黑板消息 / 工程产物 / 组织经验登记） | todo/09 §工作范围 2、§接口契约 |
| R5 | 分层召回合并 + 去重 + 排序 + top-20，默认只召回 `valid` 与在范围内条目 | todo/09 §工作范围 3、nfr-baseline §4 |
| R6 | 冲突识别与标记（`detect_conflicts` / `flag_conflicts`）+ Worker 提示载荷 | SRS §5.3、todo/09 §工作范围 4 |
| R7 | 失效管理（`expire` / `supersede`，保留可追溯） | todo/09 §工作范围 5 |
| R8 | `tests/test_memory_*.py`（模型/存储/通道/召回/冲突/失效/性能/零改核） | Spec Acceptance Criteria |
| R9 | `scripts/memory_demo.py` + `ci_check.sh` 第十一步 + README/文档 | todo/09「输出」 |

### 2.2 不做（明确边界）

| 编号 | 排除项 | 承担任务 |
|---|---|---|
| X1 | 上下文组装与窗口管理 | 任务 10 |
| X2 | 跨项目记忆默认拒绝隔离的 NFR-008 用例验证（本任务只提供范围字段与存储层强制） | 任务 10 边界与权限侧 |
| X3 | 需求/架构文档本身的结构化存储（项目记忆只做关联引用） | M3/M4 任务 14/15 |
| X4 | 交接包记忆导出落地 | 任务 11 |
| X5 | 修改既有微核源码（`identity/soul/task/model/persistence/recovery/organization/blackboard`） | 零改核约束（NFR-004） |
| X6 | 向量召回 / 语义检索 / 分布式记忆存储 | ADR-0004 已否决方案 B/C/D |

## 3. 术语

- **记忆条目**：一条带来源与适用范围的经验记录，含有效状态与版本绑定。
- **层级**：`personal`（个人）/`group`（小组）/`department`（部门）/`project`（项目）/`organization`（组织）。
- **命名空间**：`memory_<layer>`，与层级一一映射；存储层据此强制归属（ACL）。
- **适用范围（scope）**：条目挂接主体，`worker`/`group`/`department`/`project`/`organization`，与层级一致。
- **有效状态**：`valid`（有效，默认召回）/`expired`（过期）/`superseded`（被取代，带 `superseded_by`）。
- **分层召回**：五层候选按上下文过滤后合并、去重、统一排序取 top-20。
- **冲突标记**：主题相交且配置声明的主判据字段（`doc_version`/`git_sha`）与当前已确认设计不一致时的显式标记 + 提示。

## 4. 验收标准

| # | 判据 | 命令/证据 |
|---|---|---|
| 1 | 既有与新增测试全部通过 | `python3 -m unittest discover -s tests -p "test_*.py"` → `Ran N tests`（N>0）、`OK` |
| 2 | 新增记忆用例覆盖模型/命名空间隔离与归属/四类通道/分层召回 top-20/冲突标记/失效排除/零改核 | `python3 -m unittest discover -s tests -p "test_memory_*.py" -v` |
| 3 | 五层各完成一次写入与召回 | `python3 scripts/memory_demo.py` 输出五层写入→召回日志 |
| 4 | top-20 召回 P95 ≤1.5 s（1 万条量级） | `tests/test_memory_performance.py` 与演示脚本时延统计（每次采样走冷路径） |
| 5 | 条目含来源/适用范围/有效状态三字段 | 模型用例与演示抽样断言字段非空 |
| 6 | 冲突识别：历史经验与已确认设计冲突时标记并提示 | `tests/test_memory_conflict.py` + 演示冲突段输出（含同版本反例） |
| 7 | 失效条目保留可追溯且不进入默认召回 | `tests/test_memory_conflict.py`（ExpiryManagementTest）+ 演示失效段 |
| 8 | 既有微核源码零改动 | `tests/test_memory_no_kernel_change.py`（白名单仅 `src/evilswe/memory/`） |
| 9 | 文档门禁与 CI | `python3 scripts/check_docs.py` 退出码 0；`sh scripts/ci_check.sh` → `CI 结果：PASS`（11 步） |

## 5. 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 1 万条条目录入/召回超预算 | 高 | 召回一次读库建内存索引（写操作使其失效）；合并后统一排序截断，避免逐层全表重复扫描；实测 P95 ≈0.35 s |
| 与 persistence 命名空间机制冲突 | 中 | memory 自带 `MemoryStore`：读取复用 `JsonPersistenceStore` 的 schema 校验与空文档形态，写入沿用同一原子写纪律；既有模块零改动 |
| 召回误含失效条目 | 高 | 默认过滤 `status != valid`，失效排除用例与演示覆盖 |
| 冲突误报/漏报 | 中 | 主判据字段由 `conflict.primary_fields` 声明（逐项比较、全等即不冲突），主题字段交集收窄比较范围；同版本、仅 `git_sha` 变化、主题不相交均有用例 |
| 越层写入（个人记忆写进项目命名空间） | 高 | 存储层 `_require_ownership` 校验层级↔命名空间，越层即抛 `memory_namespace_mismatch` |
| 组织记忆跨项目准入规则未细化 | 中 | 本任务只提供范围字段与登记接口，默认仅召回 `verified` 条目；细化以增补说明固化，不改 ADR-0004 |