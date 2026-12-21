# Issue #34 任务拆解

| 属性 | 内容 |
|---|---|
| Issue | #34 |
| 上游 | [spec.md](./spec.md)、[plan.md](./plan.md) |
| 版本 | v1.0（2026-12-21） |

## 竖切片顺序（每片红→绿，一个原子提交）

| # | 切片 | 测试 seam | 红（失败测试） | 绿（最小实现） | 判据 |
|---|---|---|---|---|---|
| 1 | 配置目录 + 条目模型 + 存储 | `RequirementsCatalog.load` / `RequirementsStore` | `tests/test_requirements_analysis.py` 中配置 fail-closed 与命名空间自持用例先失败 | `requirements/{constants,errors,catalog,model,store}.py` + `config/requirements-analysis.json` | 缺段/空规则拒绝；checksum + 原子写 |
| 2 | 明确需求提取（RE-002） | `RequirementsManager.analyze` → `items` | 一句话无输出 / 无 trace_id 先红 | `analyzer.extract_items` | ≥1 条 `functional` 条目、`REQ-00N` 连续、幂等去重 |
| 3 | 潜在需求推测与假设标记（RE-003） | `analyze` → `assumptions` | 假设缺失 `basis`/`verify_by` 先红 | `analyzer.infer_latent` | `status=hypothesis` + `basis` + `verify_by`；无依据拒绝登记 |
| 4 | 歧义 / 冲突 / 遗漏（RE-004） | `analyze` → `issues` | 模糊词、正反模态、缺失维度均无输出先红 | `analyzer.detect_issues` | 三类各至少一条，附 `basis` |
| 5 | 业务场景澄清提问（RE-005） | `RequirementsDialogue.ask_many/answer`（`manager.open_dialogue` / `answer`） | 提问未落黑板、回答不改状态先红 | `dialogue.py`（黑板 `request_user_decision` / `add_user_discussion`） | 提问含三要素；回答后 `clarified`；无回复 `pending` |
| 6 | 功能/非功能分类（RE-006） | `analyze` → `classification` | 非功能项未分类、量化阈值取自基线先红 | `analyzer.classify` + `quantifier_pattern` | 类目命中；阈值仅取原文，缺失即歧义 |
| 7 | 验收条件与示例（RE-008） | `acceptance.build_acceptance` | 条件与示例不成对先红 | `acceptance.py` + `acceptance_templates` | 一对一；未量化项 `measurable=False` |
| 8 | 结构化文档 + 追溯 + 版本（NFR-002/006） | `analyze` 返回值 / `render_markdown` / `verify_traceability` | 游离条目计数 > 0 先红 | `manager.py` | 追溯 ID 齐备、游离 0、`version`+`version_history` |
| 9 | 修订输入（RE-007 输入侧） | `build_revision_input` | 无 `base_version`/`target` 先红 | `manager.py`（修订族） | `target=task-14`、`pending_versioning`、原文档版本不变 |
| 10 | 演示 + CI + 文档 + 零改核 | 演示脚本 / `ci_check.sh` / `git diff` 基线 | `tests/test_requirements_no_kernel_change.py` 先红 | `scripts/requirements_demo.py`、`scripts/ci_check.sh` 第 16 步、README 索引行、`docs/issue-34/`、`organization/baseline.py` 单点增列 `requirements` | 演示退出码 0；CI 16 步全绿 |

## 依赖

- 切片 2~9 依赖 1；7 依赖 6；8 依赖 2~7；9 依赖 8；10 依赖 1~9 全绿。
- 对话通道消费任务 08 的 `blackboard` 公共 API（`request_user_decision` / `add_user_discussion`），
  落库消费任务 05 的同库原子写纪律，均只调公共 API、不改其源码。
- 零改核白名单唯一例外：`organization/baseline.py` 的 `COMPONENT_DIRS` 单点增列 `requirements`。

## 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 全量单测 | `python3 -m unittest discover -s tests -p "test_*.py"` | `Ran N tests`（N>0）且结尾 `OK` |
| 新增需求单测 | `python3 -m unittest discover -s tests -p "test_requirements_*.py" -v` | 全部通过（含边界/错误路径/正反例） |
| 零改核 | `python3 -m unittest discover -s tests -p "test_requirements_no_kernel_change.py" -v` | 仅 `src/evilswe/requirements/` 新增 + 白名单单点增列 |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| 静态检查 | `python3 scripts/check_undefined_names.py` | 退出码 0 |
| 演示 | `python3 scripts/requirements_demo.py` | 退出码 0；一句话 → 文档 + 验收条件 + 假设标记 + 澄清提问证据 |
| CI | `sh scripts/ci_check.sh` | 16 步全绿，`CI 结果：PASS` |

## 范围守卫

- 不实现需求版本管理与变更影响分析（任务 14）、架构设计（M4）、GitHub 侧需求关联（GH-010）。
- 不修改既有微核模块源码（唯一例外：`organization/baseline.py` 的 `COMPONENT_DIRS` 单点增列）。
- 不预置 NFR 基线数值：非功能量化阈值只来自用户原文，缺失即登记歧义/遗漏并提问。