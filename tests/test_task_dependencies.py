"""任务依赖就绪与环检测（切片 2）。

覆盖：B 依赖 A 时 A 完成前 claim 被拒 dependency_not_ready；A 完成后可认领；
依赖不存在；依赖环/自依赖检测；多依赖全部完成才就绪。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.task.constants import (  # noqa: E402
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_PENDING_CLAIM,
    STATUS_RUNNING,
)
from evilswe.task.errors import (  # noqa: E402
    REASON_DEPENDENCY_CYCLE,
    REASON_DEPENDENCY_NOT_FOUND,
    REASON_DEPENDENCY_NOT_READY,
    REASON_TASK_NOT_FOUND,
    TaskError,
)


class TaskDependencyTest(unittest.TestCase):
    def setUp(self):
        self.identity = support.make_registry(self)
        self.registry = support.make_task_registry(self, identity_registry=self.identity)
        self.worker_id = support.make_started_worker(self.identity)

    def published(self, title, dependencies=None, project="proj-1", priority=0):
        return support.make_published_task(
            self.registry,
            project=project,
            title=title,
            initiator="pm-1",
            dependencies=dependencies,
            priority=priority,
        )

    def assert_reason(self, reason, fn, *args, **kwargs):
        with self.assertRaises(TaskError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.reason, reason, str(ctx.exception))
        return ctx.exception

    def test_dependency_not_ready_until_predecessor_completed(self):
        task_a = self.published("A")
        task_b = self.published("B", dependencies=[task_a.task_id])
        # A 未完成：B 认领被拒 dependency_not_ready，状态与历史保持不变
        history_before = self.registry.history(task_b.task_id)
        self.assert_reason(
            REASON_DEPENDENCY_NOT_READY,
            self.registry.claim,
            task_b.task_id,
            self.worker_id,
        )
        still_b = self.registry.get(task_b.task_id)
        self.assertEqual(still_b.status, STATUS_PENDING_CLAIM)
        self.assertEqual(self.registry.history(task_b.task_id), history_before)
        # A 执行中仍不满足
        self.registry.claim(task_a.task_id, self.worker_id)
        self.assert_reason(
            REASON_DEPENDENCY_NOT_READY,
            self.registry.claim,
            task_b.task_id,
            self.worker_id,
        )
        # A 完成后 B 可认领
        self.registry.complete(task_a.task_id, worker_id=self.worker_id)
        claimed_b = self.registry.claim(task_b.task_id, self.worker_id)
        self.assertEqual(claimed_b.status, STATUS_RUNNING)
        self.assertEqual(self.registry.get(task_a.task_id).status, STATUS_COMPLETED)
        history_b = self.registry.history(task_b.task_id)
        self.assertEqual(history_b[-1]["to"], STATUS_RUNNING)
        self.assertEqual(history_b[-1]["worker_id"], self.worker_id)

    def test_dependency_on_failed_task_never_ready(self):
        task_a = self.published("A")
        task_b = self.published("B", dependencies=[task_a.task_id])
        self.registry.fail(task_a.task_id, reason="predecessor failed")
        self.assertEqual(self.registry.get(task_a.task_id).status, STATUS_FAILED)
        self.assert_reason(
            REASON_DEPENDENCY_NOT_READY,
            self.registry.claim,
            task_b.task_id,
            self.worker_id,
        )
        # 分派同样受依赖守卫约束
        self.assert_reason(
            REASON_DEPENDENCY_NOT_READY,
            self.registry.assign,
            task_b.task_id,
            self.worker_id,
        )

    def test_multiple_dependencies_must_all_complete(self):
        a = self.published("A")
        b = self.published("B")
        c = self.published("C", dependencies=[a.task_id, b.task_id])
        self.registry.claim(a.task_id, self.worker_id)
        self.registry.complete(a.task_id, worker_id=self.worker_id)
        self.assert_reason(
            REASON_DEPENDENCY_NOT_READY,
            self.registry.claim,
            c.task_id,
            self.worker_id,
        )
        self.registry.claim(b.task_id, self.worker_id)
        self.registry.complete(b.task_id, worker_id=self.worker_id)
        self.assertEqual(
            self.registry.claim(c.task_id, self.worker_id).status, STATUS_RUNNING
        )

    def test_create_with_unknown_dependency_rejected(self):
        unknown = "tsk_" + "9" * 32
        self.assert_reason(
            REASON_DEPENDENCY_NOT_FOUND,
            self.registry.create,
            title="坏依赖",
            project="proj-1",
            initiator="pm-1",
            dependencies=[unknown],
        )
        self.assertEqual(self.registry.list(), [])

    def test_add_dependency_detects_cycle(self):
        a = self.registry.create(title="A", project="proj-1", initiator="pm-1")
        b = self.registry.create(title="B", project="proj-1", initiator="pm-1")
        self.registry.add_dependency(a.task_id, b.task_id)
        self.assert_reason(
            REASON_DEPENDENCY_CYCLE,
            self.registry.add_dependency,
            b.task_id,
            a.task_id,
        )
        # 环未落库：依赖图保持无环
        self.assertEqual(self.registry.dependencies_of(b.task_id), [])
        self.assertEqual(self.registry.dependencies_of(a.task_id), [b.task_id])

    def test_three_node_cycle_detected(self):
        a = self.registry.create(title="A", project="p", initiator="u")
        b = self.registry.create(title="B", project="p", initiator="u")
        c = self.registry.create(title="C", project="p", initiator="u")
        self.registry.add_dependency(b.task_id, a.task_id)
        self.registry.add_dependency(c.task_id, b.task_id)
        self.assert_reason(
            REASON_DEPENDENCY_CYCLE,
            self.registry.add_dependency,
            a.task_id,
            c.task_id,
        )

    def test_self_dependency_via_add_rejected(self):
        a = self.registry.create(title="A", project="p", initiator="u")
        self.assert_reason(
            REASON_DEPENDENCY_CYCLE, self.registry.add_dependency, a.task_id, a.task_id
        )

    def test_add_dependency_unknown_ids(self):
        a = self.registry.create(title="A", project="p", initiator="u")
        unknown = "tsk_" + "8" * 32
        self.assert_reason(
            REASON_TASK_NOT_FOUND, self.registry.add_dependency, unknown, a.task_id
        )
        self.assert_reason(
            REASON_DEPENDENCY_NOT_FOUND, self.registry.add_dependency, a.task_id, unknown
        )


if __name__ == "__main__":
    unittest.main()