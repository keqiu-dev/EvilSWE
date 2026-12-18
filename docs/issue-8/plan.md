# Issue #8 方案设计：Worker 身份与生命周期管理

| 属性 | 内容 |
|---|---|
| Issue | #8 |
| 上游需求 | [spec.md](./spec.md) |
| 架构依据 | [ADR-0001](../adr/ADR-0001-microkernel-boundary.md)、[ADR-0002](../adr/ADR-0002-worker-runtime-model.md) |
| 版本 | v1.0（2026-12-15） |

## 1. 实现基线（任务 02~06 沿用）

任务 01 §待决事项要求由本任务落定实现基线，后续任务在同一基线上叠加，避免各任务各起一套。

### 1.1 语言与运行时

**选择：Python 3.8+，仅使用标准库。**

理由：

1. 仓库既有的唯一可执行构件 `scripts/check_docs.py` 是零依赖 Python（README「结构校验」明确 `Python 3.8+`），继续用 Python 使微核与文档门禁共用同一运行时，CI 只需一套工具链。
2. M1 要求「最小可演示内核」，标准库即可覆盖身份存储（`json` + `os.replace` 原子写）、状态机、单测（`unittest`）、演示脚本，无第三方依赖 → 构建可重复、无供应链风险、CI 冷启动秒级。
3. 被否决方案：TypeScript/Node（需 npm 工具链与 `node_modules`，与既有 Python 门禁形成双运行时）；Go/Rust（单二进制部署更优，但 M1 窗口内实现成本高，且 ADR-0001 已判定实现成本为交付约束）。

### 1.2 目录结构

```
.
├── config/
│   └── identity-attributes.json   # 属性目录（NFR-004 扩展点）
├── src/
│   └── evilswe/
│       ├── __init__.py
│       └── identity/
│           ├── __init__.py
│           ├── catalog.py         # AttributeCatalog：加载/校验属性目录
│           ├── clock.py           # utc_now：统一 UTC-ISO8601 时间源（测试可替换点）
│           ├── constants.py       # 共享常量：状态/任务状态/原因码外置的基础常量（避免循环导入）
│           ├── model.py           # WorkerIdentity：十项属性 + 唯一标识
│           ├── store.py           # JsonFileStore：持久化引擎
│           ├── lifecycle.py       # LifecycleMachine：六态状态机 + 守卫 + 原因码
│           ├── errors.py          # 领域异常 + 原因码常量
│           └── registry.py        # IdentityRegistry：门面（创建/查询/修改/迁移）
├── scripts/
│   ├── check_docs.py              # 既有文档门禁（不改）
│   └── identity_restart_demo.py   # 跨实例重启读回演示（M1 判据 ① 证据）
├── tests/
│   ├── test_attribute_catalog.py
│   ├── test_identity_model.py
│   ├── test_lifecycle_state_machine.py
│   ├── test_identity_registry.py
│   ├── test_restart_recovery.py
│   └── test_nfr_invariants.py
└── ci/github-actions-ci.yml       # Actions 工作流模板（调用 ci_check.sh）
```

分层理由：`model`（数据结构）/ `store`（持久化）/ `lifecycle`（状态规则）/ `catalog`（配置）/ `registry`（门面）各自单一职责，任一可被任务 03~06 直接复用或替换 —— 任务 05 的检查点只依赖 `store`，任务 02 的 SOUL 版本只依赖 `identity.soul` 挂接位，任务 04 的权限核验只依赖档案 `permission` 属性，均不需要改动状态机。

### 1.3 持久化引擎

**选择：进程内 JSON 文件存储 + 原子替换（临时文件 + `os.replace`）。**

- 落盘路径默认 `<root>/.evilswe/identity/<worker_id>.json`，可由 `JsonFileStore(base_dir)` 注入，测试用临时目录。
- 写路径：`json.dump` 到同目录 `*.tmp` → `os.replace` 原子替换 → 天然满足 NFR-006「不产生游离记录」。
- 档案清单由目录派生：`store.list_worker_ids()` 扫描 `<base_dir>/wkr_*.json`，**不维护 `index.json` 之类额外索引文件**（理由见 §4：两处写没有事务边界，索引写失败会留下「索引漏登记的档案」；目录派生与磁盘事实始终一致）。
- 被否决方案：SQLite（引入 schema 迁移负担，且 ADR-0002 要求身份与实例解耦、单机单租户容量下无并发写压力）；独立服务（ADR-0001 已否决多进程微服务形态）。
- 与任务 05 的接口：`store.save(profile)` / `store.load(worker_id)` 是检查点可复用的唯一入口，检查点只需在同一 `base_dir` 追加文件。

## 2. 身份模型设计

