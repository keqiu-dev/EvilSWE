# Issue #18 任务拆解

| 属性 | 内容 |
|---|---|
| Issue | #18 |
| 上游 | [spec.md](./spec.md)、[plan.md](./plan.md) |
| 版本 | v1.0（2026-12-19） |

## 竖切片顺序（每片一次红→绿，一个原子提交）

| # | 切片 | 测试 seam | 红（失败测试） | 绿（最小实现） | 判据 |
|---|---|---|---|---|---|
| 1 | 心跳登记 + 中断检测（四种原因码、幂等、可见延迟 ≤30 s） | `InterruptionDetector`（`record_heartbeat` / `mark_instance_lost` / `report_interruption` / `scan` / `interruptions`） | `tests/test_recovery_detection.py`：心跳超时 / 实例失联 / 进程被 kill / 无心跳四种原因码；重复登记与重复扫描不增事件；检测延迟 ≤30 s | `recovery/{constants,errors,detector}.py` | 原因码稳定可查；幂等成立；可见延迟满足 NFR-009 |
| 2 | 恢复编排 + 同 ID 续跑 + 阻塞原因码（任务最小扩展） | `RecoveryManager.recover` / `recover_interrupted`、`TaskRegistry.block(kernel_actor=True)`、`TASK_TRANSITION_TABLE[(created/pending_claim/paused, blocked)]` | `tests/test_recovery_manager.py`：上下文六要素；同 `task_id` 重入队；无检查点/损坏/身份不可用/容量不足 → blocked + 原因码 + 责任部门 + `recovery_blocked`；终态不重复恢复 | `recovery/manager.py`、`task/{constants,lifecycle,registry,__init__}.py` | 续跑沿用原 ID；不可恢复必带原因码 + 部门；既有测试无回归 |
| 3 | 步骤幂等守卫 + 时间线/RTO | `StepGuard.run_step` / `duplicate_executions`、`RecoveryTimeline.{timeline,episodes,recovery_events}` | `tests/test_recovery_steps.py`：已确认步骤跳过且 action 未调用；失败不确认可重试；成功即检查点；重复计数 0；RTO 与检查点间隔 ≤60 s；两次 episode 独立 | `recovery/{steps,timeline}.py`、`recovery/__init__.py` | 已确认步骤零重复；时间线可查询留证 |
| 4 | kill -9 注入 10 次回归 + 演示 + CI 第 8 步 + README + 文档 | `scripts/recovery_demo.py`、`tests/test_recovery_kill.py` | `tests/test_recovery_kill.py`：10 次子进程 `SIGKILL` 全部恢复（先跑成红：无实现时失败） | `scripts/recovery_demo.py`、`scripts/ci_check.sh` 第 8 步、`README.md`、`docs/issue-18/` | 10/10 恢复；最差/中位 RTO ≤300 s；间隔 ≤60 s；重复 0；演示退出码 0；CI 八步全绿 |

## 依赖

- 切片 1 无内部依赖（标准库 + `identity.clock` + `persistence.work_records`）。
- 切片 2 依赖切片 1（检测结果作为恢复输入）与任务 05 检查点 API。
- 切片 3 依赖切片 1/2（steps 用 `persistence.mark_step`/`write_checkpoint`，timeline 汇总两者事件）。
- 切片 4 依赖切片 1~3 全绿。

## 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 全量单测 | `python3 -m unittest discover -s tests -p "test_*.py"` | `Ran N tests` 且 `N>0`、结尾 `OK` |
| 新增恢复单测 | `python3 -m unittest discover -s tests -p "test_recovery_*.py" -v` | 全部通过（含边界/错误路径） |
| kill 注入回归 | `python3 -m unittest discover -s tests -p "test_recovery_kill.py" -v` | 10/10 恢复，RTO 最差/中位 ≤300 s |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| 演示 | `python3 scripts/recovery_demo.py` | 退出码 0，输出注入时间线 + 恢复状态 + 去重比对 |
| CI | `sh scripts/ci_check.sh` | 八步全绿，`CI 结果：PASS` |

## 范围守卫

- 不实现外部操作幂等对账（任务 33）、沙箱损坏重建（任务 21）、多机 HA/分布式锁。
- 不改写 `identity` / `soul` / `task` 既有核心语义：`task/` 只增原因码、一条迁移边与默认关闭的阻塞 seam。
- 不新增落库命名空间、不改 `evilswe-state.json` schema（恢复事件与心跳复用 `work_records`）。
- NFR 数值口径引用 [nfr-baseline.md](../nfr-baseline.md)，不在实现代码以外复制阈值表。