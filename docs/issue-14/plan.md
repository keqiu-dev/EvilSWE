# Issue #14 方案设计：模型调用与权限核验

| 属性 | 内容 |
|---|---|
| Issue | #14 |
| 上游需求 | [spec.md](./spec.md) |
| 架构依据 | [ADR-0001](../adr/ADR-0001-microkernel-boundary.md)（单体微核 + 可替换插件）、[ADR-0002](../adr/ADR-0002-worker-runtime-model.md)（身份与模型资源绑定） |
| 实现基线 | [issue-8 plan.md §1](../issue-8/plan.md)（Python 3.8+ 标准库、分层结构）、[issue-12 plan.md](../issue-12/plan.md)（store seam + export 契约） |
| 版本 | v1.0（2026-12-18） |

## 1. 构件定位与依赖方向

```
model.constants ──> model.errors ──> model.model / catalog / permission / invoker / ledger
catalog.py（模型目录 + 单价配置，NFR-004）
permission.py（身份 permission 规则解析与默认拒绝核验）
invoker.py（ScopedCredential / CredentialProvider / ModelProvider / MockModelProvider）
ledger.py（CallLedger / DenialLedger，NFR-007 字段与 NFR-003 留证）
        └──> model.registry（ModelRegistry 门面）
               ├── 只读 identity.registry（读取 model / permission / schema_version）
               └── 不依赖 task 模块（task_id 由调用方透传）
```

- 仅新增 `src/evilswe/model/`，不改 `identity` / `soul` / `task` 既有语义。
- `ModelRegistry` 构造注入 `IdentityRegistry` 鸭子类型引用（只调用 `get(worker_id)`），无静态循环导入。
- 调用链：`resolve_models`（身份 model 属性 ∩ 目录）→ 权限核验（默认拒绝）→ 凭据窗口（TTL≤300s）→ provider 调用 → 记账 / 拒绝留证。

## 2. 目录结构

```
src/evilswe/model/
├── __init__.py      # 包导出（常量、原因码、目录、权限、凭据、provider、账本、门面）
├── constants.py     # id 前缀/形态、TTL/窗口、NFR-007 字段集、单价单位
├── errors.py        # ModelError / ModelCatalogError / ModelPermissionDenied / ModelCredentialError / ModelLedgerError + 原因码闭集
├── catalog.py       # ModelSpec / ModelCatalog：加载、校验、查询
├── model.py         # InvocationRequest / InvocationResult / ProviderResponse
├── permission.py    # parse_permissions / evaluate_permissions / PermissionDecision
├── invoker.py       # ScopedCredential / CredentialProvider / ModelProvider / MockModelProvider / 脱敏
├── ledger.py        # CallLedger / DenialLedger（内存 seam + export/from_export）
└── registry.py      # ModelRegistry.bootstrap / resolve_models / invoke / list_* / export
config/model-catalog.json        # 模型与入/出单价声明（目录版本 v1）
tests/test_model_*.py            # 合法链路、越权用例集、凭据纪律、错误路径
scripts/model_demo.py            # 一次成功调用 + 一次越权拒绝记录（M1 判据 ①③）
scripts/ci_check.sh              # 新增第 6 步模型演示
docs/issue-14/{spec,plan,task}.md
```

## 3. 数据设计

### 3.1 模型目录（`config/model-catalog.json`）

```json
{
  "schema_version": 1,
  "version": "v1",
  "currency": "USD",
  "unit": "per_1k_tokens",
  "models": [
    {
      "id": "primary-model",
      "provider": "mock",
      "input_price": 0.003,
      "output_price": 0.015,
      "description": "主模型（默认分工模型，演示/测试用 mock 实现）"
    }
  ]
}
```

- `version` 写入拒绝留证的 `object.version`（NFR-003 对象+版本）。
- 新增模型只追加 `models` 条目（NFR-004）；单价为每千 token 报价，`cost = input_tokens/1000*input_price + output_tokens/1000*output_price`。
- 校验失败统一抛 `ModelCatalogError`（原因码 `model_catalog_invalid`）。

### 3.2 权限条目与核验决策

