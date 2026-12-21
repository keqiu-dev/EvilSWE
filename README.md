# EvilSWE

由 LLM 软件工程专家组成的「一人软件公司（OPC）」——实验性软件工程平台。

用户以自然语言表达想法，即可驱动需求分析、架构设计、代码实现、质量保障与持续交付全流程。
本仓库当前处于**需求基线 + M1 实现起步**阶段：需求与决策文档已固化，微核的身份与生命周期管理构件（K-001/K-002）、SOUL 表达与版本演进构件、任务管理与调度构件（K-003/K-004）、模型调用与权限核验构件（K-010/K-008）、持久化与检查点构件（K-006）、任务级中断恢复构件（K-007）、组织配置构件（部门/工作小组/负责人机制）、黑板协作构件（部门/跨部门共享空间、十类消息、群聊呈现、用户参与、正式决策记录）、五层持久化记忆构件（个人/小组/部门/项目/组织，含来源/适用范围/有效状态、分层召回 top-20、冲突识别与失效管理）以及面向任务的上下文管理构件（四区块组装、决策硬保留、快照跨会话重建、过期识别、项目边界、新成员摘要）、成员交接构件（七类内容项交接包、流程状态机、已决事项零丢失校验、权限移交与旧成员回收、NFR-010 接手计时）与 GitHub 只读网关构件（授权绑定、内容读取、指定 commit 读取、读取留证绑定 sha、凭据窗口最小范围）已落地，实现基线见 [docs/issue-8/plan.md](./docs/issue-8/plan.md)（SOUL 构件方案见 [docs/issue-10/plan.md](./docs/issue-10/plan.md)，任务构件方案见 [docs/issue-12/plan.md](./docs/issue-12/plan.md)，模型构件方案见 [docs/issue-14/plan.md](./docs/issue-14/plan.md)，持久化构件方案见 [docs/issue-16/plan.md](./docs/issue-16/plan.md)，中断恢复构件方案见 [docs/issue-18/plan.md](./docs/issue-18/plan.md)，组织配置构件方案见 [docs/issue-20/plan.md](./docs/issue-20/plan.md)，黑板协作构件方案见 [docs/issue-22/plan.md](./docs/issue-22/plan.md)，五层记忆构件方案见 [docs/issue-24/plan.md](./docs/issue-24/plan.md)，上下文管理构件方案见 [docs/issue-26/plan.md](./docs/issue-26/plan.md)，成员交接构件方案见 [docs/issue-30/plan.md](./docs/issue-30/plan.md)，GitHub 网关构件方案见 [docs/issue-32/plan.md](./docs/issue-32/plan.md)）。

---

## 实现基线（任务 02~06 沿用）

| 项 | 选择 | 理由 |
|---|---|---|
| 语言 / 运行时 | Python 3.8+，仅标准库 | 与既有零依赖文档门禁共用一套运行时；M1「最小可演示内核」无需第三方依赖 |
| 目录结构 | `src/evilswe/identity/`（catalog / model / store / lifecycle / registry 分层） | 各职务单一职责，任务 02~06 可分别替换或复用而不改状态机 |
| 持久化引擎 | 进程内 JSON 文件 + 原子替换（`os.replace`） | ADR-0002「身份与持久状态在内核侧」；单机单租户容量下无并发写压力，无外部服务 |

完整决策与评估见 [docs/issue-8/plan.md](./docs/issue-8/plan.md) §1。

---

## 实现状态（M1）

