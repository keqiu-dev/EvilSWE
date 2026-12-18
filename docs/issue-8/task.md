# Issue #8 任务拆解

| 属性 | 内容 |
|---|---|
| Issue | #8 |
| 上游 | [spec.md](./spec.md)、[plan.md](./plan.md) |
| 版本 | v1.0（2026-12-15） |

## 竖切片顺序（每片一次红→绿，一个原子提交）

| # | 切片 | 测试 seam | 红（失败测试） | 绿（最小实现） | 判据 |
|---|---|---|---|---|---|
| 1 | 属性目录配置化（NFR-004） | `AttributeCatalog.load` | `test_attribute_catalog.py`：十项属性齐备、类型/必填/可变性可读、非法配置拒绝、新增属性不改代码 | `catalog.py` + `config/identity-attributes.json` | 新增属性用例只改配置即通过 |
| 2 | 身份模型与唯一标识 | `WorkerIdentity.create` / `to_dict` / `from_dict` | `test_identity_model.py`：十项属性存在、ID 唯一且不可变、序列化往返等值、`extension` 承载体（FR-1.3）、旧档案缺失非必填属性取默认值（FR-2.2） | `model.py` | 十项属性名与 SRS §4.2 逐字对应 |
| 3 | 持久化与跨实例读回 | `JsonFileStore.save/load` + `IdentityRegistry.load` | `test_restart_recovery.py`：新 store 实例读回十项属性逐项相等 | `store.py` | 重启后档案完整（验收项 3） |
| 4 | 六态状态机合法迁移 | `IdentityRegistry.transition` | `test_lifecycle_state_machine.py` 正向：8 条合法迁移逐条 | `lifecycle.py` | 每条合法迁移有测试（验收项 1） |
| 5 | 非法迁移与守卫拒绝 | 同上 | 同文件负向：非法迁移 `illegal_transition`、终态 `terminal_state`、守卫原因码 | `errors.py` + 守卫 | 拒绝并带原因码（验收项 2、NFR-009） |
| 6 | 档案查询与属性修改（NFR-005） | `get` / `get_attributes` / `update_attributes` | `test_identity_registry.py`：调岗/晋升、不可变属性拒绝、未知 ID、uptime 连续 | `registry.py` | 变更不重启内核（验收项 4） |
| 7 | Experience 任务索引挂接 | `append_experience` | 同文件：索引追加、状态结转、随档案持久化 | `registry.py` + `model.py` | 索引可追溯（验收项 5） |
| 8 | 演示与 CI 门禁 | `scripts/identity_restart_demo.py` / CI | 演示脚本输出重启前后比对 + uptime 对比 | CI workflow | M1 判据 ① 身份部分证据链 |

## 依赖

- 切片 1、2 无依赖，可并行读；3 依赖 2；4 依赖 2、3；5 依赖 4；6 依赖 3、4；7 依赖 6；8 依赖 1~7。
- 全部切片都不触碰 `scripts/check_docs.py` 与 `docs/` 既有基线文档（NFR 数值不复制，只引用）。

## 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 单测 | `python3 -m unittest discover -s tests -p "test_*.py"` | `Ran N tests` 且 `N>0`、结尾 `OK` |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| 演示 | `python3 scripts/identity_restart_demo.py` | 退出码 0 且输出十项属性比对 `OK` |
| CI | `sh scripts/ci_check.sh`（工作流模板 `ci/github-actions-ci.yml`） | 三步串行全绿且单测 `Ran N tests`（N>0） |

## 范围守卫

- 不实现 SOUL 语义与版本演进（任务 02）、任务调度（任务 03）、权限核验（任务 04）、检查点/中断恢复（任务 05）。
- 不复制 NFR 数值，一律引用 [nfr-baseline.md](../nfr-baseline.md)。