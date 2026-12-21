#!/usr/bin/env python3
"""自然语言需求分析演示（Issue #34 / 任务 13 / M3 出口判据 ② / RE-002~RE-008）。

不改任何微核代码，仅用 `config/requirements-analysis.json` + 既有构件公共 API 完成：

1. 一句话自然语言输入 → 明确需求提取（RE-002）与功能/非功能分类（RE-006）；
2. 潜在需求推测并标记待验证假设，附推测依据与待验证项（RE-003）；
3. 歧义 / 冲突 / 遗漏识别（RE-004），经黑板用户对话通道发起业务场景澄清提问（RE-005），
   用户答复后条目转澄清态；
4. 验收条件与验收示例成对产出（RE-008）；
5. 结构化需求文档：追溯 ID 齐备、游离条目 0、版本号与版本历史（NFR-002 / NFR-006）；
6. 用户反馈产出修订输入（RE-007 输入侧，执行归任务 14）；
7. 微核零改动校验（NFR-004）。

运行：`python3 scripts/requirements_demo.py`（仓库根目录，退出码 0 即通过）。
"""

import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from evilswe.blackboard import (  # noqa: E402
    BlackboardCatalog,
    BlackboardManager,
    BlackboardStore,
)
from evilswe.organization.baseline import (  # noqa: E402
    BaselineUnavailable,
    is_component_path,
    require_baseline_ref,
)
from evilswe.requirements import (  # noqa: E402
    CATEGORY_NON_FUNCTIONAL,
    ISSUE_CLARIFIED,
    NFR_POLICY_TARGET_PROJECT,
    REVISION_STATUS_PENDING_VERSIONING,
    REVISION_TARGET,
    STATUS_HYPOTHESIS,
    RequirementsCatalog,
    RequirementsManager,
    RequirementsStore,
)

REQUEST = (
    "我们希望系统支持用户注册和登录，登录失败要显示失败原因；"
    "登录响应时间不超过 2 秒，界面要友好；"
    "系统必须支持自动同步，禁止自动同步。"
)
USER = "owner"
SPACE_ID = "space_dept_requirements"
CLOCK = "2026-12-21T09:00:00+00:00"


