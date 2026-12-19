# Issue #22 任务拆解

| 属性 | 内容 |
|---|---|
| Issue | #22 |
| 上游 | [spec.md](./spec.md)、[plan.md](./plan.md) |
| 版本 | v1.0（2026-12-19） |

## 竖切片顺序（每片红→绿，一个原子提交）

| # | 切片 | 测试 seam | 红（失败测试） | 绿（最小实现） | 判据 |
|---|---|---|---|---|---|
| 1 | 消息目录 + 信封校验 | `BlackboardCatalog` / `validate_message` | `tests/test_blackboard_model.py`：十类声明齐备、非法配置、未知 kind、缺必需字段、seq/message_id 形态 | `blackboard/{constants,errors,catalog,model}.py` + `config/blackboard-model.json` | 十类消息可声明；非法消息拒绝且原因码稳定 |
| 2 | 追加式日志 + 投影 | `BlackboardStore` / `ChatProjection` | `tests/test_blackboard_store.py`：追加不改写、跨实例读回、seq 连续、并发追加不丢条、群聊/看板/任务视图重建一致、延迟 P95 统计 | `blackboard/{store,projection}.py` | 日志为唯一事实源；投影可重放；呈现延迟可统计 |
| 3 | 空间 + 发布/订阅 + 决策 + 用户参与 | `BlackboardManager` | `tests/test_blackboard_space.py`、`tests/test_blackboard_decision.py`、`tests/test_blackboard_user.py`：组织空间建立与成员同步、授权校验、归档拒收、协商空间成员并集、订阅扇出、决策三绑定与导出、用户决策请求三要素 | `blackboard/{manager,__init__}.py` | 十类消息可收发；正式决策可追溯（NFR-006）；用户请求可执行（NFR-009） |
| 4 | 组织/任务桥接 + 决策钩子 | `OrganizationSpaceSync` / `TaskBoardSync` / `DecisionSyncHook` | `tests/test_blackboard_task_sync.py`：事件→消息、消息→任务表、双向去重、钩子异常隔离、组织变更重同步 | `blackboard/integration.py` | 任务表双向同步成立；零改核仅用公共 API |
| 5 | 性能/AC-02 演示 + CI 第 10 步 + 零改核 + 文档 | `scripts/blackboard_demo.py`、`git diff` 基线 | `tests/test_blackboard_performance.py`、`tests/test_blackboard_no_kernel_change.py`（先红：无 blackboard 目录/存在改核） | 演示脚本、`ci_check.sh` 第 10 步、README、`docs/issue-22/`、零改核白名单 | 吞吐 ≥50 msg/s、P95 ≤2 s；演示退出码 0；CI 十步全绿 |

## 依赖

- 切片 2 依赖切片 1；切片 3 依赖切片 2；切片 4 依赖切片 3；切片 5 依赖 1~4 全绿。
- 组织空间建立依赖任务 07（Issue #20）已合入的 `OrganizationManager.snapshot()`/记录字段，任务同步依赖任务 03（Issue #12）的 `event_hook` 契约，均只调用公共 API。

## 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 全量单测 | `python3 -m unittest discover -s tests -q` | `Ran N tests`（N>0）且结尾 `OK` |
| 新增黑板单测 | `python3 -m unittest discover -s tests -p "test_blackboard_*.py" -v` | 全部通过（含边界/错误路径/去重/异常隔离） |
| 性能门禁 | `python3 -m unittest discover -s tests -p "test_blackboard_performance.py" -v` | 吞吐 ≥50 msg/s、呈现延迟 P95 ≤2 s |
| 零改核 | `python3 -m unittest discover -s tests -p "test_*no_kernel_change.py"`（基线经 `EVILSWE_BASELINE_REF` / `origin/<base>` + merge-base 解析，fail-closed） | 仅 `src/evilswe/{organization,blackboard}/` 内的新增/改动 |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| 演示 | `python3 scripts/blackboard_demo.py` | 退出码 0；输出压测（真实时钟延迟段，N=2000）、AC-02 简单/复杂任务、决策导出、用户往返证据 |
| 授权面 | `python3 -m unittest discover -s tests -p "test_blackboard_*.py"` | 成员授予/归档缺内部凭证即拒绝；用户署名 = 载荷主体；认领写回不采信载荷 worker_id |
| CI | `sh scripts/ci_check.sh` | 十步全绿，`CI 结果：PASS` |

## 范围守卫

- 不实现记忆分层（任务 09）、需求→任务工程链路（M3+）、跨部门决定写回文档的落地（M4 任务 19 只留钩子）、前端 UI / WebSocket 推送。
- 不修改 `src/evilswe/{identity,soul,task,model,persistence,recovery,organization}` 源码；桥接仅用公共 API 与 `event_hook` 组合。
- 不扩展 `evilswe-state.json` schema；黑板自持 `spaces/` 目录（append-only JSONL + 空间元数据）。
- 消息只追加不改写：删除/更正以新消息表达（`kind=discussion`/`decision_record` 重新发布），不原地修改历史。