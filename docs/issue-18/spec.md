# Issue #18 需求文档：任务级中断恢复（K-007）

| 属性 | 内容 |
|---|---|
| Issue | #18 · 完成任务 `todo/06-task6-interruption-recovery.md` |
| 里程碑 | M1 · 出口判据 ④（进程被 kill 后任务在 ≤5 min 内续跑且不重复执行已确认步骤） |
| 需求来源 | [SRS v1.0 §12](../srs-v1.0.md)（K-007 恢复「支持运行中断后的任务恢复」）、[milestones.md](../milestones.md) §2 M1 出口判据 ④ / §3 AC-08（任务级首次覆盖） |
| 非功能依据 | [nfr-baseline.md](../nfr-baseline.md) NFR-001（RTO ≤5 min、检查点间隔 ≤60 s）、NFR-009（中断/恢复事件可见延迟、阻塞态必带原因码）、NFR-011（恢复用例入回归集） |
| 架构依据 | [ADR-0001](../adr/ADR-0001-microkernel-boundary.md)（恢复由微核调度而非 Worker 自治）、[ADR-0002](../adr/ADR-0002-worker-restart.md)（实例崩溃后重建 + 身份恢复 + 任务续跑）、[ADR-0004](../adr/ADR-0004-memory-layering.md)（单库多命名空间） |
| 上游任务文档 | [todo/06-task6-interruption-recovery.md](../../todo/06-task6-interruption-recovery.md) |
| 前置依赖 | 任务 03（[Issue #12](https://gitcode.com/keqiu-dev/EvilSWE/issues/12) / 任务状态机与调度）、任务 05（[Issue #16](https://gitcode.com/keqiu-dev/EvilSWE/issues/16) / 持久化与检查点），均已合入 `main` |
| 版本 | v1.0（2026-12-19） |

## 1. 目标

在微核内核侧实现任务级中断恢复构件（K-007），把任务 05 已落地的「检查点 + 已完成步骤标记」接成闭环：

1. **中断检测**：识别进程/实例死亡（心跳过期 / 实例失联 / 进程被 kill）的 `running` 任务，落 `interruption_detected` 事件并记录稳定原因码（`process_killed` / `instance_lost` / `heartbeat_timeout` / `unknown_interruption`）。
2. **续跑调度**：从最近检查点重建任务上下文（身份、SOUL 版本引用、任务状态与进度、产物引用、已完成步骤标记），**沿用原 `task_id`** 重新入队续跑；恢复过程中不可继续时落 `blocked` 且必带原因码 + 责任部门（NFR-009）。
3. **步骤幂等判定**：带步骤守卫的执行入口——已确认步骤跳过且不执行动作；未确认步骤执行成功后**立即**固化步骤标记 + 检查点再确认；步骤执行日志可去重比对（重复计数 0）。
4. **恢复时间线**：记录中断 / 检测 / 恢复开始 / 恢复后首个有效步骤时间戳、RTO、检查点时间戳序列（间隔 ≤60 s）、原因码与恢复状态，可查询留证。

完成判据 = 10 次 `kill -9` 注入全部恢复（最差/中位 RTO ≤5 min、检查点间隔 ≤60 s）+ 已确认步骤重复计数 0 + 中断原因码与恢复事件可查询（可见延迟 ≤30 s）+ AC-08 任务级演示留证 + 恢复用例入回归集 + `python3 scripts/check_docs.py` 退出码 0。

## 2. 范围

### 2.1 做

| 编号 | 工作项 | 出处 |
|---|---|---|
| R1 | `src/evilswe/recovery/` 分层：`constants` / `errors` / `detector` / `manager` / `steps` / `timeline` / `__init__` | Spec §Affected Modules |
| R2 | 中断原因码闭集 + 恢复事件 kind 闭集 + 心跳/检测间隔常量（检测扫描 ≤30 s）；恢复事件与心跳复用 `work_records` 命名空间（不改单库 schema） | Spec Technical Approach 1/2 |
| R3 | `InterruptionDetector`：`record_heartbeat`（幂等去重）、`mark_instance_lost`、`report_interruption`（幂等）、`scan`（启动即扫 + 周期 ≤30 s，识别 heartbeat_timeout / instance_lost / unknown_interruption） | NFR-009、todo/06「工作范围」1 |
| R4 | `RecoveryManager.recover`：`PersistenceManager.recover` 取最近检查点 → `IdentityRegistry.get` / `get_soul_reference` 组装恢复上下文 → 经 `TaskRegistry` 同 `task_id` 重新入队；检查点缺失/损坏、身份不可用、容量不足落 `blocked`（原因码 + 责任部门 + `recovery_blocked` 事件） | todo/06「接口契约」、NFR-009 |
| R5 | `StepGuard.run_step`：命中已完成步骤 → `step_skipped`（不调用 action）；未命中 → 执行成功即 `mark_step` + 立即写检查点 + `step_executed`/`step_confirmed`；失败不确认可重试；恢复后首个确认步骤收口时间线并算 RTO | M1 判据 ④、AC-08 任务级 |
| R6 | `RecoveryTimeline`：`timeline(task_id)` / `recovery_events(task_id)` / `episodes(task_id)`，输出中断-恢复 episode 全链路、检查点间隔、RTO 最差/中位 | NFR-001、NFR-009 |
| R7 | `task/` 最小扩展：`BLOCK_REASON_CODES` 增加恢复类原因码 + 部门映射、`created`/`pending_claim`/`paused → blocked` 恢复阻塞迁移边、`block(kernel_actor=True)` 内核阻塞 seam | Spec Technical Approach 4 |
| R8 | 测试 `tests/test_recovery_*.py`（检测 / 续跑 / 零重复 / kill 注入 10 次 / 阻塞原因码 / 时间线），演示 `scripts/recovery_demo.py`、`scripts/ci_check.sh` 第 8 步、`README.md`、`docs/issue-18/` | todo/06「输出」 |

### 2.2 不做（明确边界）

| 编号 | 排除项 | 承担任务 |
|---|---|---|
| X1 | 外部操作幂等对账（PR/评论重复创建对账，AC-08 外部操作级） | 任务 33（M7） |
| X2 | 沙箱损坏重建 | 任务 21（M5） |
| X3 | 多机 HA / 分布式锁 / 跨节点调度 | 单机 OPC 容量前提（nfr-baseline §1） |
| X4 | 改写 `identity` / `soul` / `task` 既有核心语义与既有迁移规则 | 仅做向后兼容的最小扩展/seam |
| X5 | 新增落库命名空间或改 `evilswe-state.json` schema | 复用 `work_records`（ADR-0004） |

## 3. 术语

| 术语 | 本任务口径 |
|---|---|
| 中断（interruption） | 一次「任务在 `running` 期间其执行进程/实例不再存活」的事实，带稳定原因码 |
| 中断原因码 | `process_killed`（监督者观察到进程被 kill）/ `instance_lost`（实例失联）/ `heartbeat_timeout`（心跳超过阈值）/ `unknown_interruption`（`running` 但无任何心跳证据） |
| 检测时间 | 内核扫描（或监督者上报）识别出中断的时间戳；可见延迟 = 检测时间 − 中断时间 |
| 中断时间 | 心跳超时取「最后心跳 + 心跳阈值」（阈值穿越点）、实例失联取最后心跳、进程被 kill 取最后心跳 |
| 恢复开始 | 内核为某 task 启动恢复编排（`recovery_started` 事件）的时间戳 |
| RTO | 恢复时间目标：中断时间 → 恢复后**首个有效步骤**确认时间的间隔（NFR-001 测量口径） |
| 恢复上下文 | 由最近检查点 + 身份 + SOUL 版本引用 + 任务快照 + 已完成步骤标记组装出的续跑输入 |
| 步骤守卫 | `run_step(task_id, step_id, action)`：已确认步骤直接跳过，未确认步骤执行并立即固化确认 |
| 已确认步骤 | 步骤执行成功且已完成标记 + 检查点固化的步骤；其 `step_executed`（succeeded）记录在同一 `step_id` 上恒为 1 条 |
| 恢复 episode | 一次中断 → 检测 → 恢复开始 → （恢复完成 \| 恢复阻塞）的完整链路，时间线按 episode 聚合 |

## 4. 功能需求

### 4.1 心跳与中断检测（R2/R3）

- FR-1.1 心跳：`record_heartbeat(task_id, instance_id, worker_id=None, at=None)` 写 `work_records` 记录 `kind=heartbeat`，`payload={task_id, instance_id, worker_id, heartbeat_at}`（`heartbeat_at` 为解析后的心跳时间戳，不再重复记录入参 `at`）；同一 `(task_id, instance_id, heartbeat_at)` 重复登记**幂等**（不新增记录）。
- FR-1.2 检测扫描：`scan(now=None)` 遍历 `running` 任务（任务表来源为任务注册表或持久化任务表），按以下优先级判定原因码并写 `interruption_detected` 事件：
  1. 无任何心跳记录 → `unknown_interruption`，中断时间 = 检测时间；
  2. 最新心跳所属实例已被 `mark_instance_lost` 标记 → `instance_lost`，中断时间 = 最新心跳时间；
  3. `now - 最新心跳时间 >= HEARTBEAT_TIMEOUT_SECONDS` → `heartbeat_timeout`，中断时间 = 最新心跳时间 + 心跳阈值；
  4. 其余 → 存活，不产生事件。
- FR-1.3 检测幂等：同一 `(task_id, instance_id, 中断时间)` 只产生 1 条 `interruption_detected`；重复扫描不膨胀事件集。无心跳任务（`heartbeat_at` 为空）没有新的中断证据，同一 `(原因码, 实例)` 重复扫描只保留 1 条事件，不新增 episode。
- FR-1.4 可见延迟：`interruption_detected` 事件写入知识不晚于中断时间 + `DETECTION_SCAN_INTERVAL_SECONDS`（≤30 s，NFR-009），启动时立即扫描一次。
- FR-1.5 监督者上报：`report_interruption(task_id, reason_code=process_killed, ...)` 供内核在观察到执行进程被 kill（含 `kill -9`）时直接落事件，中断时间取最后心跳时间（无心跳时取上报时间）。

### 4.2 恢复编排与同 ID 续跑（R4）

- FR-2.1 `recover(task_id)` 先写 `recovery_started` 事件（含中断原因码、中断/检测时间、恢复前状态、恢复开始时间；检查点 ID 与已完成步骤在随后重建的恢复上下文 / `recovery_completed` 事件中体现），再从最近检查点重建上下文。
- FR-2.2 检查点缺失或损坏（校验和/结构/半写）：**不覆盖任务库**，任务落 `blocked`（原因码 `checkpoint_unavailable`，责任部门 operations）+ `recovery_blocked` 事件；不丢任务。
- FR-2.3 身份不可用（`assignee` 缺失、身份不存在、身份状态不可认领）：落 `blocked`（原因码 `identity_unavailable`，责任部门 hr）+ `recovery_blocked` 事件。
- FR-2.4 调度容量不足（平台 ≤32 对象 / 项目 ≤8 运行）：落 `blocked`（原因码 `resource_exhausted`，责任部门 operations）+ `recovery_blocked` 事件；释放容量后可再次 `recover` 续跑。
- FR-2.5 恢复上下文至少包含：`task_id`、`checkpoint_id`（含 `seq`/`at`/`interval_seconds`）、`interruption`（原因码/中断时间/检测时间）、`identity`（`worker_id`/部门/角色/级别）、`soul_reference`（`{ref, version}`）、`task`（检查点任务快照：状态/进度/产物引用）、`completed_steps`。
- FR-2.6 同 ID 续跑：沿用原 `task_id`，经 `TaskRegistry` 既有 `publish`/`claim`/`pause`/`resume` 与调度容量账本重新入队——`running` → `pause` + `resume`；`paused`/`blocked` → `resume`；`pending_claim` → `claim`；`created` → `publish` + `claim`。续跑**不生成新任务**；续跑成功后为新的执行实例写一条 `heartbeat`（新 `instance_id`，`heartbeat_at` = 恢复时间），作为后续中断检测基线——若该实例此后无新心跳，下个心跳窗口仍会被检测为新的中断并产生第 2 个 episode。
- FR-2.7 终态（`completed`/`failed`）任务不进入恢复：返回 `status=not_recovered`、`reason=terminal_state`，不写任何恢复事件（重复调用无新增事件）。

### 4.3 步骤幂等守卫（R5）

- FR-3.1 `run_step(task_id, step_id, action)`：
  1. 若 `step_id` 已在已完成步骤集合（内存标记 ∪ 最近检查点标记）→ 写 `step_skipped`（`payload.covered_by=checkpoint_id`），**不调用 action**，`duplicate` 计数不增加；
  2. 否则执行 `action()`：成功 → `mark_step` + **立即**写检查点（不受检查点间隔节流）→ 写 `step_executed(status=succeeded)` + `step_confirmed`（含 `checkpoint_id`）→ 返回 `executed=True, confirmed=True`；
  3. `action()` 抛异常 → 写 `step_executed(status=failed, error=...)`、**不确认**（不 mark、不写检查点）、向上抛出，可重试。
- FR-3.2 检查点不可用（损坏）时步骤守卫拒绝执行（抛 `RecoveryError`，原因码稳定），不烧掉一次性副作用。
- FR-3.3 恢复后首个确认步骤：若存在未收口 episode（`recovery_started` 后无 `recovery_completed`），在 `step_confirmed` 之后写 `recovery_completed`，`payload.rto_seconds = 首个确认步骤时间 − 中断时间`，并记录 `first_step_at` / `interrupted_at` / `detected_at` / `recovery_started_at`。
- FR-3.4 `duplicate_executions(task_id)` 统计 `step_executed(status=succeeded)` 中同一 `step_id` 的重复条数（目标 0）。

### 4.4 时间线与留证（R6）

- FR-4.1 `recovery_events(task_id)`：返回该任务的恢复类事件（`interruption_detected` / `recovery_started` / `recovery_blocked` / `recovery_completed` / `recovery_skipped` / `step_*` / `heartbeat`），按时间排序。
- FR-4.2 `episodes(task_id)`：按时间线把事件聚合成 episode，字段含 `interruption_reason_code` / `interrupted_at` / `detected_at` / `detection_delay_seconds` / `recovery_started_at` / `first_step_at` / `rto_seconds` / `recovery_status`（`detected` / `recovering` / `recovered` / `blocked` / `superseded`）/ `blocked`（原因码 + 责任部门）；旧 episode 尚未收口即被新一次中断覆盖时置 `superseded`，不永久停留 `recovering`。
- FR-4.3 `timeline(task_id)`：在 episode 之外给出 `checkpoint_timestamps` 序列与 `checkpoint_intervals`（逐段间隔，均 ≤60 s）、`max_checkpoint_gap`、`worst_rto` / `median_rto`、`duplicate_step_executions`，供 NFR-001 / NFR-009 / AC-08 查询与演示脚本输出。
- FR-4.4 检查点不可读（损坏）时时间线不抛异常，返回 `checkpoint_error` 字段（留证优先）。

## 5. 边界与错误路径

| 场景 | 期望行为 |
|---|---|
| 无检查点（冷启动） | 任务落 `blocked`（`checkpoint_unavailable`/operations）+ `recovery_blocked`；任务库不被覆盖 |
| 检查点损坏 / 半写（校验和不符） | 同上，且 `recovery_blocked.payload.detail` 指明原因（`checkpoint_corrupt`） |
| 恢复中身份不可用 | 落 `blocked`（`identity_unavailable`/hr）+ `recovery_blocked` |
| 调度容量不足 | 落 `blocked`（`resource_exhausted`/operations）+ `recovery_blocked`；容量释放后可重复 `recover` |
| action 失败后重试 | 不确认、不写检查点；重试成功后正常确认，`duplicate_executions == 0` |
| 终态任务被再次恢复 | `status=not_recovered`、`reason=terminal_state`、无新增恢复事件 |
| 重复扫描 / 重复心跳登记 | 事件与心跳记录不膨胀（幂等） |
| 恢复后再次中断（第二次 episode） | 恢复成功即为新执行实例写心跳；该实例无新心跳超时后再次产生 `interruption_detected`，时间线出现第 2 个 episode（被覆盖的未收口旧 episode 置 `superseded`），已收口 episode 各自独立计算 RTO |

## 6. 验收标准映射

| 验收项 | 映射 |
|---|---|
| 全量既有测试通过 | `python3 -m unittest discover -s tests -p "test_*.py"`（Ran N>0 且结尾 OK） |
| 新增恢复测试通过 | `python3 -m unittest discover -s tests -p "test_recovery_*.py" -v` |
| `kill -9` 注入 10 次全部恢复 | `tests/test_recovery_kill.py`：10/10 恢复，最差/中位 RTO ≤300 s，检查点间隔 ≤60 s，重复计数 0 |
| AC-08 任务级留证 | `python3 scripts/recovery_demo.py` 退出码 0（kill 注入时间线 + 恢复后状态查询 + 去重比对） |
| 边界与错误路径 | §5 全部用例（检测/恢复/步骤三个测试文件覆盖） |
| 文档门禁 | `python3 scripts/check_docs.py` 退出码 0 |
| CI 全量门禁 | `sh scripts/ci_check.sh`（新增第 8 步恢复演示） |

## 7. 文档与门禁

- 方案见 [plan.md](./plan.md)，任务拆解见 [task.md](./task.md)。
- README 增加「任务级中断恢复（K-007）」实现状态行、`scripts/recovery_demo.py` 命令与 `docs/issue-18/` 索引；CI 增加第 8 步。
- NFR 数值一律引用 [nfr-baseline.md](../nfr-baseline.md)，不在实现代码以外复制数值口径。