def kernel_change_check():
    ref = require_baseline_ref(ROOT)
    if ref is None:
        return "unverified(no git metadata)"
    result = subprocess.run(
        ["git", "diff", "--name-only", ref, "--", "src/evilswe"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        raise BaselineUnavailable("git diff 基线 %s 失败" % ref)
    changed = [
        line.strip()
        for line in result.stdout.decode("utf-8", "replace").splitlines()
        if line.strip()
    ]
    kernel = [path for path in changed if not is_component_path(path)]
    return "clean(base=%s)" % ref[:7] if not kernel else "dirty:%s" % ",".join(kernel)


def build_manager(base_dir):
    blackboard = BlackboardManager(
        BlackboardStore(os.path.join(base_dir, "blackboard")),
        BlackboardCatalog.load(),
        clock=lambda: CLOCK,
    )
    blackboard.create_space(
        space_id=SPACE_ID,
        space_kind="department",
        name="需求分析部门",
        members=["user:" + USER, "wrk_" + "a" * 32],
        decision_authority=["需求澄清确认"],
    )
    manager = RequirementsManager(
        RequirementsStore(base_dir),
        catalog=RequirementsCatalog.load(),
        blackboard=blackboard,
        space_id=SPACE_ID,
        user=USER,
        clock=lambda: CLOCK,
    )
    return manager, blackboard


def run():
    print("== 1. 装配（规则目录 + 需求构件存储 + 黑板对话通道） ==")
    base_dir = tempfile.mkdtemp(prefix="evilswe-requirements-demo-")
    manager, blackboard = build_manager(base_dir)
    print("  存储目录：%s" % base_dir)

    print("\n== 2. 一句话自然语言输入 → 结构化需求文档（RE-002/RE-006） ==")
    print("  输入：%s" % REQUEST)
    document = manager.analyze(REQUEST)
    print("  文档：%s 版本 %s" % (document["document_id"], document["version"]))
    for item in document["items"]:
        label = item["nfr_name"] or "功能需求"
        quantified = "（阈值：%s）" % item["quantified"] if item["quantified"] else ""
        print("  %s [%s] %s%s" % (item["trace_id"], label, item["text"], quantified))
    classification = document["classification"]
    assert classification["functional"] >= 1 and classification["non_functional"] >= 1
    assert document["nfr_policy"] == NFR_POLICY_TARGET_PROJECT
    assert all(
        item["quantified"] and item["quantified"] in REQUEST
        for item in document["items"]
        if item["category"] == CATEGORY_NON_FUNCTIONAL and item["quantified"]
    ), "非功能阈值必须来自用户原文"
    print(
        "  分类：功能 %d 条 / 非功能 %d 条（类目 %s）"
        % (classification["functional"], classification["non_functional"], classification["nfr_codes"])
    )

    print("\n== 3. 潜在需求推测 → 待验证假设（RE-003 / NFR-003） ==")
    for assumption in document["assumptions"]:
        print("  %s %s" % (assumption["trace_id"], assumption["requirement"]))
        print("    推测依据：%s" % assumption["basis"])
        print("    待验证项：%s" % assumption["verify_by"])
        assert assumption["status"] == STATUS_HYPOTHESIS
        assert assumption["basis"].strip() and assumption["verify_by"].strip()
    assert document["assumptions"], "本次输入应触发潜在需求推测"

    print("\n== 4. 歧义 / 冲突 / 遗漏识别 + 业务场景澄清提问（RE-004 / RE-005） ==")
    kinds = {}
    for issue in document["issues"]:
        kinds[issue["kind"]] = kinds.get(issue["kind"], 0) + 1
        print("  %s [%s] %s ← %s" % (issue["trace_id"], issue["kind"], issue["subject"], issue["basis"]))
    for kind in ("ambiguity", "conflict", "gap"):
        assert kinds.get(kind), "缺少澄清项类别：%s" % kind
    dialogue = manager.open_dialogue(document["document_id"])
    print(
        "  黑板提问：asked=%d answered=%d pending=%d（空间 %s）"
        % (
            dialogue["summary"]["asked"],
            dialogue["summary"]["answered"],
            dialogue["summary"]["pending"],
            dialogue["space_id"],
        )
    )
    assert dialogue["summary"]["asked"] == len(document["issues"])
    chat = blackboard.chat_view(SPACE_ID)
    assert any("需求澄清" in row["text"] for row in chat), "澄清提问未落黑板"
    issue_id = dialogue["questions"][0]["issue_id"]
    answered = manager.answer(document["document_id"], issue_id, "以 1 秒为响应上限")
    print("  用户答复 %s → 状态 %s" % (issue_id, answered["issue"]["status"]))
    assert answered["issue"]["status"] == ISSUE_CLARIFIED
    print("  对话留痕：answered=%d" % answered["dialogue"]["summary"]["answered"])

    print("\n== 5. 验收条件与验收示例成对产出（RE-008） ==")
    acceptance = manager.get_document(document["document_id"])["acceptance"]
    assert acceptance["pair_count"] == len(acceptance["criteria"]) == len(acceptance["examples"])
    for criterion, example in zip(acceptance["criteria"], acceptance["examples"]):
        assert example["criterion_id"] == criterion["trace_id"]
        print("  %s → 需求 %s；可测：%s" % (criterion["trace_id"], criterion["requirement_ref"], criterion["measurable"]))
        print("    条件：Given %s，When %s，Then %s" % (criterion["given"], criterion["when"], criterion["then"]))
        print("    示例（%s）：输入 %s；期望 %s" % (example["kind"], example["input"], example["expected_output"]))

    print("\n== 6. 追溯完整性与版本登记（NFR-002 / NFR-006） ==")
    traceability = manager.verify_traceability(document["document_id"])
    print("  游离条目：%d" % traceability["orphan_count"])
    assert traceability["orphan_count"] == 0
    versioned = manager.get_document(document["document_id"])
    print("  版本：%s，版本历史 %d 条" % (versioned["version"], len(versioned["version_history"])))
    assert versioned["version_history"]

    print("\n== 7. 用户反馈 → 修订输入（RE-007 输入侧，执行归任务 14） ==")
    revision = manager.build_revision_input(
        document["document_id"], "登录流程希望支持短信验证码"
    )
    print(
        "  修订输入：%s（基线 %s → %s；影响条目 %s）"
        % (
            revision["revision_id"],
            revision["base_version"],
            revision["target"],
            revision["affected_requirement_ids"],
        )
    )
    assert revision["target"] == REVISION_TARGET
    assert revision["status"] == REVISION_STATUS_PENDING_VERSIONING
    assert revision["base_version"] == versioned["version"], "修订输入不得改动文档版本"

    print("\n== 8. 文档渲染抽样（供任务 14 版本管理的结构化对象） ==")
    markdown = manager.render_markdown(document["document_id"])
    for line in markdown.splitlines()[:8]:
        print("  %s" % line)
    assert "验收条件与验收示例" in markdown and "需求文档版本" in markdown

    print("\n== 9. 零改核证据（NFR-004） ==")
    status = kernel_change_check()
    print("  kernel_change_check: %s" % status)
    assert not status.startswith("dirty"), "NFR-004 违约：既有微核源码被改动"

    print(
        "\n需求分析演示 PASS：一句话输入产出需求文档与验收条件、假设带依据、"
        "歧义/冲突/遗漏经业务场景提问澄清、分类完整、验收条件与示例成对、游离条目 0。"
    )
    return 0


if __name__ == "__main__":
    sys.exit(run())