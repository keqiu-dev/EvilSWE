#!/usr/bin/env python3
"""组织配置化演示（Issue #20 / M2 出口判据 ①、ORG-001~007、NFR-004/006）。

不改任何微核代码，仅用配置 `config/organization-model.json` + organization 构件
公开 API 完成：部门/小组创建、调整、负责人指派、撤销、临时小组到期撤销，
并输出操作日志（操作者 + 版本 + 时间戳 + git sha）与 ≥10 并存的配置快照。

运行：`python3 scripts/organization_demo.py`（仓库根目录，退出码 0 即通过）。
"""

import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from evilswe.identity import IdentityRegistry  # noqa: E402
from evilswe.identity.catalog import AttributeCatalog  # noqa: E402
from evilswe.identity.store import JsonFileStore  # noqa: E402
from evilswe.organization import (  # noqa: E402
    ACTION_EXPIRE,
    KIND_DEPARTMENT,
    KIND_GROUP,
    OrganizationCatalog,
    OrganizationManager,
    OrganizationStore,
)
from evilswe.organization.baseline import (  # noqa: E402
    BaselineUnavailable,
    require_baseline_ref,
)

# 构件目录白名单：新增构件（organization / blackboard）的源码落位不算改核
ALLOWED_PREFIXES = ("src/evilswe/organization/", "src/evilswe/blackboard/")

SAMPLE_ATTRIBUTES = {
    "soul": {"ref": "soul://default/engineer", "version": 1},
    "department": "unassigned",
    "role": "engineer",
    "level": "P5",
    "capability": ["python"],
    "memory": {"namespace": "worker/org-demo"},
    "permission": ["repo:read"],
    "model": ["primary-model"],
}


class Clock:
    """可推进的注入时钟（演示临时小组到期，不依赖真实等待）。"""

    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, now):
        self.now = now


def make_identity(root, count):
    registry = IdentityRegistry(
        store=JsonFileStore(os.path.join(root, "identity")),
        catalog=AttributeCatalog.load(),
    )
    workers = []
    for index in range(count):
        profile = registry.create(
            attributes=dict(SAMPLE_ATTRIBUTES), label="组织演示 Worker %02d" % (index + 1)
        )
        workers.append(profile.worker_id)
    return registry, workers


def kernel_change_check():
    """检查既有微核源码相对基线的改动（NFR-004 证据）。

    基线与用例共用 `evilswe.organization.baseline`：origin 基线优先 + merge-base，
    取不到基线时抛 BaselineUnavailable（fail-closed），不静默返回 skipped。
    """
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
    # 构件目录白名单：新增构件（organization / blackboard）的源码落位不算改核
    kernel = [
        path
        for path in changed
        if not path.startswith(ALLOWED_PREFIXES)
    ]
    return "clean(base=%s)" % ref[:7] if not kernel else "dirty:%s" % ",".join(kernel)


