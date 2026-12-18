# Issue #10 任务拆解

| 属性 | 内容 |
|---|---|
| Issue | #10 |
| 上游 | [spec.md](./spec.md)、[plan.md](./plan.md) |
| 版本 | v1.0（2026-12-18） |

## 竖切片顺序（每片一次红→绿，一个原子提交）

| # | 切片 | 测试 seam | 红（失败测试） | 绿（最小实现） | 判据 |
|---|---|---|---|---|---|
| 1 | 字段目录配置化（NFR-004） | `SoulFieldCatalog.load` | `test_soul_load.py` 目录组：八要素齐备、类型/必填可读、非法配置拒绝、新增字段只改配置、基线字段不可删 | `config/soul-fields.json` + `soul/{constants,errors,catalog}.py` | 新增字段用例只改配置即通过（FR-1.2） |
| 2 | 文档模型 + 存储 + 安装/加载 + 身份挂接 | `SoulRegistry.install` / `load_current` / `IdentityRegistry.get_soul_reference` | 同文件加载组：安装首版、八要素完整读回、指针写入身份档案、指针回落/超前、身份 API 返回引用、soul 属性结构自洽 | `soul/{model,store,registry,__init__}.py` + `identity/{model,registry}.py` 增强 | 启动加载当前版本八要素完整（验收项 1） |
| 3 | 修订与追溯（含负向防护） | `SoulRegistry.revise` / `history` / `SoulFileStore.save_version` | `test_soul_revision.py` + `test_soul_history.py`：修订递增、增量合并、元数据齐备；匿名覆盖拒绝、缺元数据拒绝、缺 git sha 拒绝、重复安装/未知 Worker 拒绝；版本链升序、目录派生、损坏存储报错 | `revise` / `history` 实现与防覆盖守卫 | 修订产生新版本且历史可查（验收项 2）；匿名覆盖被拒绝（验收项 4） |
| 4 | 热更新（NFR-005） | `SoulRegistry.reload_if_newer` / `load_current` | `test_soul_hot_reload.py`：任务步间隙加载新版本、pid/started_at 不变、uptime 单调、任务状态连续 | 热加载语义（无长缓存 + reload_if_newer 封装） | 仅替换 SOUL 不重启、任务不中断（验收项 3、5） |
| 5 | 演示 + 文档 + README | `scripts/soul_demo.py` | — | demo（加载→工作步→修订→热更新→uptime 证据）+ `docs/issue-10/` + README 实现状态段 | M1 判据 ① SOUL 部分 + M2 判据 ⑤ 构件级证据链 |

## 依赖

- 切片 1 无依赖；2 依赖 1；3 依赖 2；4 依赖 3；5 依赖 1~4。
- 切片 2 涉及 `identity/model.py` / `registry.py` 修改——只增强、不改状态机与既有 API 语义；跑全量回归（既有 90 项）确认无破坏。
- 全部切片不触碰 `scripts/check_docs.py` 与 `docs/` 既有基线文档（NFR 数值不复制，只引用）。

## 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 单测（验收口径） | `python3 -m pytest -q` | 全绿，含既有 90 项无回归 |
| 单测（CI 口径） | `python3 -m unittest discover -s tests -p "test_*.py"` | `Ran N tests` 且 `N>0`、结尾 `OK` |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| 演示 | `python3 scripts/soul_demo.py` | 退出码 0 且输出 uptime 连续 + 任务状态连续记录 |

## 范围守卫

- 不实现记忆/上下文（任务 09/10）、完成度自动评估（M4/M5 守卫）、任务匹配（任务 03）、按岗位批量初始化（任务 07）。
- 不复制 NFR 数值，一律引用 [nfr-baseline.md](../nfr-baseline.md)。
- SOUL 版本模型不为任务 07 预留批量接口（待决事项口径：协商扩展，不回改本版本模型）。
