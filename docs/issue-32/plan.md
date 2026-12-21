# Issue #32 方案设计：GitHub 只读网关构件

| 属性 | 内容 |
|---|---|
| Issue | #32 |
| 上游 | [spec.md](./spec.md)、[todo/12-task12-github-binding-source-read.md](../../todo/12-task12-github-binding-source-read.md) |
| 架构依据 | [ADR-0001](../adr/ADR-0001-microkernel-boundary.md)（网关边界）、[ADR-0009](../adr/ADR-0009-promotion-model-allocation.md)（转正结论）、[ADR-0006](../adr/ADR-0006-sandbox-management.md)（凭据纪律延伸） |
| 版本 | v1.0（2026-12-21） |

## 1. 总体结构

```
src/evilswe/github/
├── constants.py    # 操作闭集/范围/绑定状态/ref 类型/命名空间/ID 形态
├── errors.py       # GithubError + 稳定原因码闭集（NFR-003）
├── catalog.py      # config/github-gateway.json 加载与结构校验（单一真值、失败关闭）
├── model.py        # 授权/绑定/留证记录校验、owner·repo·path·sha 规范化、checksum
├── credential.py   # 凭据窗口：签发（只存指纹）、核验（期限/范围/指纹）
├── client.py       # 默认只读 HTTPS 客户端 + 确定性内存替身（测试/演示）
├── store.py        # 自持命名空间（同库 evilswe-state.json）+ tmp/fsync/os.replace
├── permission.py   # 复用 model/permission 形态解析，按 repo:read 默认拒绝核验
├── manager.py      # authorize/bind/status/unbind/read_file/read_tree/read_commit/留证
└── __init__.py     # 公共导出
```

调用关系单向：`manager → store/model/catalog/credential/client/permission`。对既有构件只调用
公共 API——`identity`（权限属性读取经注入回调）、`memory`（`add_entry` / `expire` / `get`）、
`persistence`（同库文档读写）。既有微核源码零改动（NFR-004；唯一例外见 §7）。

## 2. 数据模型（三个命名空间）

| 记录 | 命名空间 | 关键字段 | 防半写 |
|---|---|---|---|
| 凭据授权 `ghgrant_*` | `github_credentials` | worker_id、scopes（`repo:read`）、issued_at/expires_at、token_fingerprint（sha256，明文不落库）、revoked_at、history | checksum |
| 仓库绑定 `ghbind_*` | `github_bindings` | worker_id、repo_key（owner/repo）、default_branch、scopes、credential（grant_id + 指纹 + 窗口）、status（active/unbound）、bound_at、history | checksum |
| 读取留证 `ghread_*` | `github_read_evidence` | binding_id、repo_key、operation、path、ref + ref_kind（branch/commit）、commit_sha（完整 40 位）、content_sha256、size、worker_id、task_id、project、read_at、memory_entry_id | checksum |

检查点/任务等既有四个命名空间与 memory/context 命名空间保持不变：本构件自带命名空间承载，
`GithubStore` 复用 `JsonPersistenceStore.load_document()` 的 schema 校验与同一原子写纪律。

## 3. 关键流程

### 3.1 授权 → 绑定（GH-001）

1. `authorize(worker_id, token, ttl_seconds=None)`：先经身份权限通道确认 `repo:read`，
   再签发凭据（TTL 默认 900 s、上限 3600 s；只落指纹），返回记录不含明文。
2. `bind(grant_id, owner, repo, default_branch=None, token=None)`：凭据必须在窗口内且在
   权限通道可核验；`default_branch` 缺省时经 API 查询；同一 Worker 重复绑定幂等（沿用
   绑定 ID、刷新凭据窗口、`history` 记 `rebound`），他 Worker 抢绑 `github_repo_already_bound`。
3. `status(binding_id)`：持久字段 + `credential_status`（active/expired）与 `readable` 派生。
4. `unbind(binding_id)`：置 `unbound` 并留痕；此后读取 `github_binding_unbound`。

### 3.2 读取 → 留证（GH-002 / GH-003 / NFR-006）

