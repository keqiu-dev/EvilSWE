# Issue #26 任务拆解

| 属性 | 内容 |
|---|---|
| Issue | #28（前序同任务 #26；任务拆解沿用 #26 结论） |
| 上游 | [spec.md](./spec.md)、[plan.md](./plan.md) |
| 版本 | v1.0（2026-12-19） |

## 竖切片顺序（每片红→绿，一个原子提交）

| # | 切片 | 测试 seam | 红（失败测试） | 绿（最小实现） | 判据 |
|---|---|---|---|---|---|
| 1 | 配置目录 + 模型 + 存储 | `ContextCatalog` / `validate_*` / `ContextSnapshotStore` | `tests/test_context_assembly.py`：配置结构校验（keep_decisions 关闭即拒、order 非法即拒、五段摘要齐备）、快照命名空间隔离与原子写 | `context/{constants,errors,catalog,model,store}.py` + `config/context-model.json` | 配置为单一真值；快照与 checkpoints 同库互不干扰 |
| 2 | 组装门面 | `ContextManager.assemble` | `tests/test_context_assembly.py`：四区块齐备、top-20 消费、事件流/决策带绑定 | `context/manager.py`（assemble 部分）、`context/__init__.py` | 组装含记忆 top-20、事件流、决策（结论+依据+绑定）、文档 |
| 3 | 决策硬保留 + 裁剪 | 裁剪路径 | `tests/test_context_decisions.py`：预算压力下决策 0 丢失、basis 与版本绑定齐备 | `manager.py`（裁剪部分） | 超预算先裁其他区块，决策条目全保留 |
| 4 | 快照 + 跨会话重建 | `snapshot/rebuild` | `tests/test_context_snapshot.py`：同库跨实例重建、checksum 失败回落、缺快照回落 reassemble | `manager.py`（快照部分） | 重建后关键决策与依据完整 |
| 5 | 过期识别 | `obsolete` 路径 | `tests/test_context_obsolete.py`：失效/被取代记忆、旧版本文档标记并排除 | `manager.py`（过期部分） | 默认上下文不含过期条目，obsolete 清单留痕 |
| 6 | 项目边界 | 拒绝路径 | `tests/test_context_boundary.py`：跨项目请求 100% 拒绝且无部分上下文/无快照 | `manager.py`（边界部分） | NFR-008 口径，拒绝留痕 |
| 7 | 摘要 + 演示 + CI + 文档 | `summarize` / 演示脚本 / `git diff` 基线 | `tests/test_context_summary.py`（五段齐备、确定性）、`tests/test_context_no_kernel_change.py`（先红） | `scripts/context_demo.py`、`scripts/check_undefined_names.py`、`ci_check.sh` 十三步、README、`docs/issue-26/`、`organization/baseline.py` 白名单单点增列 `context` | 摘要可读；演示退出码 0；CI 13 步全绿 |

## 依赖

- 切片 2 依赖切片 1；3~6 依赖 2；切片 7 依赖 1~6 全绿。
- 组装依赖任务 09（Issue #24）`MemoryManager.recall`、任务 08（Issue #22）
  `BlackboardManager.task_view/export_decisions`、任务 05（Issue #16）
  `ArtifactCatalog`/`JsonPersistenceStore`，均只调用公共 API。
- 零改核白名单唯一例外：`organization/baseline.py` 的 `COMPONENT_DIRS` 增列
  `context`（memory 构件落地审查修复 6d989f6 同口径）。

## 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 全量单测 | `python3 -m unittest discover -s tests -p "test_*.py"` | `Ran N tests`（N>0）且结尾 `OK` |
| 新增 context 单测 | `python3 -m unittest discover -s tests -p "test_context_*.py" -v` | 全部通过（含边界/错误路径/正反例） |
| 零改核 | `python3 -m unittest discover -s tests -p "test_*no_kernel_change.py" -v` | 仅 `src/evilswe/context/` 新增 + `organization/baseline.py` 白名单单点增列 |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| 静态检查 | `python3 scripts/check_undefined_names.py` | 退出码 0（零依赖 AST 未定义名 0 处） |
| 演示 | `python3 scripts/context_demo.py` | 退出码 0；输出两次会话组装→快照→重建比对（决策与依据完整）、过期排除、边界拒绝、摘要样例 |
| CI | `sh scripts/ci_check.sh` | 13 步全绿，`CI 结果：PASS` |

## 范围守卫

- 不实现记忆存储/召回本体（任务 09）、交接包完整流程（任务 11）、模型调用与窗口格式化（任务 04）。
- 不修改 `src/evilswe/{identity,soul,task,model,persistence,recovery,organization,blackboard,memory}`
  源码（唯一例外：`organization/baseline.py` 的 `COMPONENT_DIRS` 增列 `context`）；只调用公共 API 与常量。
- 不扩展 `evilswe-state.json` 既有命名空间语义；context 只追加 `context_snapshots` 命名空间。
- 摘要确定性：不调用模型、不依赖随机数/真实时钟（注入时钟），同输入同输出。