- 条目闭集：`model:invoke:<model_id|*>`、`project:<id>`、`task:<id>`；其它命名空间的通用权限（如 `repo:read`）形态合法时忽略，已知命名空间形态非法（空串、非法操作、非法 id、段数不符）→ `invalid_permission`。
- 核验输出 `PermissionDecision(allowed, reason, message, required, granted)`；`allow` 时 reason=`allowed`；`deny` 时 reason 取闭集原因码。
- 默认拒绝顺序：

| 顺序 | 条件 | 原因码 |
|---|---|---|
| 1 | 请求模型不在身份 `model` 列表 | `model_not_granted` |
| 2 | `permission` 为空列表 | `empty_permission` |
| 3 | 操作非 `invoke` | `operation_not_authorized` |
| 4 | 无匹配 `model:invoke:<model_id>` / `model:invoke:*` | `model_not_authorized` |
| 5 | 含 `project:` 授权但请求缺 project | `project_scope_required` |
| 6 | 请求 project 不匹配已授权集合（或无任何 project 授权） | `project_scope_denied` |
| 7 | 含 `task:` 授权但请求缺 task | `task_scope_required` |
| 8 | 请求 task 不匹配已授权集合（或无任何 task 授权） | `task_scope_denied` |

### 3.3 短期凭据（NFR-008）

- `ScopedCredential` 字段：`worker_id`、`model_id`、`project`、`task_id`、`issued_at`、`expires_at`、`ttl_seconds`、内部 `_secret`（`cred_<32hex>`）、`_consumed`、`_invalidated`。
- `CredentialProvider.issue(...)` 默认 TTL 300s；传入 TTL 大于 `CALL_WINDOW_SECONDS` 时截断为窗口上限；`validate(credential, worker_id, model_id, project, task_id)` 校验：
  - 已消费 → `credential_reuse`；
  - 已吊销 → `credential_invalid`；
  - 过期（`now >= expires_at`）→ `credential_expired`；
  - worker 不匹配 → `credential_worker_mismatch`；
  - model / project / task 不匹配 → `credential_scope_denied`。
- `revoke/consume` 清空 `_secret` 并置不可用；`repr`/`str`/`to_dict` 固定脱敏 `[REDACTED]`；`reveal()` 仅在活跃窗口返回原文。
- `ModelRegistry.invoke` 在 `try/finally` 中发凭据、核验、调用，无论成功/失败/超时一律吊销；凭据相关失败写入拒绝留证后重新抛出。

### 3.4 调用记账（NFR-007）

```json
{
  "call_id": "mcl_<32hex>",
  "at": "<UTC ISO-8601>",
  "status": "completed | failed",
  "model": "primary-model",
  "provider": "mock",
  "input_tokens": 12,
  "output_tokens": 20,
  "input_price": 0.003,
  "output_price": 0.015,
  "unit": "per_1k_tokens",
  "cost": 0.000336,
  "duration_ms": 0.123,
  "task_id": "tsk_<32hex> | null",
  "worker_id": "wkr_<32hex>",
  "project": "proj-1 | null",
  "evidence_ref": "evd_<32hex>"
}
```

- NFR-007 必填字段集 `NFR_007_FIELDS = (input_tokens, output_tokens, model, input_price, output_price, duration_ms, task_id, worker_id, project)`；每条记录还必须含 `call_id/at/status/provider/unit/cost/evidence_ref`。
- provider 失败/超时也记一条 `status=failed`、token=0 的记录（耗时真实测量），便于成本与故障观测；不写拒绝留证（拒绝留证只属于权限/凭据拒止）。

### 3.5 拒绝留证（NFR-003）

```json
{
  "denial_id": "dnl_<32hex>",
  "at": "<UTC ISO-8601>",
  "reason": "model_not_authorized",
  "message": "...",
  "object": {"type": "model", "id": "fast-model", "version": "v1"},
  "requested_scope": {"model": "fast-model", "operation": "invoke", "project": "proj-1", "task_id": "tsk_..."},
  "basis": {
    "object": {"type": "identity", "id": "wkr_...", "version": 1},
    "attribute": "permission",
    "rule": "model:invoke:<model_id|*> + project/task scope",
    "evidence_ref": "evd_<32hex>"
  },
  "evidence_ref": "evd_<32hex>",
  "worker_id": "wkr_...",
  "task_id": "tsk_...",
  "project": "proj-1"
}
```

- `object` 提供被拒模型对象与目录版本，`basis.object` 提供身份依据对象与档案 schema 版本，`evidence_ref` 为证据指针 —— 满足「对象 + 版本 + 证据指针」，缺依据率 0。

