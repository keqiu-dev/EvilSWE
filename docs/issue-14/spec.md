# Issue #14 需求文档：模型调用与权限核验（K-010/K-008）

| 属性 | 内容 |
|---|---|
| Issue | #14 · 完成任务 `todo/04-task4-model-invocation-permission.md` |
| 里程碑 | M1 · 出口判据 ①（模型部分）、出口判据 ③（权限校验拒绝越权调用） |
| 需求来源 | [SRS v1.0 §12](../srs-v1.0.md)（K-008 权限管理 / K-010 资源管理）、[SRS v1.0 §4.5](../srs-v1.0.md)（模型资源按岗位与预算分配）、[docs/milestones.md](../milestones.md) M1 出口判据 ①③ |
| 非功能依据 | [NFR 基线](../nfr-baseline.md) NFR-003（拒绝依据引用）、NFR-007（成本台账粒度字段）、NFR-008（越权用例 100% 拒绝与最小短期凭据）、NFR-012（预留可替换模型解析入口） |
| 架构依据 | [ADR-0001](../adr/ADR-0001-microkernel-boundary.md)（单体微核 + 可替换插件）、[ADR-0002](../adr/ADR-0002-worker-runtime-model.md)（身份 Model 属性绑定模型资源） |
| 上游任务文档 | [todo/04-task4-model-invocation-permission.md](../../todo/04-task4-model-invocation-permission.md) |
| 版本 | v1.0（2026-12-18） |

## 1. 目标

在微核内核侧实现模型调用与权限核验构件（K-010/K-008）：

1. **可用模型解析**：读取 Worker 身份档案的只读 `model` 属性，对照可配置模型目录 `config/model-catalog.json` 解析可用模型集；解析入口保留可替换 seam（`ModelProvider` / provider 映射），为 M6 降级与切换预留。
2. **调用前权限核验**：按身份 `permission` 属性与请求范围（模型、操作、project/task 范围）执行默认拒绝的权限核验；越权请求抛稳定原因码并写入拒绝留证（被拒对象、请求范围、依据引用、证据指针）。
3. **模型调用通道**：通过 `ModelProvider` 协议与测试/演示用 `MockModelProvider` 发起一次调用，返回结果与 token 入/出、耗时等计量数据。
4. **调用记账**：每次调用按 NFR-007 字段集记录 token 入/出、模型、单价（入/出）、耗时、归属 `task_id`/`worker_id`/`project`，附 `call_id` 与时间戳，提供 `export()` 供 M5 成本台账消费。
5. **最小凭据纪律**：`CredentialProvider` 发放仅在调用窗口内有效的短期凭据（TTL ≤ 窗口，默认 300s），调用后立即失效；凭据不写入日志、异常原文、导出输出或 Worker 侧存储。

完成判据 = 一次合法模型调用可演示且记账字段齐全 + 一次越权调用被拒且留证可查 + 越权用例集 100% 拒绝 + 凭据零泄漏。

## 2. 范围

### 2.1 做

| 编号 | 工作项 | 出处 |
|---|---|---|
| R1 | `src/evilswe/model/` 分层：constants / errors / catalog / model / permission / invoker / ledger / registry / `__init__` | Spec §Affected Modules |
| R2 | 模型目录 `config/model-catalog.json`（模型 id、provider、入/出单价、目录版本，可配置扩展） | NFR-004、Spec Scope In |
| R3 | 权限核验：`model:invoke:<model_id|*>` + `project:<id>` / `task:<id>` 范围条目，默认拒绝，非法条目稳定原因码 | Spec Scope In、NFR-008 |
| R4 | `CredentialProvider`：窗口内短期凭据、TTL 上限、一次性使用、调用后失效、脱敏 repr / 导出 | NFR-008 |
| R5 | `ModelProvider` 协议 + `MockModelProvider` + 可替换 provider 映射 | ADR-0001、NFR-012 |
| R6 | `CallLedger` / `DenialLedger`：NFR-007 字段记录、拒绝留证（对象+版本+证据指针）、查询与 `export()` 往返 | NFR-003/NFR-007 |
| R7 | `ModelRegistry` 门面：`bootstrap / resolve_models / invoke / list_records / list_denials / export`；只读 `IdentityRegistry`，不反向依赖 `task` 模块 | Spec Technical Approach |
| R8 | 测试 `tests/test_model_*.py`、演示 `scripts/model_demo.py`、`scripts/ci_check.sh` 第 6 步、`README.md`、`docs/issue-14/` | todo/04「输出」 |

### 2.2 不做（明确边界）

| 编号 | 排除项 | 承担任务 |
|---|---|---|
| X1 | 模型降级/切换策略（故障/限流/预算降档触发） | M6 任务 28/29 |
| X2 | 成本台账汇总、对账与月度预算治理 | M5 任务 26 / M6 任务 29 |
| X3 | 沙箱凭据管理与计算/存储单独计账 | M5 任务 21 |
| X4 | 真实外部模型 provider 调用与真实计费 | 本任务仅提供 mock/provider 协议 |
| X5 | 修改身份属性目录十项基线字段或既有 identity/soul/task 语义 | 仅只读 `model` / `permission` 属性 |