`WorkerIdentity` 为单一记录（一个 Worker 一份 JSON）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `worker_id` | str | 唯一标识，创建时生成，不可变（FR-1.1） |
| `schema_version` | int | 档案 schema 版本，本版本为 1 |
| `status` | str | 生命周期状态（六态之一） |
| `created_at` / `updated_at` | str (ISO-8601 UTC) | 档案时间戳 |
| `attributes` | dict | 十项属性 + `extension` 扩展承载体（FR-1.3，仅承载未在目录声明的额外键） |
| `transitions` | list | 状态迁移审计（`from`/`to`/`at`/`actor`/`reason`） |
| `attribute_changes` | list | 属性变更审计（`at`/`actor`/`reason`/`changes[]`） |
| `pending_operations` | list | 未完成的外部操作标识，是「暂停」守卫的数据源 |

十项属性名与 SRS §4.2 表逐字对应：`identity`、`soul`、`department`、`role`、`level`、`capability`、`memory`、`permission`、`model`、`experience`。

- `capability` / `permission` / `model` 为列表型（专业能力多项、权限多条、模型资源多档）。
- `experience` 为结构化索引（见 §3），不是自由文本。
- `identity` 属性自身承载「持久化唯一身份」的语义标签（如 `{"label": "架构师-A", "worker_id": "..."}`），与顶层 `worker_id` 保持一致性校验 —— 防止档案被错误挂载到其它身份。
- 除顶层 `worker_id`、`created_at` 与 `identity` 属性（目录内 `mutable=false`）外，其余属性可变（可变性一律以属性目录声明为准，NFR-004）。

### 2.1 唯一标识生成

`worker_id` = `wkr_` + `uuid4().hex`（无外部依赖、单机内碰撞概率可忽略、不暴露生成时间与序号，避免身份可枚举）。不采用自增序号：跨实例持久化后序号需额外协调，且对多项目复用不友好。

## 3. Experience 挂接设计（R4）

```json
"experience": {
  "task_index": [
    {
      "task_id": "T-0001",
      "status": "in_progress",
      "bound_at": "2026-12-15T00:00:00+00:00",
      "artifact_refs": [{"git_sha": "<40hex>", "doc_version": "v1.0"}]
    }
  ]
}
```

- 只定义索引条目与状态枚举（`in_progress` / `done` / `pending_handover`），明细字段（工作量、评价、经验提炼）由任务 03 扩展，本任务不预设。
- 状态机守卫直接读索引：`started → exited` 要求无 `in_progress`；`exited → reclaimed` 要求无 `pending_handover`。
- `artifact_refs` 承载 NFR-006 的 `git sha + 文档版本` 绑定位。

## 4. 存储 schema

单个档案文件（`<base_dir>/<worker_id>.json`）：

```json
{
  "schema_version": 1,
  "worker_id": "wkr_...",
  "status": "created",
  "created_at": "2026-12-15T00:00:00+00:00",
  "updated_at": "2026-12-15T00:00:00+00:00",
  "attributes": {
    "identity": {"worker_id": "wkr_...", "label": "..."},
    "soul": {"ref": "soul://default/engineer", "version": 1},
    "department": "software",
    "role": "engineer",
    "level": "P5",
    "capability": ["python", "code-review"],
    "memory": {"namespace": "worker/<worker_id>"},
    "permission": ["repo:read", "repo:write"],
    "model": ["primary-model", "fallback-model"],
    "experience": {"task_index": []},
    "extension": {}
  },
  "transitions": [
    {"from": null, "to": "created", "at": "...", "actor": "kernel", "reason": "created"}
  ]
}
```

`extension`（FR-1.3 扩展承载体）：

- 只在写入扩展键时出现（上例为显式写入空桶的形态）；缺省不占位，未扩展的档案形态仍是十项基线属性；
- 同名键**不覆盖**十项基线属性（`extension.identity` 不会顶替档案的 `identity` 属性）；
- 未在目录声明的**顶层**键仍按 `invalid_attribute` 拒绝——扩展键必须走这一桶，避免拼写错误被静默收留；
- 更新走 `update_attributes({"extension": {...}})`，按 `attribute_changes` 审计（可变更，不受 `mutable` 目录约束）。

档案清单由目录派生（扫描 `wkr_*.json`），不维护额外索引文件：档案写与索引写是两次写、没有事务边界，索引一旦写失败就会留下「索引漏登记的档案」这类游离记录，目录派生没有这个失效面。

读回路径（`WorkerIdentity.from_dict`）对目录已声明、档案中缺失的**非必填**属性补目录默认值（FR-2.2：配置新增属性后旧档案仍可读，补齐结果随下一次落盘固化）；**必填**属性缺失不补齐，仍由 `created → started` 守卫以 `incomplete_profile` 拒绝。