def main():
    root = tempfile.mkdtemp(prefix="evilswe-org-demo-")
    clock = Clock("2026-12-19T09:00:00+00:00")
    identity, workers = make_identity(root, 12)
    manager = OrganizationManager(
        store=OrganizationStore(os.path.join(root, "organization")),
        catalog=OrganizationCatalog.load(),
        identity_registry=identity,
        clock=clock,
        git_sha=None,
    )
    catalog = manager.catalog

    print("== 1. 配置化创建初始部门（不改微核代码） ==")
    for index, spec in enumerate(catalog.initial_departments):
        member = workers[index]
        record = manager.create_department(
            spec["name"],
            spec["responsibilities"],
            object_id=spec["id"],
            decision_authority=spec.get("decision_authority", []),
            members=[member],
            lead_worker_id=member,
            member_limit=spec.get("member_limit", 8),
            actor="hr-agent",
            reason="初始组织配置（config/organization-model.json）",
        )
        print("  create %-24s %s v%d lead=%s" % (record["object_id"], record["name"], record["version"], record["lead_worker_id"]))

    print("== 2. 创建常设/临时工作小组 ==")
    group_workers = workers[7:]
    for index, spec in enumerate(catalog.sample_groups):
        member = group_workers[index % len(group_workers)]
        record = manager.create_group(
            spec["name"],
            spec["responsibilities"],
            object_id=spec["id"],
            parent_department=spec.get("parent_department"),
            decision_authority=spec.get("decision_authority", []),
            members=[member],
            lead_worker_id=member,
            member_limit=spec.get("member_limit", 8),
            expires_at=spec.get("expires_at"),
            actor="pm-agent",
            reason="项目需要组建工作小组",
        )
        print("  create %-24s %s expires_at=%s" % (record["object_id"], record["name"], record["expires_at"]))

    extra_groups = []
    for index in range(3):
        member = group_workers[(index + 2) % len(group_workers)]
        record = manager.create_group(
            "专项小组%d" % (index + 1),
            ["专项交付任务"],
            object_id="grp_special_%d" % (index + 1),
            parent_department="dept_software",
            members=[member],
            lead_worker_id=member,
            actor="pm-agent",
            reason="按项目需要组建临时小组",
        )
        extra_groups.append(record["object_id"])

    snapshot = manager.snapshot()
    print("  并存岗位/小组快照数量：%d" % len(snapshot))
    assert len(snapshot) >= 10, "并存部门/小组不足 10 个"
    for record in snapshot:
        print("    %-24s kind=%-10s status=%s lead=%s" % (record["object_id"], record["kind"], record["status"], record["lead_worker_id"]))

    print("== 3. 调整部门职责与负责人（权责转移留痕） ==")
    adjusted = manager.adjust(
        "dept_architecture",
        {"responsibilities": ["架构方案与 ADR 决策", "接口契约与一致性审查", "组织模型评审"]},
        actor="arch-agent",
        reason="增加组织模型评审职责",
    )
    print("  adjust %s v%d responsibilities=%d" % (adjusted["object_id"], adjusted["version"], len(adjusted["responsibilities"])))
    new_lead = workers[6]
    manager.adjust(
        "dept_pm",
        {"members": [workers[1], new_lead]},
        actor="hr-agent",
        reason="负责人轮换前纳入新成员",
    )
    promoted = manager.assign_lead(
        "dept_pm",
        new_lead,
        actor="owner",
        reason="负责人轮换（ADR-0007 固定指派 + 所有者确认）",
    )
    print("  assign_lead %s lead=%s history=%d" % (promoted["object_id"], promoted["lead_worker_id"], len(promoted["lead_history"])))

    print("== 4. 撤销工作小组 ==")
    revoked = manager.revoke(extra_groups[0], actor="owner", reason="专项任务完成后撤销")
    print("  revoke %s status=%s v%d" % (revoked["object_id"], revoked["status"], revoked["version"]))

    print("== 5. 临时小组到期撤销（ORG-007） ==")
    clock.advance("2027-01-01T00:00:00+00:00")
    expired = manager.purge_expired()
    print("  purge_expired -> %s" % [record["object_id"] for record in expired])
    assert any(entry["action"] == ACTION_EXPIRE for entry in manager.operation_log()), "缺少到期撤销事件"
    assert manager.get("grp_release")["status"] == "revoked", "到期临时小组未被撤销"

    print("== 6. 配置操作日志（操作者 + 版本 + 时间戳 + git sha，NFR-006） ==")
    for entry in manager.operation_log():
        print(
            "  "
            + json.dumps(
                {
                    "seq": entry["seq"],
                    "action": entry["action"],
                    "object_id": entry["object_id"],
                    "object_version": entry["object_version"],
                    "actor": entry["actor"],
                    "at": entry["at"],
                    "git_sha": entry["git_sha"],
                    "reason": entry["reason"],
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )

    print("== 7. 微核零改动校验（NFR-004） ==")
    status = kernel_change_check()
    print("  kernel_change_check: %s" % status)
    assert not status.startswith("dirty"), "NFR-004 违约：既有微核源码被改动"

    print("== 8. 成员身份同步证据（identity 公共 API） ==")
    for worker in workers[:3]:
        attrs = identity.get_attributes(worker, ["department", "role"])
        print("  %s department=%s role=%s" % (worker, attrs["department"], attrs["role"]))
    assert identity.get_attributes(workers[0], ["department"])["department"] == "人力资源部门"

    print("\n组织配置化演示 PASS：部门/小组创建·调整·撤销、负责人指派、临时小组到期撤销全部经配置 + API 完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())