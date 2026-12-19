# Issue #18 方案设计：任务级中断恢复（K-007）

| 属性 | 内容 |
|---|---|
| Issue | #18 · 完成任务 `todo/06-task6-interruption-recovery.md` |
| 上游 | [spec.md](./spec.md) |
| 依赖构件 | [issue-12](../issue-12/plan.md)（任务状态机/调度）、[issue-16](../issue-16/plan.md)（持久化/检查点/恢复 API） |
| 版本 | v1.0（2026-12-19） |

## 1. 构件定位与依赖方向

```
              +-------------------+        +----------------------+
   Kernel --> | recovery/service  | -----> | persistence (issue-16)|
              |  detector         |        |  recover / mark_step  |
              |  manager          |        |  write_checkpoint     |
              |  steps            |        |  work_records.record  |
              |  timeline         | -----> | task (issue-12)       |
              +-------------------+        |  pause/resume/claim   |
                        |                  |  block (kernel seam)  |
                        +----------------> | identity / soul       |
                                           |  get / get_soul_ref   |
                                           +----------------------+
```

- `recovery` 单向依赖 `persistence` / `task` / `identity`；被依赖方**不反向 import** `recovery`（`task` 只新增向后兼容的原因码、迁移边与阻塞 seam）。
- 恢复语义归属微核（ADR-0001）：恢复编排由内核调用 `RecoveryManager`，Worker 侧只提供心跳与步骤执行入口。
- 不新增落库命名空间：心跳与恢复事件全部写 `work_records`（`kind` 区分），检查点与已完成步骤沿用 `checkpoints`（ADR-0004 / 任务 05 schema 不变）。

## 2. 目录结构

```
src/evilswe/recovery/
├── __init__.py      # 门面导出（常量、事件 kind、Detector/Manager/Steps/Timeline）
├── constants.py     # 中断原因码 / 恢复事件 kind / 心跳与检测间隔 / RTO 预算
├── errors.py        # RecoveryError + 稳定原因码
├── detector.py      # InterruptionDetector：心跳登记、实例失联、扫描、监督者上报
├── manager.py       # RecoveryManager：恢复编排、上下文重建、同 ID 续跑、阻塞落态
├── steps.py         # StepGuard：run_step 幂等守卫、去重统计
└── timeline.py      # RecoveryTimeline：事件查询、episode 聚合、检查点序列与 RTO 统计
```

## 3. 事件与心跳 schema（复用 `work_records`）

| kind | payload | 说明 |
|---|---|---|
| `heartbeat` | `{task_id, instance_id, worker_id, heartbeat_at}` | 一次存活心跳；`(task_id, instance_id, heartbeat_at)` 幂等；恢复成功也为新执行实例写一条作为后续检测基线 |
| `interruption_detected` | `{task_id, reason_code, instance_id, worker_id, interrupted_at, detected_at, heartbeat_at, status_before}` | 中断标记；`(task_id, instance_id, interrupted_at)` 幂等 |
| `recovery_started` | `{task_id, interrupted_at, reason_code, detected_at, previous_status, started_at}` | 恢复编排开始 |
| `recovery_blocked` | `{task_id, reason_code, responsible_department, detail, blocked_at, transition_error?}` | 恢复被阻塞（NFR-009 必带原因码 + 部门；`transition_error` 仅在落 blocked 迁移失败时出现） |
| `recovery_completed` | `{task_id, interrupted_at, detected_at, recovery_started_at, first_step_at, rto_seconds, checkpoint_id}` | 首个确认步骤收口 episode |
| `recovery_skipped` | `{task_id, reason}` | 终态任务不重复恢复（不落事件时也返回同状态，见 §4.7） |
| `step_executed` | `{step_id, status: succeeded\|failed, at, error?, checkpoint_id?}` | 步骤执行日志（去重比对输入） |
| `step_skipped` | `{step_id, covered_by, at}` | 已确认步骤跳过（action 未被调用） |
| `step_confirmed` | `{step_id, checkpoint_id, at}` | 步骤标记 + 检查点固化完成 |

- 时间字段同时保留 ISO `at`（`work_records` 既有口径）与数值 `*_at`（RTO 计算口径，单位秒）。
- 数值 `now` 由注入的 `now_fn` 提供（默认 `time.time`），测试/演示可注入模拟时钟；检测与 RTO 全链路用同一时钟源，避免口径漂移。

## 4. 关键流程

### 4.1 心跳与检测扫描