## 3. 术语

| 术语 | 本任务口径 |
|---|---|
| 模型目录（model catalog） | `config/model-catalog.json` 声明的模型清单与单价表，含目录版本，是 NFR-004 配置扩展点 |
| 可用模型集 | 身份 `model` 属性与模型目录的交集；由 `resolve_models(worker_id)` 解析 |
| 权限条目 | 身份 `permission` 列表中的规则字符串：`model:invoke:<model_id|*>`、`project:<id>`、`task:<id>` |
| 默认拒绝 | 无匹配授权、空权限、空模型列表、范围不匹配或信息不完整一律拒绝，不隐式放行 |
| 拒绝留证（denial record） | 越权拒绝的可查询记录：被拒对象、请求范围、依据引用（对象+版本+证据指针） |
| 调用记账（call record） | 每次模型调用一条 NFR-007 字段集记录，供 M5 成本台账消费 |
| 证据指针（evidence ref） | 形如 `evd_<32hex>` 的稳定指针，关联调用或拒绝记录与其依据 |
| 调用窗口 | 单次模型调用的时间窗口；短期凭据 TTL 不得大于窗口（默认 300s），调用后立即失效 |

## 4. 功能需求

### 4.1 模型目录（R2）

- FR-1.1 目录顶层为对象，含 `schema_version`（值为 1）、`version`（非空字符串，用于拒绝留证的依据版本）、`models` 非空列表。
- FR-1.2 每条模型声明含 `id`（`^[a-z0-9][a-z0-9._-]{0,63}$`）、`provider`（非空字符串）、`input_price` / `output_price`（非负数值，布尔值拒绝）、`description`（非空字符串）。
- FR-1.3 模型 id 不得重复；目录缺失、非合法 JSON、字段缺失/类型非法、重复 id 均抛 `model_catalog_invalid`，不以默认值静默兜底。
- FR-1.4 新增模型只需追加配置声明（NFR-004），无需修改内核代码；单价单位为每千 token（`per_1k_tokens`）。

### 4.2 可用模型解析（R1/R7）

- FR-2.1 `resolve_models(worker_id)` 只读身份档案 `model` 属性（列表），返回按身份声明顺序去重的目录模型集。
- FR-2.2 身份不存在抛 `worker_not_found`；`model` 属性缺失/类型非法抛 `model_attribute_missing`；空列表抛 `empty_model_list`；列表项全部不在目录中抛 `model_not_found`。
- FR-2.3 解析入口可替换：`ModelRegistry.bootstrap(..., providers=...)` 注入 provider 映射，目录中 `provider` 字段决定调用实现；默认提供 `mock`。

### 4.3 权限核验（R3 / NFR-008）

- FR-3.1 权限条目解析闭集：
  - `model:invoke:<model_id>` 或 `model:invoke:*`（模型调用授权）；
  - `project:<id>`（项目范围授权）；
  - `task:<id>`（任务范围授权）。
- FR-3.2 非法权限条目（非字符串、空串、非法操作、非法目标 id、段数不符、已知命名空间形态错误）抛 `invalid_permission`；其它命名空间的通用权限（如 `repo:read`）形态合法时保留但不参与模型核验。
- FR-3.3 默认拒绝规则顺序：
  1. 请求模型不在身份 `model` 属性允许集 → `model_not_granted`；
  2. 身份 `permission` 为空 → `empty_permission`；
  3. 请求操作非 `invoke` → `operation_not_authorized`；
  4. 无匹配 `model:invoke:<model_id>` / `model:invoke:*` → `model_not_authorized`；
  5. 身份含 `project:` 授权条目时：请求必须提供已授权 project，缺失 → `project_scope_required`，不匹配 → `project_scope_denied`；请求提供 project 但身份无 `project:` 授权 → `project_scope_denied`；
  6. `task:` 范围同 project 口径：缺失 → `task_scope_required`，不匹配或无授权 → `task_scope_denied`。
- FR-3.4 拒绝时抛 `ModelPermissionDenied`（携带稳定原因码、`denial_id`、`evidence_ref`），并在 `DenialLedger` 追加一条留证记录，不得调用 provider、不得写调用记账。
- FR-3.5 拒绝留证字段：`denial_id`（`dnl_<32hex>`）、`at`、`reason`、`object`（被拒模型对象 `type/id/version`）、`requested_scope`（model/operation/project/task_id）、`basis`（依据对象 `type/id/version`、属性、规则）、`evidence_ref`（`evd_<32hex>`）、`worker_id`/`task_id`/`project`。
- FR-3.6 越权用例集 100% 拒绝（NFR-008 口径）：跨 project、跨 task、无授权模型、空权限、无模型权限、操作越权、范围缺失等逐条断言拒绝与留证齐备。

### 4.4 调用通道与凭据纪律（R4/R5 / NFR-008）