| 构件 | 能力 | 落地位置 | 验证 |
|---|---|---|---|
| 身份与生命周期（K-001/K-002） | 十项属性、属性目录、六态状态机、跨实例读回 | `src/evilswe/identity/` | `tests/test_identity_*.py`、`scripts/identity_restart_demo.py` |
| SOUL 表达与版本演进 | 八要素字段目录、版本链、修订追溯、热更新 | `src/evilswe/soul/` | `tests/test_soul_*.py`、`scripts/soul_demo.py` |
| 任务生命周期与调度（K-003/K-004） | 七态状态机、生命周期 API、DAG 依赖/环检测、单项目 ≤8 运行 / 平台 ≤32 任务对象（含排队，overflow 背压可见）、阻塞元数据（原因码+责任部门）、暂停/恢复保留产物与历史、认领冲突与执行方校验（`worker_mismatch`）、提升前依赖复验与账本/状态一致、账本外恢复的平台/项目容量预检、调度开销 P95 统计；内存 store seam + `export()` 快照（任务 05 替换落盘） | `src/evilswe/task/` | `tests/test_task_*.py`、`scripts/task_demo.py`、`sh scripts/ci_check.sh` |
| 模型调用与权限核验（K-010/K-008） | 身份 `model` 属性解析可用模型、默认拒绝权限核验与拒绝留证（对象+版本+请求范围+依据+证据指针）、NFR-007 字段集调用记账（token 入/出、模型、单价、耗时、归属 task/worker/project）、短期凭据窗口（TTL≤300s、调用后失效、日志/异常/导出/Worker 存储零泄漏）、`ModelProvider`/`CredentialProvider` 可替换 seam | `src/evilswe/model/` | `tests/test_model_*.py`、`scripts/model_demo.py`、`sh scripts/ci_check.sh` |
| 任务级中断恢复（K-007） | 心跳登记与中断检测（`process_killed`/`instance_lost`/`heartbeat_timeout`/`unknown_interruption` 原因码闭集、扫描周期 ≤30 s、事件幂等去重）、最近检查点重建恢复上下文（身份 + SOUL 版本引用 + 任务快照 + 已完成步骤）、沿用原 `task_id` 经 `pause`/`resume`/`claim` 重新入队、不可恢复路径落 `blocked`（原因码 + 责任部门 + `recovery_blocked`）、步骤守卫（已确认步骤跳过、成功后立即固化步骤标记与检查点，kill -9 后零重复）、恢复时间线（中断/检测/恢复开始/首个确认步骤时间戳、RTO、检查点间隔 ≤60 s、episode 聚合） | `src/evilswe/recovery/`、`src/evilswe/task/`（恢复类阻塞原因码、`created`/`pending_claim`/`paused→blocked` 迁移边、内核阻塞 seam） | `tests/test_recovery_*.py`（含 `kill -9` 注入 10 次）、`scripts/recovery_demo.py`、`sh scripts/ci_check.sh` |
| 持久化与检查点（K-006） | 单库多命名空间（tasks/artifacts/work_records/checkpoints）tmp+fsync+`os.replace` 原子写；任务状态与产物落库查询完整；NFR-001 固定间隔（≤60 s）检查点含任务快照与已完成步骤标记；重启恢复至最近检查点、冷启动/损坏半写拒绝、原子写失败回退；NFR-006 产物绑定 git sha+文档版本与完成态门禁、游离产物 0、已持久化产物丢失率 0 | `src/evilswe/persistence/`、`src/evilswe/task/`（可选钩子/门禁） | `tests/test_persistence_*.py`、`scripts/persistence_demo.py`、`sh scripts/ci_check.sh` |
| 组织配置与部门负责人 | 部门/工作小组创建·调整·撤销、负责人固定指派与权责转移留痕（`lead_history`）、临时小组 `expires_at` 到期撤销、配置操作日志（操作者/版本/时间戳/git sha）、成员表经身份公共 API 同步 department/role、≥10 岗位/小组并存 | `src/evilswe/organization/`、`config/organization-model.json` | `tests/test_organization_*.py`、`scripts/organization_demo.py`、`sh scripts/ci_check.sh` |
| 五层持久化记忆（K-006 扩展） | 个人/小组/部门/项目/组织五层条目模型（`layer`/`content`/`source`/`scope`/`status`/`binding`）、单库多命名空间（`memory_personal`…`memory_organization`，与 `evilswe-state.json` 同库同原子写纪律）、四类写入通道（`WorkRecordLog` 工作记录、黑板 `decision_record`/`knowledge_share`/`result_publication`、`ArtifactCatalog` 工程产物、组织经验登记）、分层召回合并去重 top-20（10k 条目 P95 ≤1.5 s）、冲突识别标记与 Worker 提示、失效管理（`expired`/`superseded` 不物理删除、默认召回排除） | `src/evilswe/memory/`、`config/memory-model.json` | `tests/test_memory_*.py`、`scripts/memory_demo.py`、`sh scripts/ci_check.sh` |
| 面向任务的上下文管理（SRS §5.4） | 按任务聚合四区块（记忆召回 top-20 + 黑板事件流 + 任务文档 + 关键决策〔结论+判断依据+版本绑定〕）、预算裁剪决策硬保留（丢失 0）、快照随检查点通道落 `context_snapshots` 命名空间（同库原子写）并按 task_id 跨会话重建（checksum 校验失败回落 reassemble）、过期识别（失效/被取代记忆与绑定落后文档标记 `obsolete` 默认排除）、项目边界（绑定单一 project，组装前校验 task_id 归属项目，跨项目/跨项目任务请求抛 `context_cross_project_denied` 拒绝且无部分上下文，NFR-008）、新成员摘要（目标/进展/关键决策/待办/未决问题五段确定性模板，无模型参与） | `src/evilswe/context/`、`config/context-model.json` | `tests/test_context_*.py`、`scripts/context_demo.py`、`sh scripts/ci_check.sh` |
| 成员交接（HR-008 / AC-04） | 交接包七类内容项（设计决定〔结论+判断依据+版本绑定〕、用户反馈、接口约定〔契约文档版本〕、进行中任务〔含检查点位置〕、个人记忆导出〔含组织记忆引用〕、上下文现状摘要、权限与待办移交清单）；流程状态机 触发（退出/暂停/调岗）→ 打包 → 新成员身份绑定 → 权限移交（组织成员/负责人再绑定 + 旧成员权限回收）→ 接手确认；已决事项零丢失比对（缺失即告警并标记交接包不完整）、整体 `git_sha`+`doc_version` 绑定与 checksum 防半写、NFR-010 接手计时（≤10 min 留证）、越权拒绝（旧身份操作被拒） | `src/evilswe/handover/`、`config/handover-model.json` | `tests/test_handover_*.py`、`scripts/handover_demo.py`、`sh scripts/ci_check.sh` |
| GitHub 只读网关（GH-001~GH-003 / M3 判据 ①） | 用户授权签发短期只读凭据（明文不落库、只存 sha256 指纹；默认 TTL 900 s、上限 3600 s）、目标仓登记（owner/repo/默认分支）与绑定状态查询、内容读取（文件/文件树）、指定 commit/ref 版本读取；每次读取生成留证（完整 40 位 commit sha、内容摘要、路径、时间）并作为项目记忆条目落库（游离读取记录 0）；越界（未绑定仓/写操作/错误或过期凭据/无权限身份）一律 fail-closed 并附原因码；写操作（分支/PR/合并）属 M7 任务 31，本构件不提供 | `src/evilswe/github/`、`config/github-gateway.json` | `tests/test_github_*.py`、`scripts/github_demo.py`、`sh scripts/ci_check.sh` |
| 自然语言需求分析（RE-002~RE-008 / M3 判据 ②） | 一句话自然语言需求 → 子句切分与明确需求提取（RE-002）、潜在需求推测并标记待验证假设（RE-003，假设必附推测依据与待验证项）、歧义/正反模态冲突/缺失维度识别（RE-004）、经黑板用户对话通道发起业务场景澄清提问并回收答复（RE-005）、功能与非功能分类（RE-006，非功能阈值只取用户原文、不预置基线数值）、验收条件与验收示例成对生成（RE-008）、结构化需求文档（追溯 ID 齐备、游离条目 0、版本号与版本历史，供任务 14 版本管理）、用户反馈修订输入（RE-007 输入侧） | `src/evilswe/requirements/`、`config/requirements-analysis.json` | `tests/test_requirements_*.py`、`scripts/requirements_demo.py`、`sh scripts/ci_check.sh` |
| 黑板协作（部门/跨部门群聊） | `space_<org_id>` 随组织配置自动建立并同步授权成员、跨部门协商空间与邀请协同、十类消息（任务发布/认领/进度/讨论/知识共享/结果/邀请/评审/决策/用户参与）追加式 JSONL 日志 + 单调 `seq`、群聊/看板/任务三视图投影与呈现延迟统计（P95 ≤2 s、吞吐 ≥50 msg/s）、任务表双向同步（组合事件钩子 + 双向去重防回环）、决策记录绑定 `doc_version`/`git_sha`/UTC 时间戳并可插拔同步、用户讨论与决策请求三要素（阻塞原因/等待对象/已尝试路径） | `src/evilswe/blackboard/`、`config/blackboard-model.json` | `tests/test_blackboard_*.py`、`scripts/blackboard_demo.py`、`sh scripts/ci_check.sh` |

