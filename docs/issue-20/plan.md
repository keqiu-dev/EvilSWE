# Issue #20 方案设计：组织配置与部门负责人

| 属性 | 内容 |
|---|---|
| Issue | #20 |
| 上游 | [spec.md](./spec.md) |
| 依赖构件 | [issue-8](../issue-8/plan.md)（身份模型/属性目录/公共 API） |
| 版本 | v1.0（2026-12-19） |

## 1. 构件定位与依赖方向

```
             +--------------------------+         +---------------------------+
  Kernel --> | organization             |  ---->  | identity (issue-8)        |
             |  catalog / model         |         |  get / get_attributes     |
             |  store (self-contained)  |         |  update_attributes        |
             |  manager                 |         +---------------------------+
             +--------------------------+
                        |
                        +--> config/organization-model.json（声明，不改核）
```

- `organization` 单向依赖 `identity` 的公共门面 API；被依赖方不反向 import 组织构件，既有模块源码零改动（NFR-004）。
- 组织记录由组织构件自持 JSON 文件，不扩展 `persistence` 命名空间（扩展常量属改核）。
- 负责人机制按 ADR-0007 固定指派；工作量估算口径按 ADR-0008 历史基准 + 类比（深度落地在 M6 任务 27，本构件只提供成员表/上限 seam）。

## 2. 目录结构

```
config/organization-model.json     # 对象类型、字段声明、初始 7 部门与示例小组
src/evilswe/organization/
├── __init__.py                    # 门面导出
├── constants.py                   # 类型/状态/动作/原因码/默认上限
├── errors.py                      # OrganizationError + 稳定原因码
├── catalog.py                     # 配置加载与字段/类型校验（NFR-004 扩展点）
├── model.py                       # OrganizationRecord 校验与规范化（要求带时区时间戳）
├── store.py                       # 单对象 JSON + operations.json + bindings.json 原子写
├── baseline.py                    # 零改核门禁比较基线解析（用例与演示同源）
└── manager.py                     # 创建/调整/撤销/负责人/到期/成员绑定账本/操作日志
scripts/organization_demo.py       # M2 判据 ① 演示（接入 ci_check.sh 第 9 步）
tests/test_organization_*.py       # 模型/管理/负责人/到期/身份同步/零改核
```

## 3. 数据模型

| 字段 | 类型 | 说明 |
|---|---|---|
| `object_id` | string | `dept_*` / `grp_*`，与类型前缀一致 |
| `kind` | string | `department` / `group` |
| `name` | string | 名称；部门成员同步 `department`，小组成员同步 `role` |
| `responsibilities` | list[string] | 工作职责（非空，ORG-002） |
| `decision_authority` | list[string] | 决策权限（ORG-006） |
| `lead_worker_id` | string/null | 负责人，必须是成员（ADR-0007） |
| `members` | list[string] | Worker 身份 ID，去重且 ≤`member_limit` |
| `member_limit` | int | 默认 8（单项目并行 Worker 硬约束） |
| `parent_department` | string/null | 小组挂靠部门；部门为空 |
| `expires_at` | string/null | 临时小组到期 UTC ISO-8601（ORG-007） |
| `status` | string | `active` / `revoked` |
| `version` | int | 记录版本，每次变更 +1（NFR-006） |
| `created_at` / `updated_at` | string | UTC ISO-8601 |
| `lead_history` | list | 负责人变更：被替换人、操作者、时间、理由 |

## 4. 关键流程

### 4.1 创建

1. 校验类型与配置声明、`object_id` 唯一、挂靠部门存在且为 active 部门。
2. 规范化记录（职责非空、成员去重、上限校验、负责人 ∈ 成员、`expires_at` 仅小组）。
3. 成员身份同步：先读 before 快照，逐个 `update_attributes()`；任一失败回滚已改成员并抛 `identity_sync_failed`。
4. 原子落盘组织记录 → 追加操作日志 `create`；若落盘失败回滚身份属性。

### 4.2 调整

仅允许配置声明为 mutable 的字段；锁定 `object_id/kind/status/version/created_at/updated_at/lead_history/lead_worker_id`——**负责人变更必须经 `assign_lead()`**，否则会绕过 `lead_history` 留痕（ADR-0007 §9 / ORG-006）。合并后重新校验，版本 +1，成员同步与回滚同创建；日志记录改动字段的 before/after。

