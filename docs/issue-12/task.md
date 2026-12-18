# Issue #12 任务拆解

| 属性 | 内容 |
|---|---|
| Issue | #12 |
| 上游 | [spec.md](./spec.md)、[plan.md](./plan.md) |
| 版本 | v1.0（2026-12-18） |

## 竖切片顺序（每片一次红→绿，一个原子提交）

| # | 切片 | 测试 seam | 红（失败测试） | 绿（最小实现） | 判据 |
|---|---|---|---|---|---|
| 1 | 任务模型 + 内存 store + 七态状态机 + 基础生命周期 | `Task`、`InMemoryTaskStore`、`TaskLifecycle`、`TaskRegistry` | `tests/test_task_model.py` + `tests/test_task_lifecycle.py`：ID/往返/非法结构/export 契约；create→publish→claim→complete 历史可查；未知 ID、终态、paused→completed 直跳、身份不存在/未启动 | `task/{constants,errors,model,lifecycle,store,registry,__init__}.py` | 单任务全生命周期可查；错误路径稳定原因码 |
| 2 | 依赖就绪 / 环检测 + 调度容量账本 + 背压 + 开销计时 | `TaskRegistry.create/add_dependency/claim`、`TaskScheduler.{ready,admit,snapshot,timing_stats}` | `tests/test_task_dependencies.py` + `tests/test_task_scheduler.py` + `tests/test_task_performance.py`：B 在 A 完成前 claim 拒 `dependency_not_ready`；环检测；单项目第 9 个排队+背压；平台第 33 对象 overflow+事件+total 口径；200 步 P95 ≤2 s | `task/scheduler.py` 完整账本与 `registry` 接入 | 依赖按序；并发上限与背压可见；性能达标 |
| 3 | 阻塞元数据 + 暂停/恢复语义 + 状态上报 | `TaskRegistry.report_status/block/pause/resume` | `tests/test_task_blocked_pause.py`：blocked 缺 `reason_code`/`responsible_department` 拒绝；阻塞查询输出齐备；`pause` 仅 `running`；`resume` 复原产物与历史；重复完成 | `lifecycle` 阻塞守卫 + `registry` 暂停/恢复/上报 | 阻塞带原因码与责任部门；暂停恢复不清零 |
| 4 | 演示 + CI 第 5 步 + README + 文档对齐 | `scripts/task_demo.py`、`scripts/ci_check.sh` | —（演示脚本属证据链，随实现补齐） | `scripts/task_demo.py`（单任务时间线 + 依赖任务对时间线）、`scripts/ci_check.sh` 第 5 步、`README.md` 目录/实现状态/验证命令、`docs/issue-12/` | 演示退出码 0；CI 五步全绿；`check_docs.py` 退出 0 |

## 依赖

- 切片 1 无依赖（仅复用 `identity` 只读身份查询与时钟）。
- 切片 2 依赖切片 1（scheduler 接入 registry/store）；切片 3 依赖切片 1~2（暂停/阻塞释放槽位并推动队列）。
- 切片 4 依赖切片 1~3 全绿。

## 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 全量单测 | `python3 -m unittest discover -s tests -p "test_*.py"` | `Ran N tests` 且 `N>0`、结尾 `OK` |
| 新增单测 | `python3 -m unittest discover -s tests -p "test_task_*.py" -v` | 全部通过（含错误路径与性能） |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| 演示 | `python3 scripts/task_demo.py` | 退出码 0，输出单任务时间线与依赖任务对时间线 |
| CI | `sh scripts/ci_check.sh` | 五步全绿，`CI 结果：PASS` |

## 范围守卫

- 不实现模型调用（任务 04）、持久化落盘（任务 05）、中断恢复（任务 06）、业务级任务分解（任务 19）、抢占调度。
- 不复制 NFR 数值到实现代码以外的文档，一律引用 [nfr-baseline.md](../nfr-baseline.md)。
- 不改动 `src/evilswe/identity/` 与既有测试语义；仅新增 `src/evilswe/task/` 与测试/演示/文档。