### 3.6 导出契约

- `CallLedger.export()`：`{"schema_version": 1, "count": N, "records": [调用记录...]}`（按写入顺序，深拷贝）。
- `DenialLedger.export()`：`{"schema_version": 1, "count": N, "records": [拒绝记录...]}`。
- `from_export(snapshot)` 校验 schema_version、records 列表与每条必填字段，坏载荷抛 `ModelLedgerError`（`model_ledger_error`）。
- `ModelRegistry.export()`：`{"schema_version": 1, "count": N, "records": [...calls...], "denials": [...denials...]}`。

## 4. 调用流程

1. 校验 worker 存在（`IdentityRegistry.get` 只读）；不存在 → `worker_not_found`。
2. 校验 prompt/参数；非法 → `invalid_invocation`。
3. 校验模型 id 在目录中；未知 → `model_not_found`。
4. 读取身份 `model` 属性：缺失/类型非法/空列表/不含请求模型 → 写拒绝留证并抛 `ModelPermissionDenied` 对应原因码。
5. 读取身份 `permission` 属性并核验范围；拒绝 → 写拒绝留证并抛 `ModelPermissionDenied`。
6. 发放短期凭据 → 核验凭据（失败写拒绝留证并抛 `ModelCredentialError`）→ 解析 provider → `provider.invoke(request, credential, timeout=...)`。
7. provider 异常/超时 → 吊销凭据、写 `status=failed` 记账、脱敏后抛 `provider_error` / `provider_timeout`。
8. 成功 → 吊销凭据、构造 NFR-007 记录写 `CallLedger`、记录不含凭据的结构化日志、返回 `InvocationResult`。
9. 记账字段与返回值一致（`call_id`、token、耗时、归属、证据指针）。

## 5. Mock provider 与可替换 seam

- `MockModelProvider.invoke` 确定性计算：`input_tokens = max(1, ceil(len(prompt.strip())/4))`，结果文本 `mock[<model_id>]: <prompt>`，`output_tokens` 按结果文本长度同法估算；不访问网络、不持久化任何内容。
- `ModelRegistry.bootstrap(providers={...})` 支持按目录 `provider` 名注入自定义 provider（M6 降级/切换在此扩展）；目录 provider 未装配 → `provider_error`（调用前/后记账失败记录）。
- 日志只输出 `call_id / worker_id / task_id / project / model / status / tokens / duration / evidence_ref`，不输出 prompt 原文与凭据。

## 6. 风险与缓解

| Risk | Impact | Mitigation |
|---|---|---|
| 凭据泄漏至日志/异常/导出/Worker 存储 | High | 凭据对象脱敏 repr/to_dict；异常消息正则脱敏；调用后吊销；扫描用例门禁 |
| 权限规则过松导致越权放行 | High | 默认拒绝 + 范围双向校验（缺失与不匹配均拒）+ 参数化越权用例集 100% 拒绝门禁 |
| 空 model/permission 隐式放行 | High | 空列表/缺失属性直接拒绝并给稳定原因码/留证 |
| 与 M5/M6 接口漂移 | Med | ledger 按 NFR-007 字段导出；provider/凭据源/模型解析均为可替换 seam |
| 目录损坏被静默兜底 | Med | 严格校验并在加载/装配阶段抛 `model_catalog_invalid` |
| 文档门禁/CI 回归 | Low | 沿用 issue-8/10/12 约定；`check_docs.py` 与六步 `ci_check.sh` 收口 |

## 7. 测试策略

- `tests/test_model_invocation.py`：合法调用链路、模型解析/目录扩展、未知模型、空 model/permission、非法权限、provider 异常/超时、目录损坏、≥20 条记账抽样、导出往返。
- `tests/test_model_permission.py`：越权用例集（无授权模型、空权限、跨 project/task、范围缺失、操作越权、通配授权正向）100% 拒绝 + 留证字段 + 拒证导出往返。
- `tests/test_model_credentials.py`：TTL 默认/上限、一次性使用与调用后失效、过期/跨 Worker/范围越界/复用/非法凭据拒绝与留证、凭据在日志/异常/导出/Worker 存储零命中。
- `scripts/model_demo.py`：M1 判据 ①③ 可重复演示证据；`scripts/ci_check.sh` 第 6 步纳入门禁。