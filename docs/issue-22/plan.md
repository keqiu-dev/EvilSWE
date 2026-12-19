# Issue #22 技术方案：黑板协作与群聊呈现（ADR-0005 方案 A）

| 属性 | 内容 |
|---|---|
| Issue | #22 |
| 上游 | [spec.md](./spec.md)、[todo/08-task8-blackboard-collaboration.md](../../todo/08-task8-blackboard-collaboration.md) |
| 版本 | v1.0（2026-12-19） |

## 1. 总体设计

黑板按 ADR-0005 §9 的方案 A 实现：**追加式事件日志是唯一事实来源，一切视图由日志重放得到**。

```
 组织配置(任务07 API)            任务表(任务03 API)
        │ sync_members()                │ event_hook(组合)
        ▼                               ▼
 ┌──────────────────────────────────────────────┐
 │ BlackboardManager                            │
 │  publish(kind, actor, payload, refs)         │
 │      │ ① 校验（catalog + model）             │
 │      │ ② 授权（空间成员）                    │
 │      │ ③ 追加日志（flock + seq）             │
 │      │ ④ 分发给订阅者（异常隔离）            │
 │      └ ⑤ 触发 DecisionSyncHook（decision）   │
 └──────────────────────────────────────────────┘
        │                         ▲
        ▼                         │ chat_view / board_view / task_view
   spaces/<space_id>.jsonl   ─────┘（投影重放 + 呈现延迟统计）
   spaces/<space_id>.json    （空间元数据，原子写）
```

不分层引入外部依赖，全部使用 Python 标准库，与既有构件同一实现基线（单机 OPC 前提）。

## 2. 模块职责

| 模块 | 职责 |
|---|---|
| `blackboard/constants.py` | 十类消息、空间类型、字段名、原因码、默认配置路径、ID 形态 |
| `blackboard/errors.py` | `BlackboardError` + 稳定原因码（与现有构件同口径） |
| `blackboard/catalog.py` | 加载并校验 `config/blackboard-model.json`（消息类型声明、必需字段、性能目标） |
| `blackboard/model.py` | 消息信封与空间记录的结构化校验、`seq`/`message_id` 规范化 |
| `blackboard/store.py` | 空间元数据原子写（tmp+fsync+`os.replace`）+ 消息 JSONL 追加（flock 内取末 seq） |
| `blackboard/projection.py` | 日志重放 → `chat_view`/`board_view`/`task_view`；呈现延迟样本与 P95 统计 |
| `blackboard/manager.py` | 空间建立/成员同步/发布/订阅/投影/决策记录/用户消息的唯一门面 |
| `blackboard/integration.py` | 组织配置→空间同步；任务表双向同步（`event_hook` 组合 + 去重）；`DecisionSyncHook` 注册与隔离调用 |

## 3. 数据结构

### 3.1 空间元数据（`spaces/<space_id>.json`，原子写）

| 字段 | 说明 |
|---|---|
| `space_id` | `space_<org_id>` 或 `space_negotiation_<slug>`（匹配 `space_[a-z0-9_-]+`） |
| `space_kind` | `department` / `group` / `cross_department` |
| `source_object_id` | 对应组织记录 ID（协商空间为 `null`） |
| `name` | 可读名称 |
| `members` | 授权发布/订阅的 Worker 身份 ID 清单（含负责人） |
| `decision_authority` | 决策权限清单（自组织记录复制） |
| `departments` | 跨部门协商空间的协作部门 ID 清单（其他空间为空列表） |
| `status` | `active` / `archived` |
| `version` | 空间元数据版本（每次成员/状态变更 +1） |
| `created_at` / `updated_at` | UTC ISO-8601 |

### 3.2 消息信封（`spaces/<space_id>.jsonl` 一行一条，只追加）

| 字段 | 说明 |
|---|---|
| `message_id` | `msg_<32 hex>`，发布时生成，去重键 |
| `space_id` / `seq` | 空间与空间内单调序号（1 起） |
| `kind` | 十类之一 |
| `actor` | Worker ID 或 `user:<name>`（用户参与） |
| `at` | UTC ISO-8601 时间戳（发布时刻） |
| `payload` | 类型专属正文（目录声明的必需字段在此校验） |
| `refs` | 交叉引用：`task_id`/`worker_id`/`doc_version`/`git_sha`/`related_space_id` 等 |

### 3.3 十类消息的必需载荷

