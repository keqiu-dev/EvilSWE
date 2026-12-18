# Issue #10 方案设计：SOUL 表达与版本演进

| 属性 | 内容 |
|---|---|
| Issue | #10 |
| 上游需求 | [spec.md](./spec.md) |
| 架构依据 | [ADR-0003](../adr/ADR-0003-soul-representation.md)（accepted 方案 A）、[ADR-0001](../adr/ADR-0001-microkernel-boundary.md) |
| 实现基线 | [issue-8 plan.md §1](../issue-8/plan.md)（Python 3.8+ 标准库、src 分层、JSON 原子写，本任务整体沿用不另立） |
| 版本 | v1.0（2026-12-18） |

## 1. 构件定位与依赖方向

```
config/soul-fields.json ──> soul.catalog（字段目录）
soul.catalog ──> soul.model（SoulDocument 校验）
soul.model ──> soul.store（版本链原子写）
soul.store ──> soul.registry（安装/加载/修订/热更新门面）
soul.registry ──> identity.registry（运行时注入引用，仅调用其公开 API 同步指针）
```

- soul 构件单向依赖 `identity.clock`（时间源）与 `identity.registry` 的**运行时引用**（构造注入、鸭子类型），不静态 import `evilswe.identity.registry` 类型，identity 模块亦不 import soul 构件 → 无循环导入；身份门面（`IdentityRegistry.get_soul_reference`）只读档案指针，不感知 soul 构件存在。
- 装配关系由调用方（demo / 测试 / 后续微核装配）建立：先 `IdentityRegistry.bootstrap`，再 `SoulRegistry.bootstrap(root, identity_registry=...)`。

## 2. 目录结构

```
.
├── config/
│   ├── identity-attributes.json   # 既有：属性目录（soul 属性挂接点，不改字段声明）
│   └── soul-fields.json           # 新增：SOUL 头部字段目录（八要素，NFR-004 扩展点）
├── src/evilswe/soul/
│   ├── __init__.py                # 包导出
│   ├── constants.py               # 共享常量：引用前缀 / 原因码外置基础常量
│   ├── errors.py                  # SoulError / CatalogError / StoreError + 原因码
│   ├── catalog.py                 # SoulFieldCatalog：加载/校验字段目录（基线八字段）
│   ├── model.py                   # SoulDocument：头部 + 正文 + 版本/修订元数据
│   ├── store.py                   # SoulFileStore：版本链追加式原子写存储
│   └── registry.py                # SoulRegistry：install/load_current/revise/history/reload_if_newer
├── scripts/soul_demo.py           # M1 判据 ① SOUL 部分 + M2 判据 ⑤ 构件级演示
├── tests/test_soul_{load,revision,history,hot_reload,errors}.py
└── docs/issue-10/                 # 本三份文档
```

## 3. 数据与存储设计

### 3.1 config/soul-fields.json（八要素 → 字段 key）

| §4.3 要素 | 字段 key | ADR-0003 七类映射 |
|---|---|---|
| 我是谁 | `who_am_i` | 身份 |
| 专业能力 | `professional_capabilities` | 能力 |
| 工作职责 | `job_responsibilities` | （增补，覆盖 §4.3 全集） |
| 负责成果 | `accountable_outcomes` | 负责成果 |
| 工作规范 | `work_standards` | 规范 |
| 完成判断 | `completion_criteria` | 完成判定 |
| 求助对象 | `help_channels` | 求助路径 |
| 需他人/用户参与决策的事项 | `escalation_items` | 升级事项 |

每条声明含 `name` / `type` / `required` / `description`（类型集合与 identity 目录同口径：string/integer/number/boolean/list/object），配置 `schema_version` 须等于受支持版本（当前 1），基线八字段不可删除且必须声明为 `required: true`，新增字段只需追加（NFR-004 ≤1 人日）。

### 3.2 SoulDocument 结构

```json
{
  "schema_version": 1,
  "worker_id": "wkr_<32hex>",
  "ref": "soul://wkr_<32hex>",
  "version": 1,
  "header": { "<八要素字段 key>": "<按目录声明类型>" },
  "body": "<自然语言正文>",
  "git_sha": "<40hex 或显式提供>",
  "revision_reason": "<修订原因>",
  "revision_by": "<修订人>",
  "created_at": "<UTC ISO-8601>"
}
```

- 头部未声明字段拒绝（`invalid_soul_field`）；必填字段缺失/类型不符拒绝（`invalid_soul_field`）。
- `schema_version` 必须等于当前受支持版本（1），未知/非整数拒绝（`invalid_soul_document`）。
- `version` 为正整数；`git_sha`/`revision_reason`/`revision_by` 为非空字符串。

### 3.3 存储布局与防覆盖（NFR-006）

- 版本链目录：`<root>/.evilswe/soul/<worker_id>/v<version>.json`，一版本一文件，追加式。
- 写路径使用同目录唯一临时文件（full write + fsync）落盘，失败清理临时文件；独占防覆盖用 `os.link(tmp, path)` 原子 no-clobber（目标已存在原子失败），避免「先检查存在再 os.replace」的并发覆盖窗口。
- **防覆盖**：写目标版本文件已存在（或并发竞态被链接原子拒绝）→ `anonymous_overwrite` 拒绝（append-only，永不复写历史）；修订缺 reason/by → `missing_revision_meta` 拒绝。
- 版本清单由目录派生（`v(\d+).json` 正则），不维护索引文件（与 identity「目录派生」同理由：索引与版本文件是两次写、无事务边界）。
- 损坏存储（非法 JSON / 非对象 / worker_id 不匹配）→ `store_error` / `soul_ref_mismatch` 报错带定位。

