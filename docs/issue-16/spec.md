# Issue #16 需求文档：持久化与检查点（K-006）

| 属性 | 内容 |
|---|---|
| Issue | #16 · 完成任务 `todo/05-task5-persistence-checkpoint.md` |
| 里程碑 | M1 · 出口判据 ②（任务状态与产物落库、重启后可恢复的落库部分） |
| 需求来源 | [SRS v1.0 §12](../srs-v1.0.md)（K-006 持久化「保存任务状态、产物和工作记录」）、[milestones.md](../milestones.md) §2 M1 出口判据 ② |
| 非功能依据 | [nfr-baseline.md](../nfr-baseline.md) NFR-001（检查点间隔 ≤60 s、RPO ≤60 s）、NFR-006（产物绑定 git sha + 文档版本、未绑定产物 0）、NFR-002（落库记录可追溯）、§5（已持久化产物丢失率 0） |
| 架构依据 | [ADR-0004](../adr/ADR-0004-memory-layering.md)（单库多命名空间、状态与版本字段、ACL/隔离纪律）、[ADR-0001](../adr/ADR-0001-microkernel-boundary.md)（持久化层为微核内聚能力） |
| 上游任务文档 | [todo/05-task5-persistence-checkpoint.md](../../todo/05-task5-persistence-checkpoint.md) |
| 版本 | v1.0（2026-12-19） |

## 1. 目标

在微核内核侧实现持久化与检查点构件（K-006）：

1. **统一落库**：任务状态、产物引用、工作记录经统一写入 API 落盘，按 ADR-0004「单库多命名空间」组织，写路径采用临时文件 + `fsync` + `os.replace` 原子替换（杜绝半写）。
2. **检查点机制**：按 NFR-001 固定间隔（默认且上限 ≤60 s，可配置更小值）为运行中任务写检查点，检查点包含任务状态快照与已完成步骤标记。
3. **恢复加载**：进程启动时读取最近检查点，重建任务状态到最近检查点并返回已完成步骤标记；无检查点冷启动返回空结果。
4. **产物绑定**：产物记录强制携带 `git_sha` + `doc_version`（NFR-006）；未绑定产物在任务完成态门禁被阻断，游离产物计数 0、已持久化产物丢失率 0。

完成判据 = 任务状态与产物可查询完整 + kill 后重启恢复到最近检查点且步骤标记完整 + 检查点间隔满足 NFR-001 + 产物绑定完整且游离计数 0 + 已持久化产物丢失率 0。

## 2. 范围

### 2.1 做

| 编号 | 工作项 | 出处 |
|---|---|---|
| R1 | `src/evilswe/persistence/` 分层：constants / errors / store / model / artifacts / work_records / checkpoint / manager / `__init__` | Spec §Affected Modules |
| R2 | 单库多命名空间落盘 schema：`tasks` / `artifacts` / `work_records` / `checkpoints`；写入 API 原子写 + 失败回退 | ADR-0004、Spec Technical Approach |
| R3 | `PersistentTaskStore`：与 `InMemoryTaskStore` 同形（exists/save/load/list_task_ids/export），替换任务状态机 store seam | todo/05「接口契约」 |
| R4 | 任务状态机接入：持久化事件钩子（状态迁移工作记录 + 按间隔检查点）+ 完成态产物绑定门禁 | Spec Technical Approach |
| R5 | `CheckpointManager`：`mark_step` / `write_checkpoint` / `maybe_checkpoint` / `load_latest` / `recover`；默认间隔满足 NFR-001，校验和完整性，损坏/半写拒绝加载 | NFR-001、todo/05「工作范围」2/3 |
| R6 | `ArtifactCatalog`：产物记录 `git_sha` + `doc_version` 绑定，`scan()` 输出游离产物计数 0；重启后产物零丢失校验 | NFR-006、nfr-baseline §5 |
| R7 | 测试 `tests/test_persistence_*.py`、演示 `scripts/persistence_demo.py`、`scripts/ci_check.sh` 第 7 步、`README.md`、`docs/issue-16/` | todo/05「输出」 |

### 2.2 不做（明确边界）

| 编号 | 排除项 | 承担任务 |
|---|---|---|
| X1 | 中断续跑调度衔接（恢复后自动续跑、重复外部操作对账） | 任务 06 / 任务 33 |
| X2 | 五层记忆分层存储与统一召回 | 任务 09（M2） |
| X3 | 外部模型/外部服务存储引擎与 HA 集群 | ADR-0004 单机容量前提 |
| X4 | 改写既有 identity/soul/task 语义与既有测试断言 | 仅以可选钩子/门禁接入 task |

## 3. 术语

| 术语 | 本任务口径 |
|---|---|
| 持久化库（persistence store） | 根目录下单文件 JSON 库 `evilswe-state.json`，顶层含 `schema_version` 与 `namespaces` |
| 命名空间（namespace） | `tasks` / `artifacts` / `work_records` / `checkpoints`，按 ID 键存放记录（ADR-0004 单库多命名空间） |
| 检查点（checkpoint） | 任务状态快照 + 已完成步骤标记 + 产物引用 + 序号/时间戳/校验和，保存在 `checkpoints` 命名空间 |
| 已完成步骤标记 | 步骤 ID 字符串集合；检查点写入时固化，恢复时完整返回 |
| 产物绑定 | `git_sha`（40 位十六进制）与 `doc_version`（非空字符串）同时具备（NFR-006） |
| 游离产物 | 任一绑定字段缺失或非法的产物记录；扫描计数必须为 0 |
| 丢失率 | 重启后缺失的已持久化产物数 / 重启前已持久化产物数；目标 0 |