1. Worker 每步执行前调 `record_heartbeat(task_id, instance_id)`。
2. 内核启动即 `scan()` 一次，之后周期 `scan()`（周期 = `DETECTION_SCAN_INTERVAL_SECONDS` ≤30 s，NFR-009）。
3. 判定优先级：无心跳 → `unknown_interruption`；实例失联 → `instance_lost`；`now - 最后心跳 >= HEARTBEAT_TIMEOUT_SECONDS` → `heartbeat_timeout`；否则存活。
4. 中断时间口径：超时取「最后心跳 + 阈值」（阈值穿越点），失联/proc kill 取最后心跳——保证 `检测时间 − 中断时间 ≤ 扫描周期`（可见延迟 ≤30 s）。
5. 监督者路径：内核观察到执行进程被 `kill -9`（如 `subprocess.returncode == -9`）时调 `report_interruption(reason_code=process_killed)`。
6. 无心跳幂等：`heartbeat_at` 为空时中断时间取检测时间（每次扫描不同），检测按 `(原因码, 实例)` 幂等——同一无心跳中断只写 1 条事件、聚合成 1 个 episode。

### 4.2 恢复编排

```
recover(task_id)
  ├─ 任务终态? → status=not_recovered, reason=terminal_state（不写事件）
  ├─ 无中断事件? → report_interruption(unknown_interruption) 补齐留证
  ├─ 写 recovery_started
  ├─ checkpoint = persistence.recover(task_id)
  │    ├─ None → block(checkpoint_unavailable, operations) + recovery_blocked
  │    └─ PersistenceError(checkpoint_corrupt) → 同上（不覆盖任务库，detail=checkpoint_corrupt）
  ├─ identity = identity_registry.get(assignee) / get_soul_reference(assignee)
  │    └─ 缺失/不可认领 → block(identity_unavailable, hr) + recovery_blocked
  ├─ 组装 context（checkpoint/identity/soul/task/completed_steps/interruption）
  └─ 同 ID 重新入队：running→pause+resume；paused/blocked→resume；pending_claim→claim；created→publish+claim
       ├─ 成功 → 为新执行实例写 heartbeat（新 instance_id，heartbeat_at=恢复时间），作为后续中断检测基线
       └─ TaskError(project/platform capacity) → block(resource_exhausted, operations) + recovery_blocked
```

- `persistence.recover()` 在校验和验证通过后才把快照写回任务库，因此**损坏检查点不会覆盖任务库**（FR-2.2）。
- 恢复成功后状态为 `recovering`（episode 未收口）；首个确认步骤写 `recovery_completed` 收口并算 RTO。
- 同一 task 在一次中断后重复 `recover`：已有 `recovery_started` 未收口时复用该 episode（不重复写 `recovery_started`），幂等。

### 4.3 同 ID 续跑的状态路径

| 检查点/任务现状 | 入队动作 | 依据 |
|---|---|---|
| `running`（进程已死但任务表仍 running） | `pause`（running→paused，释放运行槽）→ `resume`（paused→running，重新占槽） | 任务 03 既有迁移 |
| `paused` | `resume` | 既有迁移 |
| `blocked` | `resume` | 既有迁移 |
| `pending_claim` | `claim(assignee)` | 既有 API |
| `created` | `publish` → `claim(assignee)` | 既有 API |

所有路径均沿用原 `task_id`，不创建新任务（todo/06「接口契约」）。

### 4.4 步骤守卫

```
run_step(task_id, step_id, action)
  ├─ completed = 内存标记 ∪ 最近检查点标记（校验和验证）
  ├─ step_id ∈ completed → 写 step_skipped(covered_by=checkpoint_id)，不调用 action
  └─ 否则 action()
       ├─ 异常 → 写 step_executed(failed)，不 mark、不写检查点，抛出（可重试）
       └─ 成功 → mark_step → write_checkpoint(now)（立即固化，不受间隔节流）
                → 写 step_executed(succeeded) + step_confirmed
                → 若 episode 未收口：写 recovery_completed(rto_seconds = now − 中断时间)
```

- 「步骤成功即固化标记 + 检查点」是 `kill -9` 零重复的关键：若只在周期检查点落标记，进程在窗口期被 kill 会重放已成功步骤（Spec 风险表 High 项）。
- 检查点损坏时守卫抛 `RecoveryError(REASON_CHECKPOINT_CORRUPT)`（不可用场景为 `REASON_CHECKPOINT_UNAVAILABLE`，两者对应 `recovery_checkpoint_corrupt` / `recovery_checkpoint_unavailable`），不执行一次性副作用。

### 4.5 时间线与留证

`RecoveryTimeline` 只读 `work_records` + `checkpoints`：

- `episodes(task_id)`：按时间序把 `interruption_detected` / `recovery_started` / `recovery_blocked` / `recovery_completed` 归并成 episode，输出中断原因码、各阶段时间戳、检测延迟、RTO、恢复状态、阻塞元数据；新中断到来时把尚未收口的旧 episode 置 `superseded`，不永久停留 `recovering`。
- `timeline(task_id)`：episode 列表 + `checkpoint_timestamps` / `checkpoint_intervals` / `max_checkpoint_gap` + `worst_rto` / `median_rto`（跨 episode 聚合）+ `duplicate_step_executions`。
- 检查点读失败（损坏）不阻塞留证：返回 `checkpoint_error`。

