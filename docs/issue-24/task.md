# Issue #24 任务拆解

| 属性 | 内容 |
|---|---|
| Issue | #24 |
| 上游 | [spec.md](./spec.md)、[plan.md](./plan.md) |
| 版本 | v1.0（2026-12-19） |

## 竖切片顺序（每片红→绿，一个原子提交）

| # | 切片 | 测试 seam | 红（失败测试） | 绿（最小实现） | 判据 |
|---|---|---|---|---|---|
| 1 | 配置目录 + 条目模型 | `MemoryCatalog` / `validate_entry` | `tests/test_memory_model.py`：五层声明齐备、非法配置拒绝、层级↔范围一致、绑定/来源/状态/时间戳校验 | `memory/{constants,errors,catalog,model}.py` + `config/memory-model.json` | 条目必含来源/适用范围/有效状态；非法配置与越层条目被拒 |
| 2 | 五命名空间存储 + 归归属强制 | `MemoryStore` | `tests/test_memory_store.py`：未知命名空间拒绝、越层写入拒绝、五层隔离、同库与 persistence 互操作、原子写无残留 | `memory/store.py`、`memory/__init__.py` | 同一库文件承载五层；既有命名空间不受影响 |
| 3 | 四类写入通道 | `MemoryManager.settle_*` / `link_project_artifact` / `register_organization_experience` | `tests/test_memory_channels.py`：工作记录→个人、黑板三类消息→小组/部门、产物→项目、组织登记；非沉淀消息与缺主体拒绝 | `memory/manager.py`（通道部分） | 四类通道端到端成立，绑定沿用来源记录 |
| 4 | 分层召回 + 冲突 + 失效 | `MemoryManager.recall` / `detect_conflicts` / `flag_conflicts` / `expire` / `supersede` | `tests/test_memory_recall.py`、`tests/test_memory_conflict.py`：合并去重、top-20 截断、范围隔离（含项目跨项目默认拒绝）、冲突正反例、失效排除与可追溯 | `memory/manager.py`（召回/冲突/失效部分） | 五层合并 top-20 成立；失效与冲突可审计 |
| 5 | 性能 + 演示 + CI + 文档 | `scripts/memory_demo.py`、`git diff` 基线 | `tests/test_memory_performance.py`、`tests/test_memory_no_kernel_change.py`（先红：无 memory 目录 / 1 万条超预算） | 演示脚本、`ci_check.sh` 第十一步、README、`docs/issue-24/`、零改核白名单 | 1 万条 top-20 P95 ≤1.5 s；演示退出码 0；CI 11 步全绿 |

## 依赖

- 切片 2 依赖切片 1；切片 3 依赖切片 2；切片 4 依赖切片 3；切片 5 依赖 1~4 全绿。
- 写作通道依赖任务 05（Issue #16）`WorkRecordLog`/`ArtifactCatalog` 与任务 08（Issue #22）
  黑板消息，均只调用公共 API；组织经验登记接口按任务 30 需要的形态预留。

## 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 全量单测 | `python3 -m unittest discover -s tests -p "test_*.py"` | `Ran N tests`（N>0）且结尾 `OK` |
| 新增记忆单测 | `python3 -m unittest discover -s tests -p "test_memory_*.py" -v` | 全部通过（含边界/错误路径/正反例） |
| 性能门禁 | `python3 -m unittest discover -s tests -p "test_memory_performance.py" -v` | 1 万条 top-20 P95 ≤1.5 s（冷路径采样） |
| 零改核 | `python3 -m unittest discover -s tests -p "test_*no_kernel_change.py"` | 仅 `src/evilswe/{organization,blackboard,memory}/` 内的新增/改动 |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| 演示 | `python3 scripts/memory_demo.py` | 退出码 0；输出五层写入→召回、四类通道、冲突标记、失效排除、时延统计 |
| CI | `sh scripts/ci_check.sh` | 11 步全绿，`CI 结果：PASS` |

## 范围守卫

- 不实现上下文组装与窗口管理（任务 10）、跨项目隔离用例验证（任务 10）、需求/架构文档
  结构化存储（M3/M4）、交接包导出（任务 11）。
- 不修改 `src/evilswe/{identity,soul,task,model,persistence,recovery,organization,blackboard}`
  源码；只调用其公共 API 与常量。
- 不扩展 `evilswe-state.json` 的既有四个命名空间语义；memory 只追加五个 `memory_*` 命名空间。
- 失效不物理删除：删除能力不提供，失效以状态 + `history` 表达。