- FR-4.1 `ScopedCredential` 只在内存中持有短期凭据原文，`repr`/`str`/`to_dict()` 均脱敏为 `[REDACTED]`；`reveal()` 仅在活跃窗口返回，失效/消费后返回 `None`。
- FR-4.2 `CredentialProvider` 默认 TTL 300s，且不得大于调用窗口上限（传入更大 TTL 时截断至上限）；`validate` 校验一次性、未失效、未过期、worker/model/project/task 作用域一致，分别抛 `credential_reuse` / `credential_invalid` / `credential_expired` / `credential_worker_mismatch` / `credential_scope_denied`。
- FR-4.3 `ModelProvider.invoke(request, credential, timeout=None)` 为可替换协议；`MockModelProvider` 确定性返回结果与 token 入/出，不访问外部网络、不消耗预算。
- FR-4.4 调用前先发放并核验短期凭据；调用成功或失败后一律吊销凭据（清空原文并标记不可再用）。
- FR-4.5 provider 抛异常/超时映射为 `provider_error` / `provider_timeout`；异常消息与日志统一脱敏（凭据原文与 `cred_<32hex>` 形态均替换为 `[REDACTED]`），不得把凭据原文写入日志、异常、导出或 Worker 侧存储。
- FR-4.6 非法调用参数（空 prompt、非法 timeout 等）抛 `invalid_invocation`。

### 4.5 调用记账与导出（R6 / NFR-007）

- FR-5.1 每次 provider 调用（成功 `status=completed` 或失败 `status=failed`）写一条调用记账：`call_id`（`mcl_<32hex>`）、`at`、`status`、`model`、`provider`、`input_tokens`、`output_tokens`、`input_price`、`output_price`、`unit`、`cost`（按每千 token 单价计算）、`duration_ms`、`task_id`、`worker_id`、`project`、`evidence_ref`。
- FR-5.2 `CallLedger` 提供 `append / list_records / iter_records / get / count / export / from_export`；`export()` 返回 `{"schema_version": 1, "count": N, "records": [...]}`；导出往返记录逐字段相等。
- FR-5.3 `DenialLedger` 提供 `append / list_denials / get / count / export / from_export`；导出往返逐字段相等；坏导出载荷抛 `model_ledger_error`。
- FR-5.4 `ModelRegistry.export()` 返回 `{"schema_version": 1, "count": N, "records": [...调用记录...], "denials": [...拒绝记录...]}`，供 M5 成本台账消费。
- FR-5.5 归属 `task_id` 由调用方/任务上下文透传，本构件不反向依赖 `task` 模块；`task_id`/`project` 字段在记录中恒存在。

### 4.6 门面 API（R7）

- FR-6.1 `ModelRegistry.bootstrap(identity_registry=..., config_path=..., providers=..., credential_provider=..., now_fn=...)` 完成装配。
- FR-6.2 公开方法：`resolve_models(worker_id)`、`available_model_ids(worker_id)`、`invoke(worker_id, model_id, prompt, *, operation="invoke", project=None, task_id=None, timeout=None)`、`list_records()`、`iter_records()`、`get_record(call_id)`、`list_denials()`、`get_denial(denial_id)`、`export()`。
- FR-6.3 `invoke` 返回 `InvocationResult`：`result`、token 入/出、耗时、归属 task/worker/project、`call_id`、`evidence_ref` 等，与对应记账条目一致。

## 5. 非功能约束

- NFR-003：每条拒绝留证含对象 + 版本 + 证据指针，缺依据率 0。
- NFR-007：每次调用记录 token 入/出、模型、单价、耗时、归属 task/worker/project；连续 ≥20 条抽样字段无缺失。
- NFR-008：越权用例集 100% 拒绝；凭据仅调用窗口内短期有效，不落日志/异常/导出/Worker 存储。
- NFR-012：模型解析入口与 provider seam 可替换，为 M6 降级/切换预留。
- 零依赖：仅 Python 3.8+ 标准库，与既有 identity/soul/task 构件一致。

## 6. 验收标准与证据映射

| 验收项（todo/04） | 证据 |
|---|---|
| 合法调用链路返回结果 + token/耗时 + 归属记账 | `tests/test_model_invocation.py`：合法链路用例 + `scripts/model_demo.py` |
| 越权拒绝留证（对象、请求范围、依据、证据指针） | `tests/test_model_permission.py`：拒绝记录字段断言 + 演示拒绝记录 |
| 越权用例集 100% 拒绝 | `tests/test_model_permission.py`：参数化用例集逐条断言 |
| 记账字段齐全抽样 ≥20 条 | `tests/test_model_invocation.py`：连续 24 次调用逐字段校验 |
| 凭据零泄漏 | `tests/test_model_credentials.py`：日志/异常/导出/Worker 存储扫描 |
| 错误路径（未知模型、空 model/permission、非法权限、provider 异常/超时、目录损坏、导出往返） | `tests/test_model_invocation.py`、`tests/test_model_credentials.py` |
| 演示退出码 0 | `python3 scripts/model_demo.py` |
| 文档与 CI | `python3 scripts/check_docs.py` 退出码 0；`sh scripts/ci_check.sh` 六步全绿 |