| kind | 必需载荷 | 用途 |
|---|---|---|
| `task_published` | `task_id`、`title` | 任务发布广播（任务事件同步、回写任务表） |
| `task_claimed` | `task_id`、`worker_id` | 认领广播（回写任务表） |
| `progress_report` | `task_id`、`progress` | 进度汇报 |
| `discussion` | `topic`、`body` | 讨论（用户与 Worker 共用） |
| `knowledge_share` | `title`、`body` | 知识共享 |
| `result_publication` | `task_id`、`artifact_refs` | 结果发布 |
| `invitation_coordination` | `target_department`、`purpose` | 跨部门邀请协调 |
| `review_feedback` | `task_id`、`verdict` | 评审反馈 |
| `decision_record` | `decision`、`doc_version`、`git_sha` | 正式决策（NFR-006） |
| `user_participation` | `user`、`role`、`body` | 用户讨论/决策请求（NFR-009：决策请求另需三要素） |

## 4. 关键流程

### 4.1 发布（写入路径）

1. 校验 `kind` 在目录声明内、载荷必需字段齐备（缺一即 `invalid_payload`）；
2. 校验 `actor` 在空间 `members` 内，否则 `not_authorized`（用户参与者需把 `user:<name>` 加入空间 `members`，由 `manager.add_user_discussion` / `manager.request_user_decision` 以 `user:<name>` 署名发布；`actor="blackboard"` 字符串本身不具备任何鉴权豁免）；
3. 取空间日志末尾 `seq`（只在文件尾部读最后一行，不做全量重放）→ `seq+1`，在独占锁内写入单行 JSON 并 `flush`；
4. 同步分发给订阅者，单个订阅者异常记入 `dispatch_errors` 不阻断；
5. `decision_record` 落盘后依次调用 `DecisionSyncHook`，异常记入 `decision_hook_errors`（与订阅者 `dispatch_errors` / `event_hook_errors` 同口径）。
6. 内部桥接（任务/组织同步）不能通过 `publish(actor="blackboard")` 伪造身份，必须走 `manager.publish_internal(capability, ...)` 并携带管理器签发的对象凭证 `_system_capability`（按对象身份校验，非字符串）。
7. 决定「谁能发布」的授权面写操作（成员授予 `manager.sync_members(capability, space_id, members, ...)`、归档 `manager.archive_space(capability, space_id)`）与内部写同口径：一律要求该对象凭证，任意调用方不得自行扩员或归档既有空间。
8. 载荷自述身份不得越过署名：`claim_task` 的 `worker_id`、用户参与消息的 `user` 必须与署名主体一致（`model.actor_key` 归一 `user:owner` ≡ `owner`），不一致即 `not_authorized`。

### 4.2 呈现（读取路径）

- `chat_view(space_id, since_seq=0, limit=None)`：重放日志 → 群聊条目（`seq`、`actor`、`at`、`kind`、`text`），并追加 `presentation_latency_ms = now - at` 样本；
- `board_view`：按 kind 分组的看板泳道；`task_view(task_id)`：该任务的全部消息时间线；
- `latency_summary()`：`count`/`p50`/`p95`/`max`，P95 用最近 N 条样本（默认 500）保证口径稳定且内存有界。

### 4.3 组织空间自动建立（对任务 07 的接口契约）

`OrganizationSpaceSync(manager, organization, include_groups=True).sync(archive_missing=True)`（组合组织公共 API `snapshot()`，不改组织构件）：

1. 遍历 `snapshot()` 的部门/小组记录（`kind` ∈ {`department`,`group`}），为每个部门/小组建立 `space_<object_id>`，`source_object_id` 指向组织记录；
2. 授权成员 = 记录 `members` ∪ `{lead_worker_id}`，`decision_authority` 自组织记录复制；
3. 已存在空间则调用 `manager.sync_members(capability, space_id, members, name=..., decision_authority=...)` 对齐（新增/移出成员），版本 +1；`capability` 为 `OrganizationSpaceSync` 自管理器取得的对象凭证（授权面写操作，见 §4.7）；
4. 组织记录被撤销（`revoked`）/过期而从快照消失时，`archive_missing=True` 调用 `manager.archive_space(capability, space_id)` 置 `archived`，不再接收新消息（`space_archived`）；跨部门协商空间不参与组织同步；
5. `include_groups=False` 表示「本轮只同步部门」：被过滤的小组仍计入 `seen`，其既有空间不得被 `archive_missing` 当作失去组织来源而归档（跳过 ≠ 撤销），且小组空间在 `include_groups=False` 下永不被自动归档；
6. 返回 `{"created","updated","unchanged","archived","errors"}`；单个对象异常（非法对象 ID、非法成员集合、空间读写失败，含归档失败）记入 `sync_errors`（`object_id` + 稳定 `reason`）并 `continue`，不中断其他对象。

### 4.4 任务表双向同步（对任务 03 的接口契约）

