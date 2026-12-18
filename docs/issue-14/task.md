# Issue #14 任务拆解

| 属性 | 内容 |
|---|---|
| Issue | #14 |
| 上游 | [spec.md](./spec.md)、[plan.md](./plan.md) |
| 版本 | v1.0（2026-12-18） |

## 竖切片顺序（每片一次红→绿，一个原子提交）

| # | 切片 | 测试 seam | 红（失败测试） | 绿（最小实现） | 判据 |
|---|---|---|---|---|---|
| 1 | 模型目录 + 权限规则 + 调用记账基础 | `ModelCatalog.load`、`parse_permissions`/`evaluate_permissions`、`CallLedger`/`DenialLedger` | `tests/test_model_invocation.py` + `tests/test_model_permission.py`：目录校验/扩展、合法调用与 NFR-007 字段、未知模型、空 model/permission、非法权限、越权用例 100% 拒绝、留证字段 | `model/{constants,errors,catalog,model,permission,ledger}.py` + `config/model-catalog.json` | 目录与权限规则稳定原因码；越权全部拒绝 |
| 2 | 短期凭据窗口 + provider 通道 + 门面串联 | `CredentialProvider`、`MockModelProvider`、`ModelRegistry` | `tests/test_model_credentials.py` + `tests/test_model_invocation.py`：TTL 上限、过期/跨 Worker/范围越界/复用拒绝、provider 异常/超时、凭据零泄漏、≥20 条抽样、导出往返 | `model/invoker.py`、`model/registry.py`、`model/__init__.py` | 合法链路可演示；凭据不落日志/异常/导出/存储；错误路径稳定 |
| 3 | 演示 + CI 第 6 步 + README + 文档对齐 | `scripts/model_demo.py`、`scripts/ci_check.sh` | —（演示脚本属证据链，随实现补齐） | `scripts/model_demo.py`（成功调用 + 越权拒绝）、`scripts/ci_check.sh` 第 6 步、`README.md`、`docs/issue-14/` | 演示退出码 0；CI 六步全绿；`check_docs.py` 退出 0 |

## 依赖

- 切片 1 无依赖（仅复用 `identity` 只读查询与 `identity.clock.utc_now`）。
- 切片 2 依赖切片 1（invoker/registry 串联目录、权限、账本、凭据）。
- 切片 3 依赖切片 1~2 全绿。

## 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 全量单测 | `python3 -m unittest discover -s tests -p "test_*.py"` | `Ran N tests` 且 `N>0`、结尾 `OK` |
| 新增单测 | `python3 -m unittest discover -s tests -p "test_model_*.py" -v` | 全部通过（含错误路径与凭据扫描） |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| 演示 | `python3 scripts/model_demo.py` | 退出码 0，输出成功调用 + 越权拒绝记录 |
| CI | `sh scripts/ci_check.sh` | 六步全绿，`CI 结果：PASS` |

## 范围守卫

- 不实现模型降级/切换（M6 任务 28/29）、成本台账汇总对账（M5 任务 26）、沙箱凭据管理（M5 任务 21）、真实外部 provider 调用。
- 不修改 `src/evilswe/identity/`、`src/evilswe/soul/`、`src/evilswe/task/` 与既有测试语义；仅新增 `src/evilswe/model/`、配置、测试、演示、文档与门禁接入。
- 不复制 NFR 数值到实现代码以外的文档，一律引用 [nfr-baseline.md](../nfr-baseline.md)。