### 3.4 git sha 解析顺序（每版本必绑定，FR-2.2）

`explicit 参数` → 环境变量 `EVILSWE_GIT_SHA` → `git rev-parse --verify HEAD`（仓库根，只读操作）→ 全部失败则修订拒绝（`missing_git_sha`）。测试与演示传显式值保证确定性；CI 环境天然有 git。

## 4. 身份挂接与指针同步

- install：生成 `ref = soul://<worker_id>`、version=1 落版本链后，经 identity registry `update_attributes` 把档案 `soul` 写为 `{ref, version}`。
- revise：新版本文件追加成功后同步指针到新版本号；指针同步抛错时版本文件已在链上，下次 `load_current` 按链尾自愈指针（FR-4.2 失败语义）。
- load_current：档案指针 version ≤ 链尾 → 解析该版本（指针落后直接用链尾最新）；指针 version > 链尾 → `soul_version_not_found`（报错不猜测）；无指针 → 回落链尾。
- `IdentityRegistry.get_soul_reference(worker_id)`：身份读取 API 返回当前 SOUL 版本引用（读档案 `soul` 属性，缺失返回 None）。
- `identity/model.py` 增强：`soul` 属性若为对象则校验结构自洽（`ref` 非空字符串、`version` 正整数），create 与 from_dict 双路径生效；既有样例 `{"ref": "soul://default/engineer", "version": 1}` 自洽不受影响。

## 5. 热更新（NFR-005）

- SoulRegistry 持有 `kernel_pid` / `kernel_started_at` / 单调时钟起点（对齐 IdentityRegistry 的 NFR-005 证据口径）。
- `load_current` 每次调用都按指针 + 链尾重新解析（无进程内长缓存）→ 任务步间隙调用即热加载；`reload_if_newer(worker_id, since_version)` 语义化封装（仅当链尾 > since_version 时返回新版本，否则 None）。
- 演示（`scripts/soul_demo.py`）：工作步循环 N 步，步间隙热加载；第 2 步后外部修订 → v2；循环继续、pid/started_at 不变、uptime 单调连续、任务状态记录连续 → M2 判据 ⑤ 构件级证据。

## 6. 关键决策

| 决策 | 选项 | 选择 | 理由 |
|---|---|---|---|
| 版本链粒度 | 单链文件追加 / 每版本一文件 | 每版本一文件 | 原子写天然按文件；历史版本只读不改，「防覆盖」退化为「禁止写已存在路径」最简；损坏面收敛到单版本 |
| 指针归属 | soul 构件自管 / 身份档案承载 | 身份档案 `soul` 属性 | 任务 01 接口契约已定型 `{ref, version}`；身份读取 API 天然可返回引用，无需二次查询 |
| 依赖方向 | identity import soul / soul 持 identity 运行时引用 | 后者 | 避免 identity→soul→identity 循环导入；identity 保持不感知 soul 构件，可独立演进（任务 03~05 只换装配不改身份门面） |
| 修订语义 | 全量替换 / 增量合并 | 增量合并 | 未提供的头部字段/正文沿用当前版本，符合「随岗位职责变化局部修订」的实际形态，且新旧版本字段完整性校验一致 |

## 7. 测试策略（seam）

- 全部在 `SoulRegistry` / `IdentityRegistry` 公开 API 上断言，不触碰私有实现（对齐 tests/support.py 既有约定）。
- 四类用例与文件一一对应：`test_soul_load.py`（目录配置化 + 安装 + 启动加载 + 指针回落 + 身份 API）、`test_soul_revision.py`（修订 + 负向：匿名覆盖 / 缺元数据 / 缺 git sha / 重复安装）、`test_soul_history.py`（版本链升序 + 追溯元数据 + 损坏存储 + 目录派生）、`test_soul_hot_reload.py`（步间隙热加载 + uptime/pid 连续 + 任务不中断）、`test_soul_errors.py`（公共导出 + 存储错误路径/并发防覆盖 + schema_version/基线必填校验）。
- 测试风格沿用 unittest（pytest 可直接收集，`python3 -m pytest -q` 与 CI 的 `unittest discover` 同一套用例）。
- 临时目录隔离：`tests/support.py` 扩展 `make_soul_registry` / `sample_header`。

## 8. 风险与对策

| 风险 | 对策 |
|---|---|
| 八要素与 ADR 七类映射歧义 | 配置 description 显式标注映射（§3.1 表），spec/plan 落定口径，不再引用歧义 |
| 身份模块回归 | model 只增强 soul 结构自洽校验（既有样例自洽）；全量回归 `python3 -m pytest -q`（既有 90 项） |
| 热加载并发 | 单机单租户无并发写压力（nfr-baseline §1 容量前提）；读取按「指针+链尾」快照解析，无长缓存一致性窗口 |
| 文档门禁死链 | 新增文档相对链接全部指向既有文件；提交前 `python3 scripts/check_docs.py` |