任务构件的需求/方案/任务拆解见 [docs/issue-12/spec.md](./docs/issue-12/spec.md)、[docs/issue-12/plan.md](./docs/issue-12/plan.md)、[docs/issue-12/task.md](./docs/issue-12/task.md)；模型构件的需求/方案/任务拆解见 [docs/issue-14/spec.md](./docs/issue-14/spec.md)、[docs/issue-14/plan.md](./docs/issue-14/plan.md)、[docs/issue-14/task.md](./docs/issue-14/task.md)；持久化构件的需求/方案/任务拆解见 [docs/issue-16/spec.md](./docs/issue-16/spec.md)、[docs/issue-16/plan.md](./docs/issue-16/plan.md)、[docs/issue-16/task.md](./docs/issue-16/task.md)；中断恢复构件的需求/方案/任务拆解见 [docs/issue-18/spec.md](./docs/issue-18/spec.md)、[docs/issue-18/plan.md](./docs/issue-18/plan.md)、[docs/issue-18/task.md](./docs/issue-18/task.md)；组织配置构件的需求/方案/任务拆解见 [docs/issue-20/spec.md](./docs/issue-20/spec.md)、[docs/issue-20/plan.md](./docs/issue-20/plan.md)、[docs/issue-20/task.md](./docs/issue-20/task.md)；黑板协作构件的需求/方案/任务拆解见 [docs/issue-22/spec.md](./docs/issue-22/spec.md)、[docs/issue-22/plan.md](./docs/issue-22/plan.md)、[docs/issue-22/task.md](./docs/issue-22/task.md)；五层记忆构件的需求/方案/任务拆解见 [docs/issue-24/spec.md](./docs/issue-24/spec.md)、[docs/issue-24/plan.md](./docs/issue-24/plan.md)、[docs/issue-24/task.md](./docs/issue-24/task.md)；上下文管理构件的需求/方案/任务拆解见 [docs/issue-26/spec.md](./docs/issue-26/spec.md)、[docs/issue-26/plan.md](./docs/issue-26/plan.md)、[docs/issue-26/task.md](./docs/issue-26/task.md)；成员交接构件的需求/方案/任务拆解见 [docs/issue-30/spec.md](./docs/issue-30/spec.md)、[docs/issue-30/plan.md](./docs/issue-30/plan.md)、[docs/issue-30/task.md](./docs/issue-30/task.md)；GitHub 网关构件的需求/方案/任务拆解见 [docs/issue-32/spec.md](./docs/issue-32/spec.md)、[docs/issue-32/plan.md](./docs/issue-32/plan.md)、[docs/issue-32/task.md](./docs/issue-32/task.md)；需求分析构件的需求/方案/任务拆解见 [docs/issue-34/spec.md](./docs/issue-34/spec.md)、[docs/issue-34/plan.md](./docs/issue-34/plan.md)、[docs/issue-34/task.md](./docs/issue-34/task.md)。

