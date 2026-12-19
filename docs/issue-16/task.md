# Issue #16 任务拆解

| 属性 | 内容 |
|---|---|
| Issue | #16 |
| 上游 | [spec.md](./spec.md)、[plan.md](./plan.md) |
| 版本 | v1.0（2026-12-19） |

## 竖切片顺序（每片一次红→绿，一个原子提交）

| # | 切片 | 测试 seam | 红（失败测试） | 绿（最小实现） | 判据 |
|---|---|---|---|---|---|
| 1 | 单库多命名空间落盘 + 原子写 + 任务/产物/工作记录查询 | `JsonPersistenceStore`、`PersistentTaskStore`、`ArtifactCatalog`、`WorkRecordLog` | `tests/test_persistence_store.py`：写入后新实例读回完整、绑定字段校验、游离产物 0、原子写失败回退 | `persistence/{constants,errors,store,model,artifacts,work_records,task_store}.py` | 落库查询完整；原子写失败旧库不变；游离产物计数 0 |
| 2 | 检查点间隔 + 恢复加载 + 损坏拒绝 + kill 重启 | `CheckpointManager`、`PersistenceManager`（`record_artifact`/`recover`/`mark_step`） | `tests/test_persistence_recovery.py`：冷启动 None、间隔序列 ≤60 s、损坏/半写拒绝、子进程 kill 后恢复到最近检查点且步骤完整、产物丢失率 0 | `persistence/{checkpoint,manager}.py`、`persistence/__init__.py` | 重启恢复至最近检查点；间隔满足 NFR-001；产物零丢失 |
| 3 | 任务状态机接入钩子 + 完成态产物门禁 | `TaskRegistry`（`event_hook`/`completion_validator`）、`TaskLifecycle`、`TaskRegistry.complete` | `tests/test_persistence_task_integration.py`：跨实例读回、迁移写工作记录、按间隔检查点、未绑定产物完成被拒且状态不变、间隔到期时 complete/block 检查点含本次新增 artifact_refs 且 recover 后不丢 | `task/{errors,lifecycle,registry,__init__}.py` + `persistence/manager.py` 钩子 | 钩子接入无回归；未绑定产物无法进入完成态；完成/阻塞迁移事件与检查点快照含本次产物 |
| 4 | 演示 + CI 第 7 步 + README + 文档对齐 | `scripts/persistence_demo.py`、`scripts/ci_check.sh` | —（演示脚本属证据链，随实现补齐） | `scripts/persistence_demo.py`、`scripts/ci_check.sh` 第 7 步、`README.md`、`docs/issue-16/` | 演示退出码 0；CI 七步全绿；`check_docs.py` 退出 0 |

## 依赖

- 切片 1 无依赖（仅标准库；复用 `identity.clock.utc_now` 与 `task` 错误口径）。
- 切片 2 依赖切片 1（检查点/产物/工作记录共用单库与原子写）。
- 切片 3 依赖切片 2（管理器作为钩子与门禁注入 `TaskRegistry`）。
- 切片 4 依赖切片 1~3 全绿。

## 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 全量单测 | `python3 -m unittest discover -s tests -p "test_*.py"` | `Ran N tests` 且 `N>0`、结尾 `OK` |
| 新增单测 | `python3 -m unittest discover -s tests -p "test_persistence_*.py" -v` | 全部通过（含错误路径与 kill 重启） |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| 演示 | `python3 scripts/persistence_demo.py` | 退出码 0，输出检查点时间序列/恢复比对/产物绑定扫描 |
| CI | `sh scripts/ci_check.sh` | 七步全绿，`CI 结果：PASS` |

## 范围守卫

- 不实现中断续跑调度（任务 06）、记忆分层存储（任务 09）、外部操作幂等对账（任务 33）。
- 不修改 `identity/`、`soul/`、`model/` 既有语义；`task/` 仅新增可选回调与门禁，不改既有状态机迁移表。
- 不复制 NFR 数值到实现代码以外的文档，一律引用 [nfr-baseline.md](../nfr-baseline.md)。