## 4. 功能需求

### 4.1 统一落盘与原子写（R1/R2/R3）

- FR-1.1 库文件不存在时视为空库（`schema_version=1`、四个命名空间为空）；冷启动可读。
- FR-1.2 写入路径：同目录临时文件写入 → `flush` + `fsync` → `os.replace` 原子替换；失败（含序列化失败）抛 `PersistenceError(reason=persistence_store_error)` 且不改变旧库、不遗留 `.tmp` 文件。
- FR-1.3 库文件截断/非法 JSON/结构非法时读取抛 `persistence_store_error`（检查点加载路径归并为 `checkpoint_corrupt`）。
- FR-1.4 `PersistentTaskStore` 与 `InMemoryTaskStore` 同形，非法 task_id/载荷使用 `task.errors` 既有稳定原因码；任务状态变更即落盘。
- FR-1.5 工作记录保存状态迁移等事件：`{record_id, task_id, kind, at, payload}`，支持按 task 查询。

### 4.2 检查点（R5）

- FR-2.1 检查点间隔 `interval_seconds` 默认 60（NFR-001 上限），可配置为 `0 < value <= 60`；越界抛 `invalid_checkpoint_interval`。
- FR-2.2 `mark_step(task_id, step_id)` 记录已完成步骤；`write_checkpoint(task)` 将当前任务快照、排序后的步骤标记、产物引用、序号、时间戳、校验和写入 `checkpoints` 命名空间。
- FR-2.3 `maybe_checkpoint(task, now=None)` 无历史检查点或距最近检查点时间差 ≥ 间隔时写入，否则不写并返回 `None`。
- FR-2.4 `load_latest(task_id=None)` 返回序号最大的检查点；无检查点返回 `None`（冷启动）；结构非法、字段缺失或校验和不匹配抛 `checkpoint_corrupt`。
- FR-2.5 `recover(task_id=None)` 加载最近检查点并将任务快照写回 `tasks` 命名空间（重建到最近检查点），返回含 `task` 与 `completed_steps` 的恢复结果；无检查点返回 `None`；损坏检查点拒绝加载且不覆盖任务库。

### 4.3 产物绑定与完成态门禁（R4/R6）

- FR-3.1 `record_artifact(task_id, name, kind, git_sha, doc_version, path=None)` 强制校验绑定字段；缺失/非法抛 `artifact_unbound`，不写库。
- FR-3.2 `scan()` 输出 `{total, bound, orphan_count, orphan_ids}`；游离产物计数必须为 0。
- FR-3.3 完成态门禁（`TaskRegistry.complete`）：完成前对既有 + 本次新增 `artifact_refs` 逐条校验绑定字段；存在未绑定项抛 `artifact_unbound` 且任务状态/历史不迁移。
- FR-3.4 事件钩子：任务状态迁移在落盘后触发钩子；持久化管理器记录工作记录、标记迁移步骤并按间隔写检查点。

## 5. 边界与错误路径

- 无检查点冷启动：`load_latest()`/`recover()` 返回 `None`，任务库保持为空/既有状态。
- 损坏/半写检查点：截断库文件或破坏检查点校验和/字段 → `load_latest`/`recover` 抛 `checkpoint_corrupt`，不覆盖任务库。
- 原子写失败回退：注入 `os.replace` 失败 → 旧库完整可读、无临时文件残留。
- 未绑定产物：`record_artifact` 拒绝；`complete()` 门禁拒绝且任务仍为 `running`。

## 6. 验收标准映射

| AC | 用例 |
|---|---|
| 任务状态与产物落库查询完整 | `tests/test_persistence_store.py`：写入任务/产物/工作记录后新实例读回完整 |
| kill 后重启恢复至最近检查点且步骤标记完整 | `tests/test_persistence_recovery.py`：子进程写入后 `SIGKILL`，新实例 recover 读回最近检查点与步骤；已持久化产物丢失率 0 |
| 检查点间隔满足 NFR-001 | `tests/test_persistence_recovery.py`：模拟时钟时间戳序列间隔 ≤60 s，默认/越界配置校验 |
| 产物含 git sha/文档版本且游离产物 0 | `tests/test_persistence_store.py`：绑定字段校验、scan 计数 0、未绑定拒绝 |
| 已持久化产物丢失率 0 | `tests/test_persistence_recovery.py`：重启前后产物 ID 集合比对 |
| 错误路径 | 云启动/损坏检查点/原子写失败回退各有用例 |

## 7. 文档与门禁

- 提交前 `python3 scripts/check_docs.py` 退出码 0。
- 全量单测 `python3 -m unittest discover -s tests -p "test_*.py"` 通过且 `Ran N tests`。
- `sh scripts/ci_check.sh` 全量通过（新增持久化演示为第 7 步）。