| 方向 | 通道 | 去重键 |
|---|---|---|
| 任务表 → 黑板 | `TaskBoardSync.event_hook(event_type, task_dict, payload)` 经 `attach(registry, chain)` 组合进 `TaskRegistry.event_hook`（`publish_internal`，`refs.origin="task_sync"`） | `event:<task_id>:<event_type>:<to|reason>:<at>` 键 |
| 黑板 → 任务表 | `TaskBoardSync.on_message(message)`（经 `subscribe()` 注册为空间订阅者）调 `TaskRegistry.create/publish/claim/report_status/complete` 公共 API | `message_id` 键 |

事件映射（`TASK_TRANSITION_KINDS`，按 `transition` 事件的目标状态）：`running`→`task_claimed`、`blocked`→`discussion`、`completed`→`result_publication`、`failed`→`review_feedback`；`created` 事件→`task_published`；其余迁移只留审计不广播。`progress_report` 不来自任务迁移事件（任务表进度上报本身不产生转换事件），由 `manager.report_progress` 直接发布；任务表 → 黑板只接受 `publish_internal` 写入（`actor=blackboard` 仅作审计署名）。

回环防护：黑板 → 任务表写回期间置 `_suppress_task_events` 重入守卫，写回触发的任务事件不再回写黑板；两个方向各自维护去重集合（`seen_events` / `seen_messages`），且 `refs.origin="task_sync"` 或 `actor=blackboard` 的消息不进入黑板 → 任务表路径。

去重记账时机：`seen_events` 仅在 `publish_internal` 成功落盘后写入（发布失败/空间归档被隔离时不记账），同一事件重投仍会重试，不因一次失败被永久判重。`TaskBoardSync.attach` 幂等：同一同步实例重复挂载不再重复包装既有 `event_hook` 链（以 `_blackboard_task_sync` 标记判定所有权）。

回写不得采信载荷自述身份：`_write_back` 先校验 `payload.worker_id` 与消息署名主体一致（`TaskBoardSync._require_payload_subject`），一致才调 `TaskRegistry.claim/report_status/complete`；不一致按 `not_authorized` 记入 `sync_errors`（`direction=board_to_task`），任务表保持原状态。

### 4.5 决策同步钩子

```python
hook = DecisionSyncHook(target=callable_or_none)   # 可插拔同步目标，target=None 时仅本地留痕
record = manager.record_decision(space_id, actor, decision, doc_version="v1.2", git_sha="<sha>")
# record.refs: {"doc_version": "v1.2", "git_sha": "<sha>", "at": "<utc>"}
manager.register_decision_hook(hook)   # M4 任务 19 在此接管文档写回
```

钩子契约：`hook(message: dict, space: dict) -> dict`（`DecisionSyncHook.__call__`），调用后把同步条目追加到 `hook.synced` 并返回该条目，`target(message, space)` 非空时先转发再返回；异常隔离并记入 `manager.decision_hook_errors`。`manager.export_decisions(space_ids=None)` 输出带版本绑定与 git sha/时间戳的决策清单（NFR-006 证据）。决策发布前仍走成员授权（与普通消息同一口径）。

### 4.6 用户参与与决策请求（NFR-009）

`manager.add_user_discussion(space_id, user, body, actor=None)` 发布用户讨论；`manager.request_user_decision(space_id, user, body, blocked_reason, waiting_on, attempted_paths, actor=None)` 发布决策请求：

- 底层消息 `kind=user_participation`、`actor="user:<name>"`、`payload.role=discussion|decision_request`；`user:<name>` 需在空间 `members` 中授权；
- 三要素缺一即 `invalid_payload`（`blocked_reason`/`waiting_on`/`attempted_paths` 非空）；
- `attempted_paths` 为已尝试路径清单，`waiting_on` 为等待对象（Worker/部门/用户），拒绝空串与占位符；
- 署名主体必须与 `payload.user` 一致：显式传 `actor` 且与 `user` 不同主体（如成员 `wrk_…` 替 `owner` 署名）即 `not_authorized`；`user` 为空 → `invalid_actor`。用户主体进入空间成员表走组织派生路径（`OrganizationSpaceSync.sync` → `manager.sync_members(capability, …)`），不接受任意调用方自助扩员。

### 4.7 授权面与进程内信任边界

| 入口 | 鉴权口径 | 说明 |
|---|---|---|
| `publish` / 十类便捷发布 | 空间成员（`members`）且空间未归档 | 公开发布路径 |
| `publish_internal` | 管理器对象凭证 `_system_capability` | 组织/任务桥接写入 |
| `sync_members` / `archive_space` | 管理器对象凭证 `_system_capability` | 授权面：决定谁能发布、空间是否只读 |
| `create_space` / `create_department_space` / `open_negotiation_space` | 公开（仅新建） | 只新建空间、不改动既有空间授权；`source_object_id` 绑定与成员派生由 `OrganizationSpaceSync` 统一承担 |
| `claim_task` | 署名主体 = `payload.worker_id` | 不允许替他人认领 |
| `add_user_discussion` / `request_user_decision` | 署名主体 = `payload.user` | 不允许替他人署名 |
| 黑板 → 任务表回写 | 消息署名 = `payload.worker_id` | 不采信载荷自述身份 |