### 4.3 负责人指派

负责人必须是成员且身份存在（若装配身份注册表）；替换时追加 `lead_history`（`worker_id`/`replaced`/`actor`/`at`/`reason`），版本 +1，日志动作 `assign_lead`。

### 4.4 撤销与到期

`revoke` 将状态置 `revoked`、版本 +1、日志动作 `revoke`，撤销后不可再调整/重复撤销。撤销部门时若仍有活跃子小组，**拒绝撤销**（原因码 `has_active_children`，先撤销或转移子小组），避免 `parent_department` 悬空导致半锁死状态。`purge_expired(now)` 扫描 active 且 `expires_at <= now` 的小组，逐条撤销并记 `expire` / `expired`；重复调用幂等。撤销即整笔释绑成员（见 4.6）。`expires_at` / `now` 必须是**带时区**的 UTC ISO-8601（naive 时间戳在校验期以 `invalid_field` 拒绝，不把 TypeError 漏到比较处）。

### 4.5 操作日志（NFR-006）

`operations.json`（原子重写）每条包含：`seq`、`action`、`kind`、`object_id`、`object_version`、`actor`、`reason`、`at`、`git_sha`、`before`、`after`、`conflicts`、`evidence.config`。日志追加在 `operations.lock` 独占锁内完成 load→append→save（并发不丢条目）；组织记录落盘后日志追加失败时回滚记录与身份绑定，保持审计链闭合。

### 4.6 成员绑定账本（双写一致 + 单值属性冲突）

`bindings.json` 记录每个 Worker 的 `department`/`role` 被哪些组织对象占用、以及首次绑定前的原值：

- 绑定：成员进组时写入生效值（`name`），并把占用对象追加到 `owners`（最后写入者生效）。
- 释绑：成员移出 / 对象撤销 / 到期撤销时，从 `owners` 移除该对象，重算生效值——仍有活跃占用方则回落其名称，否则回到首次绑定前原值（**R1：不再留下未回滚的 department/role**）。
- 冲突检测（R3）：`department`/`role` 是 identity 单值属性（NFR-004 不可改核），并存占用时按 `conflict_policy` 处置——`overwrite`（默认）留痕到操作日志 `conflicts` 字段并可由 `attribute_conflicts()` 查询，`reject` 直接以 `identity_attribute_conflict` 拒绝。
- 改名：仅当本对象是末位活跃占用者时才更新 identity 单值属性；非末位改名不夺权（生效值仍取末位占用者）。
- 落盘顺序：身份属性 → 账本 → 组织记录；组织记录落盘失败时同时回滚身份属性与账本。

## 5. 测试 seam

- 模型 seam：`OrganizationCatalog.load/from_dict`、`validate_record`（纯结构，不触盘）。
- 编排 seam：`OrganizationManager.create*/adjust/assign_lead/revoke/purge_expired/snapshot/operation_log/attribute_conflicts`。
- 身份 seam：真实 `IdentityRegistry`（`get/get_attributes/update_attributes`），失败注入用包装注册表验证回滚。
- 零改核 seam：`evilswe.organization.baseline.require_baseline_ref` + `git diff <merge-base> -- src/evilswe`；基线按 `EVILSWE_BASELINE_REF` → `origin/<base>` → 本地分支解析，取不到即 fail-closed（不在浅克隆下静默 skip）。

## 6. ADR 转正

- ADR-0007：§4.1 评估结论 + `## 9. 决策` 选方案 A 固定指派；状态与索引改 `accepted`。
- ADR-0008：§4.1 评估结论 + `## 9. 决策` 选方案 A 历史基准 + 类比估算；深度落地留 M6 任务 27。
- 同步 `docs/adr/README.md`、SRS §17.2 状态表述与根 README 文档索引，保持 `check_docs.py` 一致。

## 7. 风险与回滚

- 组织记录为唯一事实源；身份同步失败整笔回滚，不产生半边写入。
- 原子写失败不遗留临时文件（`finally` 清理）。
- 若上线后发现组织记录与身份属性冲突，可删除组织存储目录并由配置重建（不触碰微核数据）。