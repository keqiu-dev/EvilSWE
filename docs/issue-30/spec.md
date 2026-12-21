# Issue #30 需求文档：成员交接构件

| 属性 | 内容 |
|---|---|
| Issue | #30 · 完成任务 [`todo/11-task11-member-handover.md`](../../todo/11-task11-member-handover.md) |
| 里程碑 | M2 · 出口判据 ④（成员离岗后新成员依据交接包 ≤10 min 接手） |
| 需求来源 | [SRS v1.0 §4.2](../srs-v1.0.md)（HR-008 人员变动时的工作交接）、§7.9（未参与前期设计者可依据任务文档接手）、§15 AC-04（[milestones.md §3](../milestones.md)） |
| 非功能依据 | NFR-002（换人不打断追溯链）、NFR-004（配置化不改核）、NFR-006（交接包整体版本绑定 + 已决事项零丢失）、NFR-010（≤10 min 接手） |
| 架构依据 | [ADR-0004](../adr/ADR-0004-memory-layering.md)（个人/组织记忆分层交接）、[ADR-0007](../adr/ADR-0007-department-lead.md)（部门负责人交接职责再绑定） |
| 前置依赖 | 任务 01 身份（Issue #8）、任务 03 任务与检查点（Issue #12/#16）、任务 07 组织（Issue #20）、任务 09 记忆（Issue #24）、任务 10 上下文（Issue #26），均已合入 `main` |
| 版本 | v1.0（2026-12-21） |

## 1. 目标

人员变动时把离岗成员的工作打包为可接手交接包，新成员凭交接包与任务文档在目标时限内
继续工作。成功标准 = 七类内容项齐备且整体绑定版本 + 已决事项零丢失 + 旧成员权限回收后
越权被拒 + 接手计时 ≤10 min 留证 + `python3 scripts/check_docs.py` 退出码 0 +
`sh scripts/ci_check.sh` 全绿（14 步）。

## 2. 工作项（做）

| 编号 | 工作项 | 出处 |
|---|---|---|
| R1 | `config/handover-model.json`：触发类型、七类内容项及必需性、流程状态机、进行中任务口径、契约产物类型、NFR-010 时限 | Spec Technical Approach、NFR-004 |
| R2 | `src/evilswe/handover/{constants,errors,catalog,model,store,manager,__init__}.py` | Spec Affected Modules |
| R3 | 交接包七类内容项：设计决定（结论 + 判断依据 + 版本绑定）、用户反馈、接口约定（契约文档版本）、进行中任务（含检查点位置）、个人记忆导出（含组织记忆引用）、上下文现状摘要、权限与待办移交清单 | todo/11 §工作范围 1 |
| R4 | 流程状态机：触发（退出/暂停/调岗）→ 打包 → 新成员身份绑定 → 权限移交（含组织成员/负责人再绑定与旧成员回收）→ 接手确认 | todo/11 §工作范围 2 |
| R5 | 已决事项零丢失校验：交接包与组织记忆/项目记录逐项比对，缺失清单 + 告警 + 标记不完整 | todo/11 §工作范围 3、NFR-006 |
| R6 | 交接计时：接手确认到首个有效工作项产出，按 NFR-010 ≤10 min 判定并留证；超时告警 | todo/11 §工作范围 4 |
| R7 | 交接包整体绑定 `git_sha` + `doc_version`，自持原子存储 + checksum 防半写 | NFR-006 |
| R8 | `tests/test_handover_*.py` 五类用例（包结构/流程/权限与越权/零丢失/计时） + 零改核用例 | Spec Acceptance Criteria |
| R9 | `scripts/handover_demo.py` 交接演练、`ci_check.sh` 第 14 步、README 索引、本目录文档 | todo/11「输出」 |

## 3. 不做（范围守卫）

- 不实现组织配置变更本体（任务 07 部门成员调整 API），本构件只消费其公共 API。
- 不实现上下文摘要生成本身（任务 10），只消费 `ContextManager.summarize` 产物。
- 不实现历史项目需求/架构重放（M8 任务 37）。

## 4. 验收标准

- [ ] 所有现有测试通过（`python3 -m unittest discover -s tests -p "test_*.py"`，`Ran N tests` 且 `OK`）。
- [ ] 新增交接用例覆盖包结构/流程/权限移交与越权拒绝/零丢失比对/计时；边界与错误路径覆盖（非法触发、缺段落、未打包即绑定、越序移交、时间倒流）。
- [ ] 演示脚本 `python3 scripts/handover_demo.py` 退出码 0，输出七类内容项、零丢失缺失 0、权限回收与越权拒绝、计时达标证据。
- [ ] 交接包整体绑定 `git_sha` + `doc_version`，checksum 校验半写/漂移。
- [ ] 既有微核源码零改动（唯一例外：`organization/baseline.py` 的 `COMPONENT_DIRS` 单点增列 `handover`）。
- [ ] `python3 scripts/check_docs.py` 退出码 0；`python3 scripts/check_undefined_names.py` 退出码 0；`sh scripts/ci_check.sh` 输出 `CI 结果：PASS`。