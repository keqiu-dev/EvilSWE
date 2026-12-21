# Issue #34 需求文档：自然语言需求分析（需求对话流 / 识别 / 分类 / 验收条件）

| 属性 | 内容 |
|---|---|
| Issue | #34 · 完成任务 [`todo/13-task13-requirements-analysis.md`](../../todo/13-task13-requirements-analysis.md) |
| 里程碑 | M3 · 出口判据 ②（从自然语言需求产出需求文档与验收条件） |
| 需求来源 | [SRS v1.0 §6.1/§6.2](../srs-v1.0.md)（RE-001~RE-008）、[milestones.md §2](../milestones.md) M3 出口判据 ② |
| 非功能依据 | NFR-002（需求条目携带追溯 ID）、NFR-003（推测假设与提问建议附依据）、NFR-004（新增岗位不改微核）、NFR-006（需求文档版本化、游离条目 0） |
| 架构依据 | [ADR-0001](../adr/ADR-0001-microkernel-boundary.md)（微核边界）、[ADR-0005](../adr/ADR-0005-blackboard-context.md)（需求讨论期黑板与上下文衔接）、[ADR-0009](../adr/ADR-0009-promotion-model-allocation.md)（需求分析阶段模型档位） |
| 前置依赖 | 任务 04 模型调用与权限核验（Issue #14）、任务 05 持久化（Issue #16）、任务 07 组织配置与部门职责（Issue #18）、任务 08 黑板/对话通道（Issue #22），均已合入 `main` |
| 版本 | v1.0（2026-12-21） |

## 1. 目标

把一句自然语言需求转换为**结构化的需求文档**，并给出成对的验收条件与验收示例：

1. 需求对话流：用户自然语言输入接入，需求分析 Worker 经黑板/对话通道就业务场景发起澄清提问（RE-005）。
2. 需求识别：明确需求提取（RE-002）、潜在需求推测并标记待验证假设（RE-003，假设附推测依据）、歧义/冲突/遗漏识别（RE-004）。
3. 需求分类：功能需求与非功能需求（RE-006），非功能需求引用**目标项目**的可量化表述，不预置 EvilSWE 自身 NFR 基线数值。
4. 验收条件与示例：为需求建立验收条件与验收示例（RE-008），两者成对出现。
5. 结构化需求文档：条目携带追溯 ID（NFR-002）、登记版本号并预留版本化（NFR-006）、游离条目 0、假设附依据（NFR-003）、不改微核（NFR-004）。
6. 敏捷迭代衔接：产出用户反馈修订输入（RE-007 的执行归任务 14 的版本管理）。

成功标准 = `python3 scripts/requirements_demo.py` 从一句输入产出文档 + 验收条件；新增单元测试覆盖识别/假设标记/歧义冲突遗漏/分类/验收条件与示例/无核改；`python3 -m unittest discover -s tests -p "test_*.py"` 全绿；`python3 scripts/check_docs.py` 与 `sh scripts/ci_check.sh` 退出码 0。

## 2. 工作项（做）

| 编号 | 工作项 | 出处 |
|---|---|---|
| R1 | `config/requirements-analysis.json`：显式需求线索词、推测规则、歧义标记、冲突模态对、缺失维度、非功能类目规则、量化阈值模式、验收模板（NFR-004 扩展点，单一真值） | Spec Technical Approach |
| R2 | `src/evilswe/requirements/{constants,errors,catalog,model,store}.py`：稳定闭集常量、稳定原因码、配置加载与结构校验、条目模型与校验、自持命名空间 + 原子写 | Spec Affected Modules |
| R3 | `analyzer.py`：明确需求提取（RE-002）、潜在需求推测 + 待验证假设标记 + 依据（RE-003）、歧义/冲突/遗漏识别（RE-004）、功能与非功能分类（RE-006） | todo/13 §工作范围 1/2/3 |
| R4 | `dialogue.py`：复用黑板用户对话通道发起业务场景澄清提问（RE-005），记录对话流与澄清结果；无回复保持 pending 不阻塞 | todo/13 §工作范围 1、ADR-0005 |
| R5 | `acceptance.py`：为每条需求建立验收条件与验收示例（RE-008），成对出现；非功能项以「目标项目量化阈值」为可测判据 | todo/13 §工作范围 4、RE-006 |
| R6 | `manager.py`：组装结构化需求文档（追溯 ID、版本号留位、假设标记、游离条目 0）、渲染 Markdown、登记修订输入（RE-007）、完整性统计 | todo/13 §工作范围 4/5、NFR-002/006 |
| R7 | `tests/test_requirements_*.py`（识别 / 假设 / 歧义冲突遗漏 / 分类 / 验收条件与示例 / 文档追溯 / 无核改），`scripts/requirements_demo.py`、`scripts/ci_check.sh` 第 16 步、`ci/github-actions-ci.yml` 注释同步 | Spec Acceptance Criteria |
| R8 | 文档：`docs/issue-34/{spec,plan,task}.md`、根 README 构件索引行、`organization/baseline.py` 的 `COMPONENT_DIRS` 单点增列 `requirements` | Spec Acceptance Criteria、NFR-004 |

## 3. 不做（范围守卫）

- 不实现需求版本管理与变更影响分析（任务 14）；本任务只产出修订输入（RE-007 的执行归任务 14）。
- 不实现架构设计（M4）、不实现 GitHub 侧需求关联（任务 14 的 GH-010）。
- 不引入真实模型调用为默认路径：分析由确定性规则目录驱动，`model` 权限核验通道作为可选注入 seam 保留用途声明，不消耗配额。
- 不修改既有微核模块源码（`identity`/`task`/`model`/`persistence`/`organization`/`blackboard`/`memory`/`context`/`handover`/`github`）；唯一例外是 `organization/baseline.py` 的 `COMPONENT_DIRS` 单点增列。
- 不预置 EvilSWE 自身的 NFR 基线数值（如 `docs/nfr-baseline.md` 的量化阈值）——非功能需求的量化阈值只能来自用户输入，缺失即登记为歧义/遗漏并提问。

## 4. 验收标准

- [ ] 从一句自然语言输入产出需求文档与验收条件（证据：`scripts/requirements_demo.py` 输出）。
- [ ] 潜在需求推测带待验证假设标记且附推测依据（`status=hypothesis` + `basis` + `verify_by`）。
- [ ] 歧义/冲突/遗漏识别输出且经业务场景提问澄清（对话流记录含提问与回答；无回复时为 `pending`）。
- [ ] 功能与非功能需求分类完整，非功能项量化阈值仅取自用户输入、不预置基线数值。
- [ ] 验收条件与验收示例成对出现（一对一，计数器相等；孤立示例 0）。
- [ ] 需求文档条目携带追溯 ID 且游离条目 0（NFR-002 / NFR-006），文档登记版本号与版本历史。
- [ ] 既有微核源码零改动（唯一例外：`organization/baseline.py` 的 `COMPONENT_DIRS` 单点增列 `requirements`）。
- [ ] 新增测试覆盖识别 / 假设标记 / 歧义冲突遗漏 / 分类 / 验收条件与示例 / 边界与错误路径（空输入、无量化阈值、澄清无回复、损坏记录）。
- [ ] `python3 -m unittest discover -s tests -p "test_*.py"` 输出 `Ran N tests`（N>0）且 `OK`。
- [ ] `python3 scripts/check_docs.py` 退出码 0；`python3 scripts/check_undefined_names.py` 退出码 0；`sh scripts/ci_check.sh` 输出 `CI 结果：PASS`（16 步）。