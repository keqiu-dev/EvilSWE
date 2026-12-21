# Issue #32 任务拆解

| 属性 | 内容 |
|---|---|
| Issue | #32 |
| 上游 | [spec.md](./spec.md)、[plan.md](./plan.md) |
| 版本 | v1.0（2026-12-21） |

## 竖切片顺序（每片红→绿，一个原子提交）

| # | 切片 | 测试 seam | 红（失败测试） | 绿（最小实现） | 判据 |
|---|---|---|---|---|---|
| 1 | ADR-0009 转正 | `check_docs.py` 的 §9 五要素与索引一致性 | `python3 scripts/check_docs.py` 因 `accepted` 缺 `## 9. 决策` 失败 | `docs/adr/ADR-0009-*.md`（§4 结论 + §9 决策）、`docs/adr/README.md` 状态列/统计、SRS §17.2 与 README 表述 | 五要素齐备；索引与属性表一致 |
| 2 | 配置目录 + 记录模型 + 存储 | `GithubCatalog` / `validate_grant` / `validate_binding_record` / `validate_evidence` / `GithubStore` | `tests/test_github_binding.py`：写范围/超长 TTL 拒绝、checksum 校验、命名空间自持 | `github/{constants,errors,catalog,model,store}.py` + `config/github-gateway.json` | 配置单一真值；fail-closed；原子写 |
| 3 | 凭据窗口 + 权限核验（GH-001） | `authorize` / `check_repo_permission` | 授权指纹不落明文、无 `repo:read` 拒绝、未装配权限通道默认拒绝 | `github/{credential,permission}.py`、`manager.authorize` | 令牌不落库；默认拒绝 |
| 4 | 绑定/状态/解绑 | `bind` / `status` / `unbind` | 绑定登记与状态可查、过期凭据拒绝绑定、抢绑拒绝、重复绑定幂等、解绑后读取拒绝 | `manager.py`（绑定族） | GH-001 链路可达 |
| 5 | 内容读取 + 留证（GH-002） | `read_file` / `read_tree` / `_record_evidence` | 文件与文件树读取、留证并入项目记忆、游离 0、明文不落库、路径越界/截断拒绝 | `github/client.py`（替身 + 默认客户端）、`manager.py`（读取与留证） | NFR-006 / NFR-008 |
| 6 | 指定 commit 读取 + 抽样（GH-003） | `read_commit` / `sample_evidence` / `evidence_integrity` | 历史版本内容、简称 sha 解析、checksum 变异检测、游离计数、抽样 ≥20 条回查 | `manager.py`（版本读取/留证抽样） | M3 判据 ① 证据后半 |
| 7 | 演示 + CI + 文档 + 零改核 | 演示脚本 / `git diff` 基线 | `tests/test_github_no_kernel_change.py`（先红） | `scripts/github_demo.py`、`scripts/ci_check.sh` 第 15 步、README、`docs/issue-32/`、`organization/baseline.py` 白名单单点增列 `github` | 演示退出码 0；CI 15 步全绿 |

## 依赖

- 切片 3 依赖 2；4 依赖 3；5 依赖 4；6 依赖 5；7 依赖 1~6 全绿。
- 权限核验消费任务 04 的 `model/permission.py` 口径（形态解析 + 默认拒绝），
  留证消费任务 05 的同库原子写与任务 09 的项目层记忆，均只调用公共 API。
- 零改核白名单唯一例外：`organization/baseline.py` 的 `COMPONENT_DIRS` 增列 `github`。

## 交付与门禁

| 环节 | 命令 | 通过判据 |
|---|---|---|
| 全量单测 | `python3 -m unittest discover -s tests -p "test_*.py"` | `Ran N tests`（N>0）且结尾 `OK` |
| 新增网关单测 | `python3 -m unittest discover -s tests -p "test_github_*.py" -v` | 全部通过（含边界/错误路径/正反例） |
| 零改核 | `python3 -m unittest discover -s tests -p "test_github_no_kernel_change.py" -v` | 仅 `src/evilswe/github/` 新增 + 白名单单点增列 |
| 文档门禁 | `python3 scripts/check_docs.py` | 退出码 0 |
| 静态检查 | `python3 scripts/check_undefined_names.py` | 退出码 0 |
| 演示 | `python3 scripts/github_demo.py` | 退出码 0；绑定可查、指定 commit 读取留证、抽样 ≥20 条、越界与过期拒绝、令牌不落库 |
| CI | `sh scripts/ci_check.sh` | 15 步全绿，`CI 结果：PASS` |

## 范围守卫

- 不实现分支/PR/合并写操作（M7 任务 31）、Issue 事件接收（M8 任务 35）、需求分析（任务 13）。
- 不实现 ADR-0009 的完整动态分配机制（M6 任务 28），本任务只完成转正决策。
- 不修改 `src/evilswe/{identity,soul,task,model,persistence,recovery,organization,blackboard,memory,context,handover}`
  源码（唯一例外：`organization/baseline.py` 的 `COMPONENT_DIRS` 增列 `github`）；只调用公共 API 与常量。
- 不扩展 `evilswe-state.json` 既有命名空间语义；网关存储自持 `github_*` 命名空间 + 原子写。
- 不联网取数：测试/演示一律用注入的确定性替身；时间经注入时钟，同输入同输出。