### 4.6 任务模块最小扩展（向旧兼容）

| 文件 | 改动 | 兼容性 |
|---|---|---|
| `task/constants.py` | 新增 `BLOCK_REASON_INTERRUPTION_RECOVERY="interruption_recovery"`、`BLOCK_REASON_CHECKPOINT_UNAVAILABLE="checkpoint_unavailable"`，加入 `BLOCK_REASON_CODES` 与 `REASON_DEPARTMENTS`（均 operations） | 闭集**只增**，既有原因码与映射不变；`set(REASON_DEPARTMENTS) == set(BLOCK_REASON_CODES)` 断言仍成立 |
| `task/lifecycle.py` | 迁移表新增 `(paused, blocked)`、`(created, blocked)`、`(pending_claim, blocked)`（均 `GUARD_BLOCKED_METADATA`） | 只增边；`(paused, completed)` / `(created, running)` 等既有非法边不变 |
| `task/registry.py` | `block(..., kernel_actor=False)`：True 时直接走 `_report_blocked(task, None, ...)`，不要求 assignee 身份活跃 | 默认行为不变；恢复期身份不可用时仍能落 blocked |
| `task/__init__.py` | 导出新常量 | 只增 |

### 4.7 终态不重复恢复

`recover()` 对 `completed` / `failed` 任务直接返回 `{status: not_recovered, reason: terminal_state}`，**不写事件**（也避免事件日志因重复调用膨胀）。测试断言两次调用后恢复事件集不变。

## 5. 测试策略（seam）

| 切片 | seam | 测试文件 | 断言要点 |
|---|---|---|---|
| 检测 | `InterruptionDetector` 公开方法 | `tests/test_recovery_detection.py` | 四种原因码；心跳/事件幂等；可见延迟 ≤30 s；实例失联优先于超时 |
| 恢复编排 | `RecoveryManager.recover` / `recover_interrupted` | `tests/test_recovery_manager.py` | 上下文 6 要素；同 `task_id` 重入队；无检查点/损坏/身份不可用/容量不足 blocked + 原因码 + 部门；终态不恢复 |
| 步骤守卫与时间线 | `StepGuard.run_step` / `RecoveryTimeline.timeline` | `tests/test_recovery_steps.py` | 已确认步骤跳过且 action 未调用；失败可重试；成功后立即检查点；`duplicate_executions == 0`；RTO 与检查点间隔 |
| kill 注入 | 子进程 `SIGKILL` + `RecoveryManager` | `tests/test_recovery_kill.py` | 10/10 恢复；最差/中位 RTO ≤300 s；检查点间隔 ≤60 s；重复计数 0；事件与时间线可查询 |

测试只在公开 seam 上断言（不触碰私有字段），与既有 `tests/` 口径一致；`tests/support.py` 增加恢复场景装配 helper（身份 + SOUL + 持久化 + 任务注册表 + 恢复服务）。

## 6. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| 步骤确认与检查点写入之间的窗口 | High | 成功即 `mark_step` + 立即写检查点，再对外确认；事件 `step_confirmed` 记录 `checkpoint_id` 可证 |
| 检查点损坏后误把空状态当续跑输入 | High | `recover()` 抛 `checkpoint_corrupt` → 拒绝覆盖任务库 → blocked + 原因码；守卫拒绝执行 |
| 恢复期核心构件异常被静默吞掉 | Med | 全部不可恢复路径落 `blocked`（原因码 + 部门）+ `recovery_blocked` 事件，任务不丢 |
| `task` 扩展破坏既有测试 | Med | 只增原因码/迁移边/默认关闭的 seam；全量既有测试必跑 |
| kill 注入 10 次耗时/不稳定 | Med | 子进程轻量（标准库 + 小步动作）、单次独立临时目录、`timeout` 保护、统计最差/中位 |
| 模拟时钟与真实时钟口径混用 | Med | 全链路注入同一 `now_fn`；kill 用例用真实 `time.time()` + 显式 `now=` 偏移写检查点 |

## 7. 演示与门禁

- `scripts/recovery_demo.py`：装配 → 子进程 `SIGKILL` 注入 → 监督者上报 → `recover` 同 ID 续跑 → 已确认步骤跳过（action 调用计数对比）→ 时间线/RTO/检查点间隔输出 → 事件查询；退出码 0 = 全部断言通过。
- `scripts/ci_check.sh` 增加第 8 步（步骤数由七步改八步），失败即 `CI 结果：FAIL`。
- `README.md`：实现状态行、命令、目录树、文档索引、变更记录；`docs/issue-18/` 三件套随实现落盘。