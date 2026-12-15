# EvilSWE 任务文档索引（todo/）

**Task Document Index**

| 属性 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 编写日期 | 2026-12-14 |
| 文档状态 | 任务基线（供后续 coding / qa / sre Agent 逐份接手实现） |
| 上游文档 | [SRS v1.0 §7.9](../docs/srs-v1.0.md#79-任务文档)（十三项字段定义）、[milestones.md](../docs/milestones.md)（M1~M8 出口判据、AC 覆盖矩阵、ADR 决策窗口）、[nfr-baseline.md](../docs/nfr-baseline.md)（指标数值唯一来源）、[ADR 索引](../docs/adr/README.md)（16 份 ADR 状态） |
| 任务数量 | 39 份（编号 00~38），覆盖 M1~M8 全量，无里程碑空白 |
| 命名规则 | `NN-taskNN-<slug>.md`：NN 与 taskNN 数字一致；编号按依赖顺序全局连续（编号即依赖顺序：依赖编号必小于自身编号） |
| 校验 | `python3 scripts/check_docs.py`（含 todo 编号连续、十三字段、依赖 DAG、AC 覆盖校验） |

---

## 1. 使用说明（面向未参与前期设计的 Agent）

1. **按编号顺序执行**：全局编号即依赖拓扑序——任何任务的前置任务编号必小于自身编号；接手任一任务前，先完成其「依赖关系」字段列出的前置任务。
2. **每份任务含固定十三个字段**（任务目标 / 需求来源 / 架构依据 / 工作范围 / 责任归属 / 输入 / 输出 / 接口契约 / 依赖关系 / 技术约束 / 开发环境 / 验收标准 / 待决事项），定义见 [SRS §7.9](../docs/srs-v1.0.md#79-任务文档)；验收标准均为「复选框 + 命令/证据 + 阈值」形态，逐条达成并留证。
3. **ADR 硬前置**：`00-task0-adr-p0-decision.md` 为 M1 全部任务（01~06）的前置；各里程碑首个任务的「ADR 转正前置」列给出该里程碑决策窗口到期项，未转正不得进入该里程碑实现（[milestones.md §4](../docs/milestones.md#4-里程碑与-adr-决策窗口对照)）。
4. **数值纪律**：任务文档不另立新数值，阈值一律以 [nfr-baseline.md](../docs/nfr-baseline.md) 对应条目为准（可内联复述其阈值以便验收判定，但不得改写或新增）；M1~M8 出口判据以 [milestones.md §2](../docs/milestones.md#2-m1m8-出口判据) 为准。
5. **AC 达成与复验**：AC-01~AC-10 的首次达成任务与复验任务见 §4 覆盖映射；复验任务在对应里程碑回归集中重跑该 AC 场景。

---

## 2. 任务顺序总表

| 编号 | 任务文档 | 里程碑 | 主题 | 依赖 | ADR 转正前置 |
|---|---|---|---|---|---|
| 00 | [00-task0-adr-p0-decision.md](./00-task0-adr-p0-decision.md) | M1（前置任务） | P0 六项 ADR（0001~0006）转正 | — | ADR-0001~0006 |
| 01 | [01-task1-worker-identity-lifecycle.md](./01-task1-worker-identity-lifecycle.md) | M1 | Worker 身份与生命周期 | 00 | — |
| 02 | [02-task2-soul-representation-versioning.md](./02-task2-soul-representation-versioning.md) | M1 | SOUL 表达与版本演进 | 00、01 | — |
| 03 | [03-task3-task-management-scheduling.md](./03-task3-task-management-scheduling.md) | M1 | 任务生命周期与调度 | 00、01 | — |
| 04 | [04-task4-model-invocation-permission.md](./04-task4-model-invocation-permission.md) | M1 | 模型调用与权限核验 | 00、01、03 | — |
| 05 | [05-task5-persistence-checkpoint.md](./05-task5-persistence-checkpoint.md) | M1 | 持久化与检查点 | 00、03 | — |
| 06 | [06-task6-interruption-recovery.md](./06-task6-interruption-recovery.md) | M1 | 中断恢复（任务级） | 00、03、05 | — |
| 07 | [07-task7-organization-config-lead.md](./07-task7-organization-config-lead.md) | M2 | 组织配置与部门负责人 | 01、03 | ADR-0007、ADR-0008 |
| 08 | [08-task8-blackboard-collaboration.md](./08-task8-blackboard-collaboration.md) | M2 | 黑板协作与群聊呈现 | 03、07 | — |
| 09 | [09-task9-memory-layering.md](./09-task9-memory-layering.md) | M2 | 五层持久化记忆 | 05、07 | — |
| 10 | [10-task10-context-management.md](./10-task10-context-management.md) | M2 | 上下文管理 | 08、09 | — |
| 11 | [11-task11-member-handover.md](./11-task11-member-handover.md) | M2 | 成员交接 | 01、09、10 | — |
| 12 | [12-task12-github-binding-source-read.md](./12-task12-github-binding-source-read.md) | M3 | GitHub 仓库绑定与源码读取 | 04、05 | ADR-0009 |
| 13 | [13-task13-requirements-analysis.md](./13-task13-requirements-analysis.md) | M3 | 自然语言需求分析 | 07、08 | — |
| 14 | [14-task14-requirements-version-trace.md](./14-task14-requirements-version-trace.md) | M3 | 需求版本管理与追溯 | 13 | — |
| 15 | [15-task15-architecture-design.md](./15-task15-architecture-design.md) | M4 | 架构设计与交付物 | 09、14 | ADR-0010~0014 |
| 16 | [16-task16-architecture-analysis-methods.md](./16-task16-architecture-analysis-methods.md) | M4 | 架构分析方法与 SAEM | 15 | — |
| 17 | [17-task17-architecture-evaluation.md](./17-task17-architecture-evaluation.md) | M4 | 用户参与评估与多轮设计 | 16 | — |
| 18 | [18-task18-interface-contract-design.md](./18-task18-interface-contract-design.md) | M4 | 接口与契约设计 | 07、15 | — |
| 19 | [19-task19-task-document-generation.md](./19-task19-task-document-generation.md) | M4 | 任务文档生成 | 15、18 | — |
| 20 | [20-task20-architecture-guards.md](./20-task20-architecture-guards.md) | M4 | 架构输入/基线守卫 | 15、19 | — |
| 21 | [21-task21-sandbox-execution-service.md](./21-task21-sandbox-execution-service.md) | M5 | Docker 沙箱执行服务 | 04、05、15 | — |
| 22 | [22-task22-code-implementation.md](./22-task22-code-implementation.md) | M5 | 代码实现 | 19、21 | — |
| 23 | [23-task23-environment-revision.md](./23-task23-environment-revision.md) | M5 | 开发环境修订 | 21、22 | — |
| 24 | [24-task24-consistency-gate-guard.md](./24-task24-consistency-gate-guard.md) | M5 | 一致性门禁守卫 | 20、22 | — |
| 25 | [25-task25-code-legality-gate-guard.md](./25-task25-code-legality-gate-guard.md) | M5 | 代码合法性门禁守卫与双门禁 | 20、22 | — |
| 26 | [26-task26-cost-ledger.md](./26-task26-cost-ledger.md) | M5 | 成本台账 | 04、22 | — |
| 27 | [27-task27-staffing-workload-adjustment.md](./27-task27-staffing-workload-adjustment.md) | M6 | 编制与工作量调整 | 07、13 | ADR-0015 |
| 28 | [28-task28-promotion-model-allocation.md](./28-task28-promotion-model-allocation.md) | M6 | 晋升降职与模型分配 | 26、27 | — |
| 29 | [29-task29-budget-governance.md](./29-task29-budget-governance.md) | M6 | 预算治理与降档 | 26、28 | — |
| 30 | [30-task30-multi-department-integration.md](./30-task30-multi-department-integration.md) | M6 | 多部门构件集成 | 18、22、24、25 | — |
| 31 | [31-task31-github-pr-branch-merge.md](./31-task31-github-pr-branch-merge.md) | M7 | GitHub 分支、PR 与合并 | 12、30 | ADR-0016 |
| 32 | [32-task32-delivery-guard-cicd.md](./32-task32-delivery-guard-cicd.md) | M7 | 交付守卫与 CI/CD | 31 | — |
| 33 | [33-task33-external-op-idempotency.md](./33-task33-external-op-idempotency.md) | M7 | 外部操作幂等与恢复 | 06、31 | — |
| 34 | [34-task34-end-to-end-delivery-review.md](./34-task34-end-to-end-delivery-review.md) | M7 | 端到端首次交付与基线复核 | 30、32、33 | — |
| 35 | [35-task35-issue-intake-communication.md](./35-task35-issue-intake-communication.md) | M8 | Issue 受理与交流 | 31 | — |
| 36 | [36-task36-fault-repair-red-green.md](./36-task36-fault-repair-red-green.md) | M8 | 故障修复（红→绿） | 21、35 | — |
| 37 | [37-task37-requirements-evolution.md](./37-task37-requirements-evolution.md) | M8 | 需求演进 | 14、35 | — |
| 38 | [38-task38-maintenance-release-trace.md](./38-task38-maintenance-release-trace.md) | M8 | 维护发布与追溯 | 32、36、37 | — |

里程碑份数：M1 = 7（含 00 前置任务）；M2 = 5；M3 = 3；M4 = 6；M5 = 6；M6 = 4；M7 = 4；M8 = 4；合计 39 份。

---

## 3. 依赖关系说明

- 依赖引用只指向已存在的任务编号，且依赖编号必小于自身编号（全局编号即依赖拓扑序，天然无环）。
- 跨里程碑依赖仅引用前一里程碑的关键构件任务；同里程碑内按构件递进（如 M1 内 02/03 依赖 01，06 依赖 03/05）。
- `00-task0-adr-p0-decision.md` 是 M1 全部任务（01~06）的共同前置（P0 六项 ADR 转正为 M1 实现准入条件，[milestones.md §2 M1 判据 ⑤](../docs/milestones.md#2-m1m8-出口判据)）。
- **输入引用 ≠ 依赖关系**：`输入` 字段可引用非前置任务的产物或结论（如汇总类任务 34/38 引用其结论的间接依赖），`依赖关系` 与顺序表「依赖」列只登记**直接前置**（产物被本任务直接消费、缺之无法开工的任务）。下游判断前置一律以「依赖关系」为准，不得仅因编号出现在「输入」中就判定依赖缺失（例：任务 38 的输入含任务 33/34 的结论，其依赖仅为 32/36/37）。

---

## 4. AC-01~AC-10 覆盖映射

「首次达成」= 该 AC 在对应任务首次跑通并留证（与 [milestones.md §3](../docs/milestones.md#3-ac-01ac-10-覆盖矩阵) 的首次覆盖里程碑一致）；「复验」= 在对应任务的回归场景中重跑（覆盖 §3 的复验里程碑）。

| AC | 场景 | 首次达成任务 | 复验任务 | 对齐 milestones §3 |
|---|---|---|---|---|
| AC-01 | 用户需求纠正 | [14-task14-requirements-version-trace.md](./14-task14-requirements-version-trace.md) | [17-task17-architecture-evaluation.md](./17-task17-architecture-evaluation.md)、[34-task34-end-to-end-delivery-review.md](./34-task34-end-to-end-delivery-review.md) | 首次 M3；复验 M4、M7 |
| AC-02 | 组织自主协作 | [08-task8-blackboard-collaboration.md](./08-task8-blackboard-collaboration.md) | [18-task18-interface-contract-design.md](./18-task18-interface-contract-design.md)、[30-task30-multi-department-integration.md](./30-task30-multi-department-integration.md) | 首次 M2；复验 M4、M6 |
| AC-03 | 人员动态调整 | [27-task27-staffing-workload-adjustment.md](./27-task27-staffing-workload-adjustment.md) | [34-task34-end-to-end-delivery-review.md](./34-task34-end-to-end-delivery-review.md) | 首次 M6；复验 M7 |
| AC-04 | 人员交接与组织记忆 | [11-task11-member-handover.md](./11-task11-member-handover.md) | [19-task19-task-document-generation.md](./19-task19-task-document-generation.md)、[38-task38-maintenance-release-trace.md](./38-task38-maintenance-release-trace.md) | 首次 M2；复验 M4、M8 |
| AC-05 | 跨部门接口协作 | [18-task18-interface-contract-design.md](./18-task18-interface-contract-design.md)（契约段）、[30-task30-multi-department-integration.md](./30-task30-multi-department-integration.md)（集成段） | [34-task34-end-to-end-delivery-review.md](./34-task34-end-to-end-delivery-review.md) | 首次 M4（契约）/ M6（集成）；复验 M7 |
| AC-06 | 双门禁验证 | [25-task25-code-legality-gate-guard.md](./25-task25-code-legality-gate-guard.md)（与 24 联合） | [30-task30-multi-department-integration.md](./30-task30-multi-department-integration.md)、[34-task34-end-to-end-delivery-review.md](./34-task34-end-to-end-delivery-review.md) | 首次 M5；复验 M6、M7 |
| AC-07 | 开发环境修订 | [23-task23-environment-revision.md](./23-task23-environment-revision.md) | [34-task34-end-to-end-delivery-review.md](./34-task34-end-to-end-delivery-review.md) | 首次 M5；复验 M7 |
| AC-08 | 中断恢复 | [06-task6-interruption-recovery.md](./06-task6-interruption-recovery.md)（任务级）、[33-task33-external-op-idempotency.md](./33-task33-external-op-idempotency.md)（外部操作级） | [38-task38-maintenance-release-trace.md](./38-task38-maintenance-release-trace.md) | 首次 M1（任务级）/ M7（外部操作级）；复验 M8 |
| AC-09 | 首次软件交付 | [34-task34-end-to-end-delivery-review.md](./34-task34-end-to-end-delivery-review.md) | [38-task38-maintenance-release-trace.md](./38-task38-maintenance-release-trace.md) | 首次 M7；复验 M8 |
| AC-10 | 持续维护 | [38-task38-maintenance-release-trace.md](./38-task38-maintenance-release-trace.md) | — | 首次 M8；无复验 |

覆盖核对：10/10 条 AC 均有唯一首次达成任务（AC-05/AC-08 按 §3 拆为契约/集成、任务级/外部操作级两段，各段恰一份）；每条复验任务的里程碑覆盖 §3 复验列的全部里程碑。

---

## 5. 变更记录

| 版本 | 日期 | 变更内容 |
|---|---|---|
| v1.0 | 2026-12-14 | 首次建立 39 份任务文档（00~38）与本索引；覆盖 M1~M8 全量；AC-01~AC-10 覆盖映射与 milestones.md §3 对齐；`scripts/check_docs.py` 新增 todo 校验 |
| v1.0（审查修订） | 2026-12-14 | 修正任务 34 的 M7 复验声明（AC-02 复验里程碑为 M4、M6，不属 M7 复验集合，从任务 34 移除，与其 AC-09 首次达成、AC-01/03/05/06/07 复验口径对齐）；同步修正任务 08 §5.1「十一项」、任务 18 §7.6「十一项」的项数表述 |
| v1.0（复审修订） | 2026-12-14 | 补齐任务 30 的 AC-02@M6、任务 38 的 AC-04@M8 复验声明与验收项（与本表 §4 指派对齐）；修正 §1「数值纪律」与内联阈值的矛盾表述；修正 §1/§3 的 milestones §2 死锚点（`#2-m1m8-出口判据`）；§3 明确「输入引用 ≠ 依赖关系」口径；`scripts/check_docs.py` 复验门禁改为集合等值并新增任务头部 AC 声明、标题锚点校验 |
