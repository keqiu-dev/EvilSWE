# Issue #30 任务拆解

| 属性 | 内容 |
|---|---|
| Issue | #30 |
| 上游 | [spec.md](./spec.md)、[plan.md](./plan.md) |
| 版本 | v1.0（2026-12-21） |

## 竖切片顺序（每片红→绿，一个原子提交）

| # | 切片 | 测试 seam | 红（失败测试） | 绿（最小实现） | 判据 |
|---|---|---|---|---|---|
| 1 | 配置目录 + 模型 + 存储 | `HandoverCatalog` / `validate_package` / `HandoverStore` | `tests/test_handover_package.py`：七段声明完整、非法配置 fail-closed、checksum 防篡改、缺绑定拒绝 | `handover/{constants,errors,catalog,model,store}.py` + `config/handover-model.json` | 配置为单一真值；原子写；checksum 复核 |
| 2 | 触发 + 多源打包 + 零丢失 | `trigger/pack/check_zero_loss` | `tests/test_handover_package.py`（七段内容/绑定/缺失标记）、`tests/test_handover_zero_loss.py`（打包后新增已决事项被发现） | `handover/manager.py`（触发/采集/打包/比对）、`__init__.py` | 七类内容项齐备；缺失清单准确；缺失即 incomplete |
| 3 | 流程状态机 + 身份绑定 | `bind` / 迁移守卫 | `tests/test_handover_workflow.py`：完整链路、越序拒绝、不完整拒绝绑定、不可接手身份拒绝 | `manager.py`（状态机/绑定） | 逐状态可达；非法迁移 fail-closed |
| 4 | 权限移交与越权 | `transfer` / `authorize` | `tests/test_handover_permission.py`：新成员获权、旧成员回收、组织/负责人再绑定、已撤销对象不参与移交、未装配身份注册表 fail-closed、越权拒绝 | `manager.py`（移交/授权） | AC-04 越权用例；职责再绑定留痕 |
| 5 | 接手确认 + 计时 | `confirm` / `record_first_item` | `tests/test_handover_timing.py`：≤10 min 达标、超时告警、时间倒流拒绝 | `manager.py`（确认/计时） | NFR-010 计时留证 |
| 6 | 演示 + CI + 文档 + 零改核 | 演示脚本 / `git diff` 基线 | `tests/test_handover_no_kernel_change.py`（先红） | `scripts/handover_demo.py`、`scripts/ci_check.sh` 第 14 步、README、`docs/issue-30/`、`organization/baseline.py` 白名单单点增列 `handover` | 演示退出码 0；CI 14 步全绿 |

## 依赖

- 切片 2 依赖 1；3~5 依赖 2；切片 6 依赖 1~5 全绿。
- 采集依赖任务 01 `IdentityRegistry`、任务 03/05 `TaskRegistry`/`CheckpointManager`、
  任务 07 `OrganizationManager`、任务 08 黑板、任务 09 `MemoryManager`、任务 10
  `ContextManager` 与 `ArtifactCatalog`，均只调用公共 API。
- 零改核白名单唯一例外：`organization/baseline.py` 的 `COMPONENT_DIRS` 增列 `handover`。

## 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 全量单测 | `python3 -m unittest discover -s tests -p "test_*.py"` | `Ran N tests`（N>0）且结尾 `OK` |
| 新增交接单测 | `python3 -m unittest discover -s tests -p "test_handover_*.py" -v` | 全部通过（含边界/错误路径/正反例） |
| 零改核 | `python3 -m unittest discover -s tests -p "test_handover_no_kernel_change.py" -v` | 仅 `src/evilswe/handover/` 新增 + 白名单单点增列 |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| 静态检查 | `python3 scripts/check_undefined_names.py` | 退出码 0 |
| 演示 | `python3 scripts/handover_demo.py` | 退出码 0；七段齐备、零丢失 0、越权拒绝、计时达标 |
| CI | `sh scripts/ci_check.sh` | 14 步全绿，`CI 结果：PASS` |

## 范围守卫

- 不实现组织配置变更本体（任务 07）、上下文摘要生成本身（任务 10）、历史项目重放（M8 任务 37）。
- 不修改 `src/evilswe/{identity,soul,task,model,persistence,recovery,organization,blackboard,memory,context}`
  源码（唯一例外：`organization/baseline.py` 的 `COMPONENT_DIRS` 增列 `handover`）；只调用公共 API 与常量。
- 不扩展 `evilswe-state.json` 既有命名空间语义；交接存储自持目录 + 原子写。
- 计时不依赖真实时钟（注入时钟），同输入同输出。