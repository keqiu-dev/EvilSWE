# Issue #20 需求文档：组织配置与部门负责人（含 ADR-0007/0008 转正）

| 属性 | 内容 |
|---|---|
| Issue | #20 · 完成任务 `todo/07-task7-organization-config-lead.md` |
| 里程碑 | M2 · 出口判据 ①（可配置化创建部门与工作小组，不改微核代码） |
| 需求来源 | [SRS v1.0 §4.1](../srs-v1.0.md)（ORG-001~007）、[milestones.md](../milestones.md) §2 M2 出口判据 ① / §4 决策窗口 |
| 非功能依据 | [nfr-baseline.md](../nfr-baseline.md) NFR-003（调整附依据）、NFR-004（≥10 岗位并存、配置化不改核）、NFR-006（组织记录绑定操作者/版本/git sha/时间戳） |
| 架构依据 | [ADR-0007](../adr/ADR-0007-department-lead.md)（负责人固定指派）、[ADR-0008](../adr/ADR-0008-workload-staffing.md)（历史基准 + 类比估算）、[ADR-0004](../adr/ADR-0004-memory-layering.md)（组织记录持久化边界） |
| 上游任务文档 | [todo/07-task7-organization-config-lead.md](../../todo/07-task7-organization-config-lead.md) |
| 前置依赖 | 任务 01 身份模型（Issue #8 / PR #9），已合入 `main` |
| 版本 | v1.0（2026-12-19） |

## 1. 目标

实现公司组织的可配置化管理，并完成 M2 决策窗口到期项：

1. **ADR 转正**：ADR-0007（部门负责人产生与管理机制）、ADR-0008（工作量估算与动态人员配置）补 §4 评估结论、追加 `## 9. 决策` 五要素、索引状态改为 `accepted`。
2. **组织配置模型**：部门/工作小组字段（职责、负责人、成员表、决策权限、成员上限、生命周期）由 `config/organization-model.json` 声明，新增部门/小组不改微核代码。
3. **组织构件**：新增 `src/evilswe/organization/`，提供部门/小组创建、调整、撤销、负责人指派、临时小组到期撤销与操作日志。
4. **成员身份同步**：成员表只存 Worker 身份 ID；部门/角色经 `IdentityRegistry.update_attributes()` 公共 API 同步，失败整笔回滚并带稳定原因码。
5. **演示与门禁**：`scripts/organization_demo.py` 接入 `scripts/ci_check.sh`，输出不改核创建部门演示、≥10 并存快照与到期撤销事件（M2 出口判据 ① 证据）。

成功标准 = 组织创建/调整/撤销全路径通过 + 操作日志含操作者/版本/时间戳/git sha + ≥10 岗位/小组并存 + 临时小组到期撤销事件 + 既有微核源码 diff 为空 + ADR-0007/0008 accepted + `python3 scripts/check_docs.py` 退出码 0。

## 2. 范围

### 2.1 做

| 编号 | 工作项 | 出处 |
|---|---|---|
| R1 | `config/organization-model.json` 声明对象类型、字段、初始部门与示例小组 | Spec Technical Approach、NFR-004 |
| R2 | `src/evilswe/organization/{constants,errors,catalog,model,store,manager,__init__}.py` | Spec Affected Modules |
| R3 | 组织记录自持 JSON 原子落盘（tmp+fsync+`os.replace`）+ 操作日志，不扩展 persistence 命名空间 | NFR-004、NFR-006 |
| R4 | 创建/调整/撤销/负责人指派 API；负责人必须是成员，变更保留 `lead_history` | ORG-001/002/006、ADR-0007 |
| R5 | 临时小组 `expires_at` + 惰性 `purge_expired(now)`（可注入时钟），撤销事件记 `expire` | ORG-007 |
| R6 | 成员表经 `IdentityRegistry.update_attributes()` 同步 department（部门）/role（小组），失败回滚 | ORG-002/003、NFR-004 |
| R7 | `tests/test_organization_*.py`（模型/管理/负责人/到期/身份同步/零改核） | Spec Acceptance Criteria |
| R8 | `scripts/organization_demo.py` + `scripts/ci_check.sh` 第 9 步 + README/文档更新 | todo/07「输出」 |

### 2.2 不做（明确边界）

| 编号 | 排除项 | 承担任务 |
|---|---|---|
| X1 | 黑板/协作通道 | 任务 08 |
| X2 | 记忆分层与部门记忆挂接细节 | 任务 09 |
| X3 | 成员交接流程 | 任务 11 |
| X4 | 编制动态调整算法与成本联动 | M6 任务 27 / ADR-0009 |
| X5 | 多机 HA / 分布式锁 / 多租户隔离 | 单机 OPC 容量前提 |
| X6 | 改写 identity/soul/task/model/persistence/recovery 既有语义 | 仅调用身份公共 API |

## 3. 术语

- **组织对象**：部门（常设）或工作小组（可临时），由 `object_id` 唯一标识。
- **负责人**：部门/小组记录上的显式属性 `lead_worker_id`，必须是成员（ADR-0007 固定指派）。
- **成员表**：Worker 身份 ID 列表，不复制身份属性；部门/角色经身份公共 API 同步。
- **操作日志**：每次组织变更追加一条记录（操作者、对象版本、时间戳、git sha、依据）。
- **临时小组**：带 `expires_at` 的工作小组，`purge_expired` 惰性撤销。

## 4. 验收标准

| # | 判据 | 命令/证据 |
|---|---|---|
| 1 | 全量单测通过且新增组织用例覆盖模型/创建调整撤销/负责人/到期/零改核 | `python3 -m unittest discover -s tests -q` → `Ran N tests`（N>0）、`OK` |
| 2 | ADR-0007/0008 均含 `## 9. 决策` 五要素且索引 accepted | `grep -l "## 9. 决策" docs/adr/ADR-000[78]*.md \| wc -l` = 2；`python3 scripts/check_docs.py` 退出码 0 |
| 3 | 部门/小组创建·调整·撤销全路径留配置操作日志（操作者+版本+时间戳/git sha） | `python3 scripts/organization_demo.py` 输出操作日志 |
| 4 | 微核零改动（NFR-004） | `git diff --name-only main -- src/evilswe \| grep -v '^src/evilswe/organization/'` 无输出 |
| 5 | ≥10 岗位/小组并存 + 临时小组到期撤销事件 | 演示输出并存快照计数 ≥10 与 `action=expire` 日志 |
| 6 | CI 九步全绿 | `sh scripts/ci_check.sh` → `CI 结果：PASS` |

## 5. 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 组织记录与身份属性双写不一致 | 中 | 组织构件为唯一写入方；身份同步失败整笔回滚并记 `identity_sync_failed` |
| 成员上限突破单项目 8 Worker 硬约束 | 中 | `member_limit` 校验 + 配置默认 8（nfr-baseline §1） |
| 到期撤销无调度器 | 低 | 惰性 `purge_expired` + 可注入时钟，单机 OPC 不引入后台调度假依赖 |
| 无意改动既有微核模块 | 高 | 零改动用例 + 演示 git diff 校验 + CI 门禁 |