# Issue #20 任务拆解

| 属性 | 内容 |
|---|---|
| Issue | #20 |
| 上游 | [spec.md](./spec.md)、[plan.md](./plan.md) |
| 版本 | v1.0（2026-12-19） |

## 竖切片顺序（每片红→绿，一个原子提交）

| # | 切片 | 测试 seam | 红（失败测试） | 绿（最小实现） | 判据 |
|---|---|---|---|---|---|
| 1 | 组织配置目录 + 记录模型校验 | `OrganizationCatalog` / `validate_record` | `tests/test_organization_model.py`：kinds/fields/初始 7 部门、非法配置、ID/前缀/职责/负责人/上限/到期校验 | `organization/{constants,errors,catalog,model}.py` + `config/organization-model.json` | 配置声明可用；非法结构拒绝 |
| 2 | 原子存储 + 创建/调整/撤销/操作日志 | `OrganizationManager` + `OrganizationStore` | `tests/test_organization_manager.py`：持久化读回、重复 ID、挂靠部门、版本递增、撤销后禁调整、日志五要素、≥10 并存 | `organization/{store,manager}.py`、`organization/__init__.py` | 全路径通过；日志可追溯（NFR-006） |
| 3 | 负责人机制 + 身份同步回滚 | `assign_lead`、`update_attributes` seam | `tests/test_organization_lead.py`、`tests/test_organization_identity_sync.py`：指派/替换留痕、负责人必须为成员、身份不存在、同步失败整笔回滚、department/role 同步 | `manager.py` 负责人与同步路径 | 权责可追溯（ORG-006）；零改核使用身份公共 API |
| 4 | 临时小组到期撤销 | `purge_expired(now)` + 注入时钟 | `tests/test_organization_expiry.py`：未到期不撤销、到期撤销事件、幂等、常设小组不受影响 | `manager.py` 到期扫描 | ORG-007 证据成立 |
| 5 | 演示 + CI 第 9 步 + 零改核校验 + 文档/ADR | `scripts/organization_demo.py`、`git diff` 基线 | `tests/test_organization_no_kernel_change.py`（先红：无组织模块/存在改核） | 演示脚本、`ci_check.sh`、README、`docs/issue-20/`、ADR-0007/0008 转正 | 演示退出码 0；CI 九步全绿；check_docs 退出 0 |

## 依赖

- 切片 2 依赖切片 1；切片 3 依赖切片 2；切片 4 依赖切片 2；切片 5 依赖 1~4 全绿与 ADR 转正。
- 身份依赖为已合入的 `IdentityRegistry` 公共 API，不需要修改 `src/evilswe/identity/`。

## 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 全量单测 | `python3 -m unittest discover -s tests -q` | `Ran N tests`（N>0）且结尾 `OK` |
| 新增组织单测 | `python3 -m unittest discover -s tests -p "test_organization_*.py" -v` | 全部通过（含边界/错误路径/回滚） |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| ADR 转正 | `grep -l "## 9. 决策" docs/adr/ADR-000[78]*.md \| wc -l` | 输出 2；索引状态 accepted |
| 微核零改动 | `python3 -m unittest discover -s tests -p "test_organization_no_kernel_change.py"`（用例头部注入 `src/` 到 `sys.path`，可独立执行；内部 `git diff <merge-base> -- src/evilswe`，基线经 `EVILSWE_BASELINE_REF` / `origin/<base>` 解析） | 无 organization 之外的路径；取不到基线时 fail-closed（浅克隆请用 `fetch-depth: 0`） |
| 演示 | `python3 scripts/organization_demo.py` | 退出码 0；输出 ≥10 并存快照与 `expire` 事件 |
| CI | `sh scripts/ci_check.sh` | 九步全绿，`CI 结果：PASS` |

## 范围守卫

- 不实现黑板协作（任务 08）、记忆分层（任务 09）、成员交接（任务 11）、编制动态算法（M6 任务 27）。
- 不修改 `src/evilswe/{identity,soul,task,model,persistence,recovery}` 源码；成员同步仅经 `IdentityRegistry.update_attributes()`。
- 不扩展 persistence 命名空间、不改 `evilswe-state.json` schema。
- ADR 决策后不改写历史；后续调整走新 ADR 并标 `superseded`。