---

## 文档索引

| 文档 | 内容 | 版本 | 状态 |
|---|---|---|---|
| [docs/srs-v1.0.md](./docs/srs-v1.0.md) | 软件需求规格说明书 v1.0：1~18 章需求正文；§13 非功能目标引用量化基线，§17 未决项收敛为「默认基线 + 升级条件」与 ADR 登记 | v1.0 | 需求基线（待所有者确认默认裁决） |
| [docs/nfr-baseline.md](./docs/nfr-baseline.md) | 12 项非功能指标量化基线：目标值 / 测量口径 / 告警线 / 验收场景；含性能与并发、可用性与数据、成本、RTO/RPO | v1.0 | 基线（M7 前按实测复核） |
| [docs/milestones.md](./docs/milestones.md) | M1~M8 出口判据、出口通用规则、AC-01~AC-10 覆盖矩阵与里程碑×AC 网格、ADR 决策窗口 | v1.0 | 基线 |
| [docs/adr/README.md](./docs/adr/README.md) | 16 份架构决策记录（ADR）索引：状态、优先级、决策窗口 | v1.0 | P0 六项与 ADR-0007/0008/0009 accepted，其余 7 项 proposed（详见索引） |

### 快速入口

| 想了解 | 去看 |
|---|---|
| 产品定位、设计理念、产品范围 | [SRS §1~§3](./docs/srs-v1.0.md#1-项目概述) |
| 组织、Worker、SOUL、人力资源 | [SRS §4](./docs/srs-v1.0.md#4-组织与人员需求) |
| 黑板协作、持久化记忆、上下文管理 | [SRS §5](./docs/srs-v1.0.md#5-组织协作与知识管理需求) |
| 架构设计与架构分析 | [SRS §7](./docs/srs-v1.0.md#7-软件架构设计与分析需求) |
| 守卫与双门禁 | [SRS §9](./docs/srs-v1.0.md#9-守卫与质量保障需求) |
| 非功能目标（性能/并发/可用性/成本/恢复） | [SRS §13](./docs/srs-v1.0.md#13-非功能性需求) 与 [NFR 基线](./docs/nfr-baseline.md) |
| 十个核心验收场景（AC-01~AC-10） | [SRS §15](./docs/srs-v1.0.md#15-核心验收场景) |
| 里程碑出口判据与 AC 覆盖 | [docs/milestones.md](./docs/milestones.md) |
| 16 项架构研究项的决策状态 | [ADR 索引](./docs/adr/README.md) |

---

## 术语表

术语与 SRS v0.1 保持一致，v1.0 未改名、未造新词。

| 术语 | 含义 | 出处 |
|---|---|---|
| 微核 | 提供身份、生命周期、任务、调度、通信、持久化、恢复、权限、门禁执行、资源、成本、审计、异常与外部操作恢复等基础能力的平台内核 | [SRS §2.2](./docs/srs-v1.0.md#22-微核与-worker)、[§12](./docs/srs-v1.0.md#12-微核与平台基础能力需求) |
| Worker | 拥有持久身份的组织成员，按部门、岗位、能力、记忆与权限承担专业工作 | [SRS §4.2](./docs/srs-v1.0.md#42-worker-身份与人格) |
| SOUL | 描述 Worker 岗位职责、工作原则、专业定位与行为边界的持久文本 | [SRS §4.3](./docs/srs-v1.0.md#43-soul) |
| 黑板 | 以群聊形式呈现的组织共享协作空间（目标、任务、进度、讨论、成果、评审、决策） | [SRS §5.1](./docs/srs-v1.0.md#51-黑板协作) |
| 守卫 | 承担独立检查、评估与质量保障职责的特殊 Worker，提交评价结论 | [SRS §9.1](./docs/srs-v1.0.md#91-守卫定义) |
| 门禁 | 微核依据守卫结论决定工作能否继续推进的机制 | [SRS §9.5](./docs/srs-v1.0.md#95-双门禁机制) |
| 接口契约 | 跨部门/跨模块共同确认的接口职责、数据语义、异常与兼容性约定 | [SRS §7.6](./docs/srs-v1.0.md#76-接口与契约设计) |
| 任务文档 | 可独立执行的工作说明（目标、依据、范围、输入输出、契约、验收标准） | [SRS §7.9](./docs/srs-v1.0.md#79-任务文档) |
| AC | 核心验收场景（AC-01~AC-10），首版能力的验收口径 | [SRS §15](./docs/srs-v1.0.md#15-核心验收场景) |
| NFR | 非功能性需求（NFR-001~NFR-012），数值定义集中在 NFR 基线 | [NFR 基线](./docs/nfr-baseline.md) |
| ADR | 架构决策记录，登记待决架构研究项及其候选方案 | [ADR 索引](./docs/adr/README.md) |

---

## 结构校验

本仓库自带零依赖的文档结构与一致性校验（Python 3.8+），提交前须重跑：

```bash
python3 scripts/check_docs.py
```

校验范围：文档存在性、12 项 NFR 字段完整、§17.1 七项 / §17.2 十六项 ADR、AC-01~AC-10 覆盖矩阵、里程碑×AC 网格与覆盖矩阵逐格一致、里程碑「适用指标」覆盖其首次达成 AC 的指标、ADR 评估维度与 NFR 属性一致、SRS 版本说明一致、Markdown 相对链接无死链。任一项失败返回非零退出码。

---

## 文档基线约定

1. **数值单一来源**：一切性能、并发、可用性、成本、恢复数值只在 [docs/nfr-baseline.md](./docs/nfr-baseline.md) 定义；其他文档一律引用，不复制数值。
2. **里程碑判据单一来源**：M1~M8 出口判据与 AC 覆盖只在 [docs/milestones.md](./docs/milestones.md) 定义。
3. **ADR 状态纪律**：各项 ADR 状态以 [docs/adr/README.md](./docs/adr/README.md) 索引为准（P0 六项与 ADR-0007/0008/0009 `accepted`、其余 7 项 `proposed`）；**未转正的 ADR 不得作为实现依据**；决策由架构设计部门评估、所有者确认后写入。
4. **版本纪律**：基线演进以新版本追加（v1.0 → v1.1 …），保留历史基线可追溯，不改写既有数值。
5. **复核时点**：v1.0 数值在 M7（真实项目交付）前按实测复核。

---

## 仓库结构

```
.
├── README.md              # 本文件：文档索引、术语表与实现基线
├── config/
│   ├── identity-attributes.json  # 身份属性目录（NFR-004 扩展点）
│   ├── soul-fields.json           # SOUL 头部字段目录（八要素，NFR-004 扩展点）
│   ├── model-catalog.json         # 模型目录与入/出单价声明（NFR-004 扩展点）
│   └── organization-model.json    # 组织模型：部门/小组字段与初始清单（NFR-004 扩展点）
│   ├── blackboard-model.json      # 黑板模型：十类消息/三类空间/性能目标（NFR-004 扩展点）
│   ├── memory-model.json          # 记忆模型：五层/命名空间/来源/状态/召回口径（NFR-004 扩展点）
│   ├── context-model.json         # 上下文模型：区块/预算/裁剪/过期/边界/摘要（NFR-004 扩展点）
│   └── handover-model.json        # 交接模型：触发类型/七类内容项/状态机/接手时限（NFR-004 扩展点）
│   └── requirements-analysis.json # 需求分析规则目录：线索词/推测规则/歧义与冲突/缺失维度/非功能类目/验收模板（NFR-004 扩展点）
├── src/evilswe/
│   ├── identity/          # 身份模型、属性目录、持久化、六态状态机、注册表
│   ├── soul/              # SOUL 字段目录、文档模型、版本链存储、注册表与热更新
│   ├── task/              # 任务模型、七态状态机、DAG 依赖调度、容量账本/背压、内存 store、注册表（可选持久化钩子/门禁）
│   ├── model/             # 模型目录、权限核验、短期凭据/provider 通道、调用记账/拒证、注册表门面
│   ├── persistence/       # 单库多命名空间落盘、检查点/恢复、产物绑定与游离扫描、持久化任务 store
│   ├── recovery/          # 中断检测（心跳/失联/超时）、恢复编排（同 ID 续跑/阻塞原因码）、步骤守卫、恢复时间线
│   └── organization/      # 组织目录/模型、自持原子存储、变更编排、负责人机制、操作日志、临时小组到期撤销
│   ├── blackboard/        # 黑板目录/信封、追加式 JSONL 日志、群聊/看板/任务投影、空间与消息编排、组织/任务/决策桥接
│   ├── memory/            # 五层记忆目录/条目模型、自持命名空间存储（同库原子写）、四类写入通道、分层召回、冲突与失效管理
│   ├── context/           # 上下文目录/模型/快照存储、四区块组装门面、裁剪硬保留、跨会话重建、确定性摘要
│   └── handover/          # 交接目录/交接包模型/自持原子存储、七类内容项采集、流程状态机、权限移交、零丢失与计时
│   └── requirements/      # 需求目录/条目与假设模型/自持原子存储、识别与分类、澄清对话、验收条件与示例、文档追溯编排
├── tests/                 # 单元测试（unittest，零依赖；含 test_task_*.py、test_model_*.py、test_persistence_*.py、test_recovery_*.py、test_organization_*.py、test_blackboard_*.py、test_memory_*.py、test_context_*.py、test_handover_*.py、test_github_*.py、test_requirements_*.py）
├── scripts/
│   ├── check_docs.py      # 文档结构与一致性校验（零依赖）
│   ├── check_undefined_names.py  # 未定义名静态检查（零依赖 AST，未定义名拦截）
│   ├── ci_check.sh        # CI 自检门禁：文档校验 + 静态检查 + 单测用例数断言 + 演示
│   ├── identity_restart_demo.py  # 跨实例读回十项属性演示（M1 判据 ①）
│   ├── soul_demo.py       # SOUL 加载/修订/追溯/热更新演示（M1 判据 ① SOUL 部分 + M2 判据 ⑤ 构件级）
│   ├── task_demo.py       # 任务单任务时间线 + 依赖任务对时间线 + 背压/性能演示（M1 判据 ① 任务部分）
│   ├── model_demo.py      # 合法模型调用 + 越权拒绝留证演示（M1 判据 ① 模型部分 + ③）
│   ├── persistence_demo.py # 落库/间隔检查点/重启恢复/产物绑定门禁演示（M1 判据 ② 落库部分）
│   ├── recovery_demo.py   # kill -9 注入 + 同 ID 恢复续跑 + 步骤去重比对演示（M1 判据 ④ / AC-08 任务级）
│   └── organization_demo.py # 组织配置化部门/小组创建·调整·撤销·到期演示（M2 判据 ①）
│   ├── blackboard_demo.py # 黑板空间/十类消息/群聊/任务同步/决策/用户参与/性能演示（M2 判据 ② + AC-02）
│   ├── memory_demo.py     # 五层写入→召回/四类通道/冲突标记/失效排除/top-20 时延演示（M2 判据 ③）
│   ├── context_demo.py    # 四区块组装/快照跨会话重建/过期排除/边界拒绝/新成员摘要演示（M2 判据 ④ 交接支撑 + AC-04）
│   ├── handover_demo.py   # 交接包打包/零丢失比对/权限移交/旧身份越权拒绝/接手计时演示（M2 判据 ④ + AC-04）
│   └── github_demo.py     # 授权绑定/内容与指定 commit 读取/留证抽样/越权与凭据窗口演示（M3 判据 ① + GH-001~003）
│   └── requirements_demo.py # 一句话需求→文档/假设标记/澄清提问/验收条件与示例/追溯演示（M3 判据 ② + RE-002~008）
├── ci/
│   └── github-actions-ci.yml  # Actions 工作流模板（需 workflow scope 的维护者落地）
└── docs/
    ├── srs-v1.0.md        # 软件需求规格说明书 v1.0（1~18 章）
    ├── nfr-baseline.md    # 12 项 NFR 量化基线
    ├── milestones.md      # M1~M8 出口判据与 AC 覆盖矩阵
    ├── issue-8/           # 身份与生命周期管理的需求/方案/任务拆解
    ├── issue-10/          # SOUL 表达与版本演进的需求/方案/任务拆解
    ├── issue-12/          # 任务管理与调度的需求/方案/任务拆解
    ├── issue-14/          # 模型调用与权限核验的需求/方案/任务拆解
    ├── issue-16/          # 持久化与检查点的需求/方案/任务拆解
    ├── issue-18/          # 任务级中断恢复的需求/方案/任务拆解
    ├── issue-20/          # 组织配置与部门负责人的需求/方案/任务拆解
    ├── issue-22/          # 黑板协作构件的需求/方案/任务拆解
    ├── issue-24/          # 五层持久化记忆构件的需求/方案/任务拆解
    ├── issue-26/          # 面向任务的上下文管理构件的需求/方案/任务拆解
    ├── issue-30/          # 成员交接构件的需求/方案/任务拆解
    ├── issue-32/          # GitHub 仓库绑定与源码读取构件的需求/方案/任务拆解
    ├── issue-34/          # 自然语言需求分析构件的需求/方案/任务拆解
    └── adr/
        ├── README.md      # ADR 索引与骨架模板
        └── ADR-0001..0016 # 16 份架构决策记录（P0 六项与 ADR-0007/0008/0009 accepted、其余 proposed）
```

### 本地验证

```bash
python3 scripts/check_docs.py                                   # 文档门禁
python3 scripts/check_undefined_names.py                        # 未定义名静态检查（零依赖 AST）
python3 -m unittest discover -s tests -p "test_*.py"            # 全量单测
python3 -m unittest discover -s tests -p "test_task_*.py" -v    # 任务构件单测
python3 -m unittest discover -s tests -p "test_model_*.py" -v   # 模型构件单测
python3 -m unittest discover -s tests -p "test_persistence_*.py" -v  # 持久化构件单测
python3 -m unittest discover -s tests -p "test_recovery_*.py" -v     # 中断恢复构件单测
python3 -m unittest discover -s tests -p "test_recovery_kill.py" -v  # kill -9 注入 10 次回归
python3 -m pytest -q                                            # 单测（pytest 口径）
python3 scripts/identity_restart_demo.py                        # 跨实例读回演示
python3 scripts/soul_demo.py                                    # SOUL 加载/修订/热更新演示
python3 scripts/task_demo.py                                    # 任务生命周期/调度演示
python3 scripts/model_demo.py                                   # 模型调用/权限核验演示
python3 scripts/persistence_demo.py                             # 持久化/检查点/重启恢复演示
python3 scripts/recovery_demo.py                                # kill 注入/恢复续跑/去重比对演示
python3 -m unittest discover -s tests -p "test_blackboard_*.py" -v   # 黑板协作构件单测
python3 scripts/organization_demo.py                            # 组织配置化部门/小组/负责人/到期撤销演示
python3 scripts/blackboard_demo.py                              # 黑板空间/十类消息/群聊/任务同步/决策/用户/性能演示
python3 -m unittest discover -s tests -p "test_memory_*.py" -v   # 五层持久化记忆构件单测
python3 scripts/memory_demo.py                                  # 五层写入→召回/四类通道/冲突标记/失效排除/top-20 时延演示
python3 -m unittest discover -s tests -p "test_context_*.py" -v  # 上下文管理构件单测
python3 -m unittest discover -s tests -p "test_check_undefined_names.py" -v  # 静态检查门禁用例
python3 scripts/context_demo.py                                 # 四区块组装/快照跨会话重建/过期排除/边界拒绝/新成员摘要演示
python3 -m unittest discover -s tests -p "test_handover_*.py" -v  # 成员交接构件单测
python3 scripts/handover_demo.py                                # 交接包/零丢失/权限移交/越权拒绝/接手计时演示
python3 -m unittest discover -s tests -p "test_github_*.py" -v   # GitHub 网关构件单测
python3 scripts/github_demo.py                                  # 授权绑定/内容与指定 commit 读取/留证抽样/越权拒绝演示
sh scripts/ci_check.sh                                          # 十五步 CI 门禁
```

---

## 变更记录

| 版本 | 日期 | 变更内容 |
|---|---|---|
| v1.10 | 2026-12-21 | 新增 GitHub 只读网关构件（授权绑定、内容/文件树读取、指定 commit 版本读取、读取留证并入项目记忆、短期只读凭据窗口）实现状态、M3 判据 ① 演示、ADR-0009 转正、CI 第十五步与文档索引 |
| v1.9 | 2026-12-21 | 新增成员交接构件（七类内容项交接包、流程状态机、已决事项零丢失校验、权限移交与旧成员回收、NFR-010 接手计时、checksum 版本绑定）实现状态、交接演练演示、CI 第十四步与文档索引 |
| v1.8 | 2026-12-21 | 承接 #28 复核 PR #27：修复缺省配置路径与非法任务原因码 `NameError`；新增零依赖未定义名静态检查（CI 第 2/13 步）；`boundary.project_isolation` 关闭即配置错误 fail-closed；快照 `checkpoint_id` 校验检查点存在性与任务归属；文档/跟踪对齐 #28 |
| v1.7 | 2026-12-19 | 新增面向任务的上下文管理构件（四区块组装、决策硬保留裁剪、`context_snapshots` 快照与跨会话重建、过期识别、项目边界拒绝、新成员确定性摘要）实现状态、跨会话重建演示、CI 第十二步与文档索引 |
| v1.6 | 2026-12-19 | 新增五层持久化记忆构件（个人/小组/部门/项目/组织条目模型、单库多命名空间、四类写入通道、分层合并召回 top-20、冲突识别标记、失效管理）实现状态、M2 判据 ③ 演示、CI 第十一步与文档索引 |
| v1.5 | 2026-12-19 | 新增黑板协作构件（部门/跨部门共享空间、十类消息追加式日志、群聊/看板/任务投影、任务双向同步、决策版本绑定、用户决策三要素）实现状态、AC-02/性能演示、CI 第十步与文档索引 |
| v1.4 | 2026-12-19 | 新增组织配置构件（部门/工作小组/负责人机制）实现状态、配置操作日志/临时小组到期撤销演示、ADR-0007/0008 转正、CI 第九步与文档索引 |
| v1.3 | 2026-12-19 | 新增任务级中断恢复构件（K-007）实现状态、kill -9 注入/同 ID 续跑/步骤去重演示、CI 第八步与文档索引 |
| v1.2 | 2026-12-19 | 新增持久化与检查点构件（K-006）实现状态、单库多命名空间落盘/检查点恢复/产物绑定门禁演示与文档索引 |
| v1.1 | 2026-12-18 | 新增模型调用与权限核验构件（K-010/K-008）实现状态、模型目录配置、演示与文档索引 |
| v1.0 | 2026-12-14 | 建立需求基线：SRS v1.0（§13/§17 收敛）、NFR 量化基线、M1~M8 出口判据与 AC 覆盖矩阵、16 份 ADR 骨架，并回填本索引 |
| v0.1 | 2026-12-14 | 初始 SRS 讨论稿（需求分析阶段） |