## 5. 状态机设计

### 5.1 状态与迁移表

| from | to | 守卫 | 守卫失败原因码 |
|---|---|---|---|
| `created` | `started` | 十项属性必填项齐备 | `incomplete_profile` |
| `started` | `paused` | 无未完成外部操作 | `pending_operation` |
| `paused` | `resumed` | 档案可读 | `worker_not_found` |
| `resumed` | `paused` | 同 `started → paused` | `pending_operation` |
| `started` | `exited` | 无 `in_progress` 任务 | `active_tasks_present` |
| `resumed` | `exited` | 同上 | `active_tasks_present` |
| `paused` | `exited` | 同上 | `active_tasks_present` |
| `exited` | `reclaimed` | 无 `pending_handover` 任务 | `handover_pending` |

非法组合（不在表内）→ `illegal_transition`；源状态为 `reclaimed` → `terminal_state`。

`paused → resumed` 的「档案可读」守卫（FR-3.2）分两段实现：注册表读取路径先保证档案存在且可解析（缺失 → `worker_not_found`，解析失败 → `store_error`），状态机再校验读回的档案可辨识（唯一标识与属性表可用，否则 `worker_not_found`）。该守卫**不**校验属性齐备——齐备性只在 `created → started` 强制，因此「暂停后某必填属性缺失」不阻挡恢复。

### 5.2 原因码清单

`illegal_transition`、`terminal_state`、`incomplete_profile`、`pending_operation`、`active_tasks_present`、`handover_pending`、`immutable_attribute`、`worker_not_found`、`duplicate_worker`、`invalid_attribute`、`invalid_worker_id`、`catalog_invalid`、`store_error`。

原因码是稳定字符串（NFR-009 可观测性：阻塞态必带原因码），以常量形式导出，调用方与测试按常量引用，不匹配文案。

迁移失败时 `IdentityError.details` 固定用 `source` / `target` 两个键承载 from / to 状态（`from` 是 Python 关键字、不可作关键字参数名，故取同义键），即 spec FR-3.4「`from`/`to` 状态在错误中可读」的落地口径；守卫类错误另附 `missing` / `operations` / `tasks` 证据字段。

## 6. 属性目录配置（NFR-004）

`config/identity-attributes.json`：

```json
{
  "schema_version": 1,
  "attributes": [
    {"name": "identity", "type": "object", "required": true, "mutable": false, "default": null, "description": "持久化的唯一身份"},
    {"name": "soul", "type": "object", "required": true, "mutable": true, "default": null, "description": "岗位职责、工作原则、专业定位和行为边界"},
    ...
    {"name": "experience", "type": "object", "required": true, "mutable": true, "default": {"task_index": []}, "description": "历史任务、工作表现与经验"}
  ]
}
```

`type` ∈ `string` / `integer` / `number` / `boolean` / `list` / `object`。加载即校验（名称非空、类型合法、无重名、必填项有声明）。新增属性 = 追加一条声明；`extension` 承载未在目录中声明的额外键，兼容旧档案——它是扩展承载体（object，非基线属性、不参与必填校验），承载配置化新增属性的主路径仍是「向目录追加声明」。

## 7. 不变量与失败模式

| 不变量 | 违反时 |
|---|---|
| 十项基线属性必存在（配置可加不可删） | 目录加载失败 `catalog_invalid` |
| `attributes.identity.worker_id` 与顶层 `worker_id` 一致 | 读取档案时拒绝 `invalid_attribute` |
| `status` 必为六态之一 | 读取档案时拒绝 `invalid_attribute` |
| 档案写盘原子性 | 写失败抛出 `StoreError`，不产生半写文件 |

## 8. 测试 seam

测试 seam = `IdentityRegistry` 公开方法（`create`、`get`、`get_attributes`、`update_attributes`、`transition`、`append_experience`、`load`）。不测私有实现细节；`JsonFileStore` 的原子写通过「真实临时目录 + 新建 store 实例」间接验证（等价于实例重启）。状态机守卫通过构造带/不带任务索引的档案在 seam 上验证，不直接调用私有守卫函数。

## 9. 验证

- 单测：`python3 -m unittest discover -s tests -p "test_*.py"`
- 文档门禁：`python3 scripts/check_docs.py`（退出码 0）
- 演示：`python3 scripts/identity_restart_demo.py`（跨进程重启读回十项属性 + uptime 连续性）
- CI：`sh scripts/ci_check.sh` 串起以上三步（单测步骤断言实际跑到用例数，`Ran 0 tests` 判未执行）；`.github/workflows/` 下的工作流需 `workflow` scope 才能推送，故以 `ci/github-actions-ci.yml` 模板交付，由维护者落地后调用同一脚本。