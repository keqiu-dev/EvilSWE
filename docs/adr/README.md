# 架构决策记录（ADR）索引

| 属性 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 编写日期 | 2026-12-14 |
| 文档状态 | 9 份已决策为 `accepted`（P0 六项 ADR-0001~0006 + M2 决策窗口 ADR-0007/0008 + M3 决策窗口 ADR-0009）；其余 7 份骨架为 `proposed` |
| 上游文档 | [SRS v1.0 §17.2](../srs-v1.0.md#172-架构设计研究adr-登记) |
| 数值来源 | [nfr-baseline.md](../nfr-baseline.md) |

> **重要**：P0 六份（ADR-0001~0006）、M2 决策窗口两项（ADR-0007/0008）与 M3 决策窗口一项（ADR-0009）**已决策（`accepted`）**，决策见各 ADR 的 `## 9. 决策` 小节，可作为 M1~M3 实现依据；其余 7 份（ADR-0010~0016）仍为**骨架（proposed）**，尚未作出决策，**不得作为实现依据**。
> 骨架只负责把研究项结构化，并给出候选方案与验证方式；决策需由架构设计部门给出评估、所有者确认后写入各 ADR 的 `## 9. 决策` 小节。P0 六项的候选比较与所有者确认时间线见 [决策评审记录](./decision-review.md)。

## 状态与优先级

| 状态 | 含义 |
|---|---|
| `proposed` | 已登记议题与候选方案，未决策 |
| `accepted` | 已决策并被采纳，可作为实现依据 |
| `rejected` | 已决策且不采纳，理由须留在文中 |
| `superseded` | 被后续 ADR 取代，须注明取代者 |

| 优先级 | 含义 | 逾期后果 |
|---|---|---|
| **P0** | 阻塞 M1（微核与 Worker 基础运行环境） | M1 未通过 |
| P1 | M2~M4 内必须决策 | 对应里程碑出口判据不满足 |
| P2 | M6~M8 内必须决策 | 对应里程碑出口判据不满足 |

## 索引

| 编号 | 标题 | 优先级 | 决策窗口 | 状态 |
|---|---|---|---|---|
| [ADR-0001](./ADR-0001-microkernel-boundary.md) | 微核的职责边界与微服务划分 | **P0** | M1 前 | accepted |
| [ADR-0002](./ADR-0002-worker-runtime-model.md) | Worker 的运行模型 | **P0** | M1 前 | accepted |
| [ADR-0003](./ADR-0003-soul-representation.md) | SOUL 的表达与演进方式 | **P0** | M1 前 | accepted |
| [ADR-0004](./ADR-0004-memory-layering.md) | 个人记忆与组织记忆的管理方式 | **P0** | M1 前 | accepted |
| [ADR-0005](./ADR-0005-blackboard-context.md) | 黑板的信息组织、通信与上下文管理 | **P0** | M1 前 | accepted |
| [ADR-0006](./ADR-0006-sandbox-management.md) | Docker 沙箱的具体管理方式 | **P0** | M1 前 | accepted |
| [ADR-0007](./ADR-0007-department-lead.md) | 部门负责人的产生与管理机制 | P1 | M2 前 | accepted |
| [ADR-0008](./ADR-0008-workload-staffing.md) | 工作量估算与动态人员配置 | P1 | M2 前 | accepted |
| [ADR-0009](./ADR-0009-promotion-model-allocation.md) | 晋升、降职及模型能力分配机制 | P1 | M3 前 | accepted |
| [ADR-0010](./ADR-0010-architecture-method-selection.md) | 架构分析方法的选择与组合 | P1 | M4 前 | proposed |
| [ADR-0011](./ADR-0011-saem-definition.md) | SAEM 的具体方法定义 | P1 | M4 前 | proposed |
| [ADR-0012](./ADR-0012-architecture-task-docs.md) | 架构设计与任务文档的表达形式 | P1 | M4 前 | proposed |
| [ADR-0013](./ADR-0013-consistency-auto-verification.md) | 软件架构一致性的自动验证方法 | P1 | M4 前 | proposed |
| [ADR-0014](./ADR-0014-guard-independence.md) | 守卫之间的独立性与结论冲突处理 | P1 | M4 前 | proposed |
| [ADR-0015](./ADR-0015-long-running-resource.md) | 长时间无人干预运行时的资源管理 | P2 | M6 前 | proposed |
| [ADR-0016](./ADR-0016-multi-project-cicd.md) | 多项目并行运行及持续交付机制 | P2 | M7 前 | proposed |

**统计**：共 16 份；P0 6 份（ADR-0001~0006）、P1 8 份（ADR-0007~0014）、P2 2 份（ADR-0015~0016）。已决策 9 份（P0 六项 + ADR-0007/0008/0009），待决策 7 份。

## 骨架模板

每份 ADR 固定包含以下 8 节，决策后追加第 9 节：

1. 背景与约束（含容量基线前提）
2. 决策议题（含输出要求）
3. 候选方案（≥2 个，每个给出机制描述）
4. 评估（维度 × 候选方案，维度取自 SRS §7.3 质量属性；「实现成本」为交付工作量约束，可单列参与权衡）
5. 待验证证据（可实测项，指向 nfr-baseline.md 数值）
6. 影响面（对里程碑、需求条目、其他 ADR 的影响）
7. 关联（相关 ADR 与需求条目）
8. 转正条件与下一步（决策截止点与逾期后果）
9. 决策（决策后追加：选择、理由、被否决方案、决策人、日期）

## 维护规则

- 新增研究项 → 新增 ADR，编号递增，同时在 SRS §17.2 表登记。
- 已决策 ADR 不得改写历史决策内容；变更通过新 ADR 并标注 `superseded`。
- ADR 中引用指标一律指向 [nfr-baseline.md](../nfr-baseline.md)，不复制数值。