1. `_prepare_read`：操作必须在只读闭集内 → 绑定必须 `active` → 权限核验 → 凭据核验
   （窗口 + 指纹 + 绑定/授权指纹一致）。
2. `_resolve_commit`：分支/标签/简称先解析为完整 40 位 sha（留证只接受完整值）；
   `read_commit` 入口只接受 7~40 位 hex commit_sha，分支/标签名直接
   `github_invalid_request`（保证 `ref_kind=commit` 留证准确）。
3. 取数：文件走 contents API（base64 解码 + `size` 与响应声明比对，不一致即半写拒绝）；
   文件树走 trees API（`truncated` 或超上限即拒绝，不以不完整结果留证）。
4. 留证：先以 `evidence_id` 写项目记忆（`layer=project`，`binding.git_sha=commit_sha`，
   `source.ref=evidence_id`），再封装 checksum 落库；落库失败把刚写的记忆条目
   `expire`，避免留下指向空留证的有效记忆。
5. `evidence_integrity()` 统计 完整 sha / 游离（绑定缺失）/ 记忆缺失 / 损坏；
   `sample_evidence(size, token)` 对每条抽样留证先经 `_prepare_read` 核验绑定状态、
   权限与凭据窗口/指纹，再按留证 sha 重新向 API 解析并逐条比对。

### 3.3 凭据纪律（NFR-008）

- 范围闭集只允许 `repo:read`；请求 `repo:write` → `github_write_forbidden`，
  配置声明允许写范围 → 配置错误 fail-closed。
- 令牌形态校验拒绝空白与控制字符（含 NUL/DEL）；令牌只在授权时算 sha256 指纹落库；每次读取现用现给，指纹不匹配即
  `github_credential_invalid`；过期/撤销分别 `github_credential_expired` / `revoked`。
- 默认 HTTPS 客户端令牌只进请求头，异常与返回值不含令牌；用例断言库文件内检索不到明文。

## 4. API 契约（对后续任务）

| 消费方 | 接口 | 说明 |
|---|---|---|
| 任务 31（M7 写操作） | 复用 `GithubManager` 的绑定的凭据窗口与 `GithubStore` 命名空间 | 写操作在 M7 单独引入，本任务不提供 |
| 任务 21（M5 沙箱取源码） | `read_commit(binding_id, commit_sha, path)` | DEV-002 版本读取 |
| 任务 34（M7 追溯链「代码」段） | `list_evidence()` / `evidence_integrity()` | 留证以完整 commit sha 为数据源 |

## 5. 失败路径与原因码

`github_repo_not_bound`、`github_repo_already_bound`、`github_binding_unbound`、
`github_write_forbidden`、`github_scope_not_allowed`、`github_permission_denied`、
`github_empty_permission`、`github_credential_{invalid,required,expired,revoked}`、
`github_not_found`、`github_api_error`、`github_gateway_unavailable`、
`github_evidence_{unbound,corrupt}`、`github_invalid_{request,record}`、
`github_config_error`、`github_store_error`。

## 6. 测试策略

- `tests/test_github_binding.py`：授权指纹与时限、范围拒绝、绑定/状态/解绑/幂等/抢绑、
  未绑定仓与写操作越权、未装配权限通道 fail-closed。
- `tests/test_github_content.py`：文件/文件树读取、留证并入项目记忆与完整性、令牌不落库、
  路径越界、权限回收、响应截断拒绝。
- `tests/test_github_commit_read.py`：指定 commit 历史版本、简称解析、留证 checksum 变异检测、
  游离记录计数、抽样 ≥20 条回查。
- `tests/test_github_no_kernel_change.py`：仅新增构件目录 + 白名单单点增列（NFR-004）。

## 7. 零改核例外

`src/evilswe/organization/baseline.py` 的 `COMPONENT_DIRS` 单点增列 `github`
（新增构件落位白名单；与 handover/context 构件落地口径一致），是本任务对既有微核源码的
唯一改动，由 `tests/test_github_no_kernel_change.py` 与演示的 `kernel_change_check` 共同校验。