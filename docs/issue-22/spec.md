# Issue #22 需求文档：黑板协作与群聊呈现

| 属性 | 内容 |
|---|---|
| Issue | #22 · 完成任务 `todo/08-task8-blackboard-collaboration.md` |
| 里程碑 | M2 · 出口判据 ②（黑板群聊承载多成员协作，吞吐 ≥50 msg/s、呈现延迟 P95 ≤2 s）+ AC-02 首次达成 |
| 需求来源 | [SRS v1.0 §5.1](../srs-v1.0.md)（黑板协作十一项内容与群聊呈现）、§5.2（跨部门负责人协作）、§15（AC-02 组织自主协作） |
| 非功能依据 | [nfr-baseline.md](../nfr-baseline.md) §4「黑板吞吐」行（≥50 msg/s、群聊呈现延迟 P95 ≤2 s）、NFR-004（配置化不改核）、NFR-006（正式决策绑定版本 + git sha + 时间戳）、NFR-009（请求决策可见阻塞原因 + 等待对象 + 已尝试路径） |
| 架构依据 | [ADR-0005](../adr/ADR-0005-blackboard-context.md)（方案 A：追加式事件日志 + 投影视图）、[ADR-0007](../adr/ADR-0007-department-lead.md)（跨部门协商的组织主体） |
| 上游任务文档 | [todo/08-task8-blackboard-collaboration.md](../../todo/08-task8-blackboard-collaboration.md) |
| 前置依赖 | 任务 03 任务表（Issue #12）、任务 07 组织配置（Issue #20），均已合入 `main` |
| 版本 | v1.0（2026-12-19） |

## 1. 目标

实现部门/工作小组与跨部门负责人共用的黑板协作构件，完成 M2 出口判据 ② 与 AC-02 首次达成：

1. **黑板空间**：`space_<org_id>` 随组织配置自动建立，授权成员来自组织记录的 `members`/`lead_worker_id`（任务 07 公共 API）。
2. **十类消息通道**：`task_published`/`task_claimed`/`progress_report`/`discussion`/`knowledge_share`/`result_publication`/`invitation_coordination`/`review_feedback`/`decision_record`/`user_participation` 的发布/订阅，消息只追加不改写（ADR-0005 方案 A）。
3. **群聊呈现**：`chat_view` 投影 + 呈现延迟统计（消息写入到用户可见），满足 P95 ≤2 s，吞吐 ≥50 msg/s。
4. **跨部门协商空间**：负责人级共享讨论空间；正式决定由 `record_decision` 绑定 `doc_version`/`git_sha`/UTC 时间戳，并触发可插拔同步钩子（M4 任务 19 的写回接口预留）。
5. **任务表双向同步**：任务事件（`event_hook`）落黑板消息，黑板 `task_published`/`task_claimed` 消息回写任务表，按消息/事件键去重（组合钩子，不改任务构件源码）。
6. **用户参与**：用户在黑板的讨论与决策请求消息；决策请求必须携带阻塞原因码 + 等待对象 + 已尝试路径（NFR-009）。
7. **演示与门禁**：`scripts/blackboard_demo.py` 输出压测、AC-02 简单/复杂任务、决策导出、用户消息往返证据，接入 `scripts/ci_check.sh` 第 10 步。

成功标准 = 全量单测通过 + 十类消息/投影/组织空间/任务同步/决策绑定/用户三要素/性能/零改核用例全绿 + 吞吐 ≥50 msg/s 且 P95 ≤2 s + `check_docs.py` 退出码 0 + CI 十步 `PASS` + 既有微核源码 diff 为空。

## 2. 范围

### 2.1 做

| 编号 | 工作项 | 出处 |
|---|---|---|
| R1 | `config/blackboard-model.json` 声明十类消息、空间类型、必填字段、性能目标 | Spec Technical Approach、ADR-0005 |
| R2 | `src/evilswe/blackboard/{constants,errors,catalog,model,store,projection,manager,integration,__init__}.py` | Spec Affected Modules |
| R3 | append-only JSONL 消息日志 + 单调 `seq` + 空间元数据原子写（tmp+fsync+`os.replace`） | ADR-0005 §9、NFR-006 |
| R4 | `space_<org_id>` 随组织配置自动建立并同步授权成员；组织记录变更后重新同步 | todo/08 §接口契约（对任务 07） |
| R5 | 十类消息发布/订阅 + `chat_view`/看板/任务视图投影 + 呈现延迟统计 | SRS §5.1、nfr-baseline §4 |
| R6 | 跨部门协商空间 + `record_decision`（doc_version/git_sha/UTC 时间戳）+ 可插拔 `DecisionSyncHook` | SRS §5.2、NFR-006 |
| R7 | 任务表双向同步：`event_hook` 组合（不改任务构件源码）+ 去重 + 黑板消息回写任务表 | todo/08 §接口契约（对任务 03） |
| R8 | 用户讨论与决策请求消息（阻塞原因/等待对象/已尝试路径，NFR-009） | AC-02、NFR-009 |
| R9 | `tests/test_blackboard_*.py`（模型/存储投影/空间/任务同步/决策/用户/性能/零改核） | Spec Acceptance Criteria |
| R10 | `scripts/blackboard_demo.py` + `ci_check.sh` 第 10 步 + README/文档更新 | todo/08「输出」 |

