# Issue #32 需求文档：GitHub 仓库绑定与源码读取（含 ADR-0009 转正）

| 属性 | 内容 |
|---|---|
| Issue | #32 · 完成任务 [`todo/12-task12-github-binding-source-read.md`](../../todo/12-task12-github-binding-source-read.md) |
| 里程碑 | M3 · 出口判据 ①（用户授权绑定目标仓并可读取指定 commit 内容） |
| 需求来源 | [SRS v1.0 §10.1](../srs-v1.0.md)（GH-001~GH-003）、[milestones.md §2](../milestones.md) M3 出口判据 ①、§4 决策窗口（M3 到期 ADR-0009） |
| 非功能依据 | NFR-003（异常附原因码与依据）、NFR-004（配置化不改核）、NFR-006（读取留证绑定 commit sha、游离记录 0）、NFR-008（凭据最小范围、短期有效、不落日志/文件） |
| 架构依据 | [ADR-0001](../adr/ADR-0001-microkernel-boundary.md)（网关属平台能力边界）、[ADR-0006](../adr/ADR-0006-sandbox-management.md)（凭据纪律延伸）、[ADR-0009](../adr/ADR-0009-promotion-model-allocation.md)（本任务内转正） |
| 前置依赖 | 任务 04 权限核验通道（Issue #14）、任务 05 持久化通道（Issue #16）、任务 09 记忆通道（Issue #24），均已合入 `main` |
| 版本 | v1.0（2026-12-21） |

## 1. 目标

实现 GitHub 只读集成基础：用户授权与仓库绑定（GH-001）、经 GitHub API 获取仓库内容
（GH-002）、读取指定提交版本（GH-003）；并在本任务内完成 ADR-0009 转正。
成功标准 = 授权绑定流跑通且绑定状态可查 + 按 ref/sha 读取内容并留证（记录含完整 commit sha）
+ 越界访问被拒 + 凭据不落库 + ADR-0009 含 `## 9. 决策` 五要素且索引状态更新 +
`python3 scripts/check_docs.py` 退出码 0 + `sh scripts/ci_check.sh` 全绿（15 步）。

## 2. 工作项（做）

| 编号 | 工作项 | 出处 |
|---|---|---|
| R1 | ADR-0009 转正：完成 §4 评估结论、追加 `## 9. 决策` 五要素、更新 `docs/adr/README.md` 状态列与统计、同步 SRS §17.2 与根 README 状态表述 | todo/12 §工作范围 1 |
| R2 | `config/github-gateway.json`：操作闭集、范围、凭据窗口（默认/上限 TTL、允许范围）、API 基址与版本、留证规则（NFR-004 扩展点） | Spec Technical Approach、NFR-004 |
| R3 | `src/evilswe/github/{constants,errors,model,catalog,credential,client,store,permission,manager,__init__}.py` | Spec Affected Modules |
| R4 | 仓库绑定（GH-001）：授权签发短期只读凭据（明文不落库，只存 sha256 指纹）→ 目标仓登记（owner/repo/默认分支）→ 绑定状态查询（含凭据有效性派生）；解绑与重新绑定幂等 | todo/12 §工作范围 2 |
| R5 | 内容读取（GH-002）：文件内容与文件树；指定 commit/ref 版本读取（GH-003，简称 sha 先解析为完整 sha） | todo/12 §工作范围 3 |
| R6 | 凭据纪律：绑定仓只读起步（`repo:read`）、TTL≤3600 s、过期/撤销/指纹错配 fail-closed、令牌不进日志/库文件 | todo/12 §工作范围 4、NFR-008 |
| R7 | 读取留证：每次读取生成留证记录（仓、ref、完整 commit sha、路径、内容摘要、时间）并作为项目记忆条目落库；完整性统计 + 抽样回查 | todo/12 §工作范围 5、NFR-006 |
| R8 | 权限核验：绑定与每次读取都经身份权限通道核验（`repo:read`），未装配通道/无授权/写操作一律默认拒绝 | Spec Technical Approach 4 |
| R9 | `tests/test_github_{binding,content,commit_read,no_kernel_change}.py`、`scripts/github_demo.py`、`ci_check.sh` 第 15 步、README 与 `docs/issue-32/` 文档 | Spec Acceptance Criteria |

## 3. 不做（范围守卫）

- 不实现分支/PR/合并写操作（M7 任务 31）；`write_file` 恒拒以留显式越权用例。
- 不实现 Issue 事件接收（M8 任务 35）与需求分析（任务 13）。
- 不实现 ADR-0009 完整「按任务复杂度动态分配模型」机制（归 M6 任务 28），本任务只完成转正决策。
- 不联网调用真实 GitHub（测试/演示用确定性内存替身，不消耗真实配额）；默认 HTTPS 客户端只提供只读 GET。

## 4. 验收标准

- [ ] 全量测试通过（`python3 -m unittest discover -s tests -p "test_*.py"`，`Ran N tests` 且 `OK`）。
- [ ] 授权绑定流跑通：授权 → 目标仓登记 → 绑定状态可查（演示输出授权/绑定/状态三段证据）。
- [ ] 指定 commit 读取：按 ref/sha 读取历史版本内容，留证记录含完整 40 位 commit sha。
- [ ] 越界访问被拒：未绑定仓 `github_repo_not_bound`、写操作 `github_write_forbidden`、
      错误令牌 `github_credential_invalid`、过期窗口 `github_credential_expired`、无权限身份默认拒绝。
- [ ] 读取留证绑定 commit sha 且抽样 ≥20 条逐条回查一致；游离/记忆缺失/损坏记录均为 0。
- [ ] 库文件内检索不到令牌明文（NFR-008）。
- [ ] ADR-0009 含 `## 9. 决策` 五要素（选择/理由/被否决方案/决策人/日期），索引状态 `accepted`。
- [ ] 既有微核源码零改动（唯一例外：`organization/baseline.py` 的 `COMPONENT_DIRS` 单点增列 `github`）。
- [ ] `python3 scripts/check_docs.py` 退出码 0；`python3 scripts/check_undefined_names.py` 退出码 0；
      `sh scripts/ci_check.sh` 输出 `CI 结果：PASS`。