**信任边界（显式声明）**：单机 OPC 进程内运行时没有外部主体认证，`_system_capability` 是**对象身份凭证**——它能阻止「字符串伪造」与「误调用」（如 `publish(actor="blackboard")`、`sync_members(space, [...])` 漏传凭证），但无法阻止同进程内已持有该对象引用的代码。真正的边界由调用方（桥接层、进程/租户边界）承担；若 M4 引入跨进程或外部主体调用，须以签名令牌替换该对象凭证。

## 5. 性能设计（nfr-baseline §4）

| 指标 | 目标 | 手段 |
|---|---|---|
| 黑板吞吐 | ≥50 msg/s | 单行追加 + 尾部取 seq（O(1)）+ 不逐条 fsync；事件分发为内存回调 |
| 群聊呈现延迟 | P95 ≤2 s | 投影只读日志、无二次落盘；延迟样本随视图计算 |

压测口径（与 `scripts/blackboard_demo.py` 第 6 段一致）：单进程连续发布 N=2000 条 `progress_report`，每 50 条读回一次 `chat_view`（模拟订阅者持续可见），`elapsed` 计时得 msg/s；呈现延迟取「消息写入时刻 → 读出时刻」毫秒差，P95 统计最近 500 条样本（`latency_sample_window`）。

延迟段必须使用**真实时钟**：冻结时钟下消息 `at` 与读出时刻同值，P95 恒为 0 ms，只用于验证延迟公式可复算（`test_p95_presentation_latency_within_budget`），**不构成「P95 ≤2 s」证据**；证据由演示脚本真实时钟段提供（`p95_ms > 0` 为断言前提）。门禁用例以 N=200 作快速回归（`test_publish_throughput_meets_baseline`），与演示同口径、仅抽样规模不同。本机实测参考：2000 条 0.38 s → 5313.8 msg/s，真实时钟 P95 = 11.2 ms。

## 6. 配置（`config/blackboard-model.json`）

| 段 | 内容 |
|---|---|
| `schema_version` | 配置版本（1） |
| `message_kinds` | 十类消息的 `required_fields` / `description` / `chat_visible` |
| `space_kinds` | `department`/`group`/`cross_department` 的 ID 前缀与是否随组织自动建立 |
| `performance` | `throughput_target`=50、`presentation_latency_p95_ms`=2000、`latency_sample_window`=500 |
| `decision` | 决策记录必需绑定字段（`doc_version`/`git_sha`/`at`） |
| `user_participation` | 用户决策请求三要素字段名（NFR-009） |

新增消息类型或调整必填字段只需改配置，不改构件代码（NFR-004）。

## 7. 验证矩阵

| 层面 | 用例/命令 | 判据 |
|---|---|---|
| 模型/配置 | `tests/test_blackboard_model.py` | 十类声明齐备、非法配置/未知 kind/缺字段拒绝 |
| 存储/投影 | `tests/test_blackboard_store.py` | 追加不改写、跨实例读回、seq 连续、并发追加不丢条、投影重建一致 |
| 空间 | `tests/test_blackboard_space.py` | 组织配置自动建空间、成员授权、非法成员拒绝、归档空间拒收、协商空间成员为部门并集 |
| 授权面 | `tests/test_blackboard_space.py`、`tests/test_blackboard_user.py`、`tests/test_blackboard_task_sync.py` | 成员授予/归档缺凭证即 `not_authorized`（伪造对象/漏传均拒绝）；用户署名与 `payload.user` 不一致拒绝；认领写回不采信 `payload.worker_id` |
| 组织同步健壮性 | `tests/test_blackboard_task_sync.py` | 单对象异常隔离（合法对象仍建成/对齐）、`include_groups=False` 不归档小组空间 |
| 任务同步 | `tests/test_blackboard_task_sync.py` | 事件→消息、消息→任务表、双向去重、钩子异常隔离 |
| 决策 | `tests/test_blackboard_decision.py` | 版本/git sha/时间戳三绑定、导出、钩子调用与异常隔离 |
| 用户 | `tests/test_blackboard_user.py` | 讨论消息、决策请求三要素、缺要素拒绝 |
| 性能 | `tests/test_blackboard_performance.py` | ≥50 msg/s、P95 ≤2 s |
| 零改核 | `tests/test_blackboard_no_kernel_change.py` | 仅新增 `src/evilswe/blackboard/`，既有模块零 diff |
| 文档/CI | `python3 scripts/check_docs.py`、`sh scripts/ci_check.sh` | 退出码 0；`CI 结果：PASS`（10 步） |