### 2.2 不做（明确边界）

| 编号 | 排除项 | 承担任务 |
|---|---|---|
| X1 | 记忆分层与黑板消息的长期知识沉淀 | 任务 09 / 任务 10 |
| X2 | 需求→任务的工程链路 | M3+ |
| X3 | 跨部门正式决定写回架构/任务文档的实际落地 | M4 任务 19（本任务只留可插拔钩子） |
| X4 | 前端 UI 渲染、WebSocket/SSE 推送通道 | 单机 OPC 前提，群聊以投影视图呈现 |
| X5 | 多机 HA / 分布式共识 / 多租户隔离 | 单机 OPC 容量前提（nfr-baseline §1） |
| X6 | 改写 identity/soul/task/model/persistence/recovery 既有语义 | 仅用任务/组织公共 API 与组合钩子 |

## 3. 术语

- **黑板空间**：一个共享协作空间，`space_id = space_<org_id>`（部门/小组）或 `space_negotiation_<slug>`（跨部门协商）。
- **消息**：不可变的事件记录，含 `seq`（空间内单调递增）、`kind`（十类之一）、`actor`、`at`、`payload`、`refs`。
- **投影**：由消息日志重放得到的视图（群聊 `chat_view`、看板 `board_view`、任务视图 `task_view`）。
- **呈现延迟**：消息写入时间到投影读出时间之差；P95 口径见 nfr-baseline §4。
- **正式决策记录**：`decision_record` 消息，绑定 `doc_version` + `git_sha` + UTC 时间戳，可通过导出接口引用。
- **DecisionSyncHook**：可插拔回调，收到决策记录后执行同步（M4 任务 19 的文档写回在此接入）。

## 4. 验收标准

| # | 判据 | 命令/证据 |
|---|---|---|
| 1 | 全量单测通过且新增黑板用例覆盖十类消息/日志投影/组织空间/任务同步/决策绑定与钩子/用户三要素/性能/零改核 | `python3 -m unittest discover -s tests -q` → `Ran N tests`（N>0）、`OK` |
| 2 | 吞吐 ≥50 msg/s 且呈现延迟 P95 ≤2 s | `tests/test_blackboard_performance.py`、`python3 scripts/blackboard_demo.py` 压测段输出 |
| 3 | AC-02 简单任务自主完成 + 复杂任务跨部门邀请 | 演示输出两条 AC-02 记录（简单：成员认领并完成；复杂：邀请其他部门 + 决策请求） |
| 4 | 跨部门协商空间 + 正式决策绑定版本/git sha/时间戳 + 同步钩子触发 | 演示输出决策导出（含 `doc_version`/`git_sha`/`at`）与钩子调用记录 |
| 5 | 用户决策请求含阻塞原因/等待对象/已尝试路径 | 演示输出 `user_participation` 决策请求消息三要素 |
| 6 | 任务表双向同步（事件→消息、消息→任务表）且去重 | `tests/test_blackboard_task_sync.py` |
| 7 | 微核零改动（NFR-004） | `git diff --name-only <base> -- src/evilswe \| grep -v '^src/evilswe/\(organization\|blackboard\)/'` 无输出 |
| 8 | 文档门禁与 CI | `python3 scripts/check_docs.py` 退出码 0；`sh scripts/ci_check.sh` → `CI 结果：PASS`（10 步） |

## 5. 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|---|
| JSONL 追加成为吞吐瓶颈 | 高 | 每条消息需要 O(1) 取末条 seq：只在文件尾部读最后一行，避免全量重放；不逐条 fsync |
| 多进程并发追加导致 seq 冲突 | 中 | 空间日志独占 flock 内「读末 seq → 写入」；单机 OPC 前提（nfr-baseline §1） |
| 任务事件与黑板消息双向同步形成回环 | 中 | 方向显式分离 + `message_id`/事件键去重集合，回写只经任务公共 API |
| 决策同步钩子异常拖垮发布路径 | 中 | 钩子异常隔离并记入 `decision_hook_errors`，不阻断消息落盘（与既有 `event_hook_errors` 口径一致） |
| 组织成员变更后空间授权陈旧 | 中 | 组织配置变更后调用 `manager.sync_members(capability, …)`（经 `OrganizationSpaceSync.sync`）重新对齐；示例与用例覆盖 |
| 授权面可被任意调用方改写（成员授予/归档/替他人署名/替他人认领） | 高 | 成员授予与归档要求管理器签发的对象凭证（与内部写 `publish_internal` 同口径）；用户参与与认领写回校验署名主体 = 载荷主体；进程内信任边界在 [plan.md §4.7](./plan.md#47-授权面与进程内信任边界) 显式声明 |
| 无意改动既有微核模块 | 高 | 零改核用例（白名单仅 `organization/`、`blackboard/`）+ 演示 git diff 校验 + CI 门禁 |