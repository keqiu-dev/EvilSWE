"""六态生命周期状态机：8 条合法迁移逐条覆盖 + 非法迁移与守卫拒绝原因码。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.identity.errors import (  # noqa: E402
    REASON_ACTIVE_TASKS_PRESENT,
    REASON_HANDOVER_PENDING,
    REASON_ILLEGAL_TRANSITION,
    REASON_INCOMPLETE_PROFILE,
    REASON_INVALID_WORKER_ID,
    REASON_PENDING_OPERATION,
    REASON_TERMINAL_STATE,
    REASON_WORKER_NOT_FOUND,
    IdentityError,
)
from evilswe.identity.lifecycle import (  # noqa: E402
    STATUS_CREATED,
    STATUS_EXITED,
    STATUS_PAUSED,
    STATUS_RECLAIMED,
    STATUS_RESUMED,
    STATUS_STARTED,
    STATUSES,
    TRANSITION_TABLE,
)


class StateMachineTestBase(unittest.TestCase):
    def setUp(self):
        self.registry = support.make_registry(self)

    def new_worker(self, **attrs):
        return self.registry.create(attributes=support.sample_attributes(**attrs))

    def drive(self, *targets):
        """把新 Worker 依次推进到目标状态，返回 worker_id。"""
        worker = self.new_worker()
        for target in targets:
            self.registry.transition(worker.worker_id, target)
        return worker.worker_id


class LegalTransitionTest(StateMachineTestBase):
    """验收标准 1：每条合法迁移都有测试。"""

    def test_six_states_declared(self):
        self.assertEqual(
            STATUSES,
            (
                STATUS_CREATED,
                STATUS_STARTED,
                STATUS_PAUSED,
                STATUS_RESUMED,
                STATUS_EXITED,
                STATUS_RECLAIMED,
            ),
        )
        self.assertEqual(len(TRANSITION_TABLE), 8)

    def test_created_to_started(self):
        worker = self.new_worker()
        entry = self.registry.transition(worker.worker_id, STATUS_STARTED)
        self.assertEqual((entry["from"], entry["to"]), (STATUS_CREATED, STATUS_STARTED))
        self.assertEqual(self.registry.get(worker.worker_id).status, STATUS_STARTED)

    def test_started_to_paused(self):
        wid = self.drive(STATUS_STARTED)
        entry = self.registry.transition(wid, STATUS_PAUSED)
        self.assertEqual((entry["from"], entry["to"]), (STATUS_STARTED, STATUS_PAUSED))

    def test_paused_to_resumed(self):
        wid = self.drive(STATUS_STARTED, STATUS_PAUSED)
        entry = self.registry.transition(wid, STATUS_RESUMED)
        self.assertEqual((entry["from"], entry["to"]), (STATUS_PAUSED, STATUS_RESUMED))

    def test_resumed_to_paused(self):
        wid = self.drive(STATUS_STARTED, STATUS_PAUSED, STATUS_RESUMED)
        entry = self.registry.transition(wid, STATUS_PAUSED)
        self.assertEqual((entry["from"], entry["to"]), (STATUS_RESUMED, STATUS_PAUSED))

    def test_started_to_exited(self):
        wid = self.drive(STATUS_STARTED)
        entry = self.registry.transition(wid, STATUS_EXITED)
        self.assertEqual((entry["from"], entry["to"]), (STATUS_STARTED, STATUS_EXITED))

    def test_resumed_to_exited(self):
        wid = self.drive(STATUS_STARTED, STATUS_PAUSED, STATUS_RESUMED)
        entry = self.registry.transition(wid, STATUS_EXITED)
        self.assertEqual((entry["from"], entry["to"]), (STATUS_RESUMED, STATUS_EXITED))

    def test_paused_to_exited(self):
        wid = self.drive(STATUS_STARTED, STATUS_PAUSED)
        entry = self.registry.transition(wid, STATUS_EXITED)
        self.assertEqual((entry["from"], entry["to"]), (STATUS_PAUSED, STATUS_EXITED))

    def test_exited_to_reclaimed(self):
        wid = self.drive(STATUS_STARTED, STATUS_EXITED)
        entry = self.registry.transition(wid, STATUS_RECLAIMED)
        self.assertEqual((entry["from"], entry["to"]), (STATUS_EXITED, STATUS_RECLAIMED))

    def test_full_path_created_to_reclaimed(self):
        """M1 出口判据 ① 身份部分：完整六态路径一次跑通。"""
        worker = self.new_worker()
        path = [STATUS_STARTED, STATUS_PAUSED, STATUS_RESUMED, STATUS_EXITED, STATUS_RECLAIMED]
        for target in path:
            self.registry.transition(worker.worker_id, target)
        profile = self.registry.get(worker.worker_id)
        self.assertEqual(profile.status, STATUS_RECLAIMED)
        self.assertEqual(
            [t["to"] for t in profile.transitions],
            [STATUS_CREATED] + path,
        )
        for entry in profile.transitions:
            self.assertEqual(set(entry), {"from", "to", "at", "actor", "reason"})


class IllegalTransitionTest(StateMachineTestBase):
    """验收标准 2：非法迁移被拒绝并记录原因码。"""

    def assert_rejected(self, wid, target, reason, current_status):
        with self.assertRaises(IdentityError) as ctx:
            self.registry.transition(wid, target)
        self.assertEqual(ctx.exception.reason, reason)
        # 拒绝不得改动已持久化状态
        self.assertEqual(self.registry.get(wid).status, current_status)

    def test_exited_to_started_rejected(self):
        wid = self.drive(STATUS_STARTED, STATUS_EXITED)
        self.assert_rejected(wid, STATUS_STARTED, REASON_ILLEGAL_TRANSITION, STATUS_EXITED)

    def test_created_to_paused_rejected(self):
        worker = self.new_worker()
        self.assert_rejected(
            worker.worker_id, STATUS_PAUSED, REASON_ILLEGAL_TRANSITION, STATUS_CREATED
        )

    def test_created_to_reclaimed_rejected(self):
        # 回收只能由退出态发起：这是非法迁移，不是「已处于终态」
        worker = self.new_worker()
        self.assert_rejected(
            worker.worker_id, STATUS_RECLAIMED, REASON_ILLEGAL_TRANSITION, STATUS_CREATED
        )

    def test_reclaimed_is_terminal(self):
        wid = self.drive(STATUS_STARTED, STATUS_EXITED, STATUS_RECLAIMED)
        for target in (STATUS_STARTED, STATUS_PAUSED, STATUS_RESUMED, STATUS_EXITED):
            self.assert_rejected(wid, target, REASON_TERMINAL_STATE, STATUS_RECLAIMED)

    def test_unknown_target_status_rejected(self):
        worker = self.new_worker()
        for bogus in ("bogus", "RUNNING", ""):
            self.assert_rejected(
                worker.worker_id, bogus, REASON_ILLEGAL_TRANSITION, STATUS_CREATED
            )

    def test_self_transition_rejected(self):
        worker = self.new_worker()
        self.assert_rejected(
            worker.worker_id, STATUS_CREATED, REASON_ILLEGAL_TRANSITION, STATUS_CREATED
        )


class GuardTest(StateMachineTestBase):
    """每条合法迁移的守卫条件：不满足时拒绝而非放行。"""

    def test_start_requires_complete_profile(self):
        # 模拟旧 schema 遗留档案：缺失 model 属性
        worker = self.new_worker()
        data = worker.to_dict()
        del data["attributes"]["model"]
        self.registry.store.save(data)

        with self.assertRaises(IdentityError) as ctx:
            self.registry.transition(worker.worker_id, STATUS_STARTED)
        self.assertEqual(ctx.exception.reason, REASON_INCOMPLETE_PROFILE)
        self.assertEqual(self.registry.get(worker.worker_id).status, STATUS_CREATED)

    def test_resume_guard_is_profile_readability_not_completeness(self):
        """`paused → resumed` 守卫是「档案可读」（FR-3.2 / plan §5.1），不是属性齐备。

        齐备性只由 `created → started` 强制：暂停后允许在档案仍可读的前提下恢复，
        即使某必填属性在磁盘上缺失，也不以 incomplete_profile 挡住恢复。
        """
        wid = self.drive(STATUS_STARTED, STATUS_PAUSED)
        data = self.registry.store.load(wid)
        self.assertIsNotNone(data)
        del data["attributes"]["capability"]
        self.registry.store.save(data)

        self.assertEqual(self.registry.can_transition(wid, STATUS_RESUMED), (True, ""))
        entry = self.registry.transition(wid, STATUS_RESUMED)
        self.assertEqual(entry["to"], STATUS_RESUMED)
        self.assertEqual(self.registry.get(wid).status, STATUS_RESUMED)

    def test_resume_of_missing_archive_returns_worker_not_found(self):
        """档案不可读（缺失）时恢复被拒绝，原因码为 `worker_not_found`。"""
        wid = self.drive(STATUS_STARTED, STATUS_PAUSED)
        os.remove(os.path.join(self.registry.store.base_dir, "%s.json" % wid))

        with self.assertRaises(IdentityError) as ctx:
            self.registry.transition(wid, STATUS_RESUMED)
        self.assertEqual(ctx.exception.reason, REASON_WORKER_NOT_FOUND)

    def test_pause_refused_while_operation_pending(self):
        wid = self.drive(STATUS_STARTED)
        self.registry.begin_operation(wid, "op-github-pr-create")
        with self.assertRaises(IdentityError) as ctx:
            self.registry.transition(wid, STATUS_PAUSED)
        self.assertEqual(ctx.exception.reason, REASON_PENDING_OPERATION)

        # 外部操作结算后可暂停
        self.registry.finish_operation(wid, "op-github-pr-create")
        self.registry.transition(wid, STATUS_PAUSED)
        self.assertEqual(self.registry.get(wid).status, STATUS_PAUSED)

    def test_pause_from_resumed_refused_while_operation_pending(self):
        """resumed → paused 这条边同样受 pending_operation 守卫约束。"""
        wid = self.drive(STATUS_STARTED, STATUS_PAUSED, STATUS_RESUMED)
        self.registry.begin_operation(wid, "op-model-call")
        with self.assertRaises(IdentityError) as ctx:
            self.registry.transition(wid, STATUS_PAUSED)
        self.assertEqual(ctx.exception.reason, REASON_PENDING_OPERATION)
        self.assertEqual(self.registry.get(wid).status, STATUS_RESUMED)

    def test_start_refused_for_ill_typed_required_attribute(self):
        """类型不符的必填属性不算齐备，不得通过启动守卫。"""
        worker = self.new_worker()
        data = worker.to_dict()
        data["attributes"]["capability"] = "python"  # 声明为 list，写成字符串
        self.registry.store.save(data)

        with self.assertRaises(IdentityError) as ctx:
            self.registry.transition(worker.worker_id, STATUS_STARTED)
        self.assertEqual(ctx.exception.reason, REASON_INCOMPLETE_PROFILE)

    def test_identity_attribute_not_object_rejected_on_read(self):
        """读回路径同样校验身份绑定，非对象 identity 不能绕过。"""
        worker = self.new_worker()
        data = worker.to_dict()
        data["attributes"]["identity"] = "wkr_someone_else"
        self.registry.store.save(data)

        with self.assertRaises(IdentityError) as ctx:
            self.registry.get(worker.worker_id)
        self.assertEqual(ctx.exception.reason, "invalid_attribute")

    def test_exit_refused_with_active_task(self):
        wid = self.drive(STATUS_STARTED)
        self.registry.append_experience(wid, task_id="T-1", status="in_progress")
        for target_from in (STATUS_STARTED,):
            with self.assertRaises(IdentityError) as ctx:
                self.registry.transition(wid, STATUS_EXITED)
            self.assertEqual(ctx.exception.reason, REASON_ACTIVE_TASKS_PRESENT)
            self.assertEqual(self.registry.get(wid).status, target_from)

    def test_exit_refused_from_paused_with_active_task(self):
        wid = self.drive(STATUS_STARTED, STATUS_PAUSED)
        self.registry.append_experience(wid, task_id="T-6", status="in_progress")
        with self.assertRaises(IdentityError) as ctx:
            self.registry.transition(wid, STATUS_EXITED)
        self.assertEqual(ctx.exception.reason, REASON_ACTIVE_TASKS_PRESENT)
        self.assertEqual(self.registry.get(wid).status, STATUS_PAUSED)

    def test_exit_refused_from_resumed_with_active_task(self):
        wid = self.drive(STATUS_STARTED, STATUS_PAUSED, STATUS_RESUMED)
        self.registry.append_experience(wid, task_id="T-7", status="in_progress")
        with self.assertRaises(IdentityError) as ctx:
            self.registry.transition(wid, STATUS_EXITED)
        self.assertEqual(ctx.exception.reason, REASON_ACTIVE_TASKS_PRESENT)
        self.assertEqual(self.registry.get(wid).status, STATUS_RESUMED)

    def test_exit_allowed_after_task_done(self):
        wid = self.drive(STATUS_STARTED)
        self.registry.append_experience(wid, task_id="T-1", status="in_progress")
        self.registry.set_task_status(wid, "T-1", "done")
        self.registry.transition(wid, STATUS_EXITED)
        self.assertEqual(self.registry.get(wid).status, STATUS_EXITED)

    def test_reclaim_refused_with_pending_handover(self):
        wid = self.drive(STATUS_STARTED)
        self.registry.append_experience(wid, task_id="T-2", status="in_progress")
        self.registry.set_task_status(wid, "T-2", "pending_handover")
        self.registry.transition(wid, STATUS_EXITED)

        with self.assertRaises(IdentityError) as ctx:
            self.registry.transition(wid, STATUS_RECLAIMED)
        self.assertEqual(ctx.exception.reason, REASON_HANDOVER_PENDING)
        self.assertEqual(self.registry.get(wid).status, STATUS_EXITED)

        # 交接完成后可回收
        self.registry.set_task_status(wid, "T-2", "done")
        self.registry.transition(wid, STATUS_RECLAIMED)
        self.assertEqual(self.registry.get(wid).status, STATUS_RECLAIMED)

    def test_unknown_worker_transition_rejected(self):
        with self.assertRaises(IdentityError) as ctx:
            self.registry.transition(
                "wkr_00000000000000000000000000000000", STATUS_STARTED
            )
        self.assertEqual(ctx.exception.reason, REASON_WORKER_NOT_FOUND)

    def test_malformed_worker_id_rejected(self):
        # 非合法形态的身份 ID 在存储层即被拒绝，避免路径拼接越界
        with self.assertRaises(IdentityError) as ctx:
            self.registry.get("../etc/passwd")
        self.assertEqual(ctx.exception.reason, REASON_INVALID_WORKER_ID)


if __name__ == "__main__":
    unittest.main()