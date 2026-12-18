"""调度容量上限、排队、背压事件与不抢占语义（切片 2）。

覆盖：单项目第 9 个并行任务排队 + snapshot 背压可见；平台第 33 个任务对象
overflow 排队 + 背压事件 + total 口径（含排队 ≤32，不静默丢弃）；优先级+FIFO
提升且不打断运行中任务。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.task.constants import (  # noqa: E402
    BACKPRESSURE_PLATFORM_LIMIT,
    BACKPRESSURE_PROJECT_LIMIT,
    MAX_PLATFORM_OBJECTS,
    MAX_PROJECT_RUNNING,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_PAUSED,
    STATUS_PENDING_CLAIM,
    STATUS_RUNNING,
)
from evilswe.task.errors import (  # noqa: E402
    REASON_ILLEGAL_TRANSITION,
    REASON_PLATFORM_CAPACITY,
    REASON_PROJECT_CAPACITY,
    TaskError,
)
from evilswe.task.registry import TaskRegistry  # noqa: E402
from evilswe.task.scheduler import TaskScheduler  # noqa: E402
from evilswe.task.store import InMemoryTaskStore  # noqa: E402


class SchedulerTestBase(unittest.TestCase):
    def setUp(self):
        self.identity = support.make_registry(self)
        self.registry = support.make_task_registry(self, identity_registry=self.identity)
        self.workers = [
            support.make_started_worker(self.identity, label="Worker-%d" % i)
            for i in range(1, 10)
        ]

    def published(self, title, project="proj-1", priority=0):
        return support.make_published_task(
            self.registry,
            project=project,
            title=title,
            initiator="pm-1",
            priority=priority,
        )

    def start(self, task, worker_index=0):
        return self.registry.claim(
            task.task_id, self.workers[worker_index % len(self.workers)]
        )


class SnapshotShapeTest(SchedulerTestBase):
    def test_snapshot_has_queued_running_total_and_platform(self):
        snapshot = self.registry.snapshot()
        for key in (
            "queued",
            "running",
            "total",
            "paused",
            "blocked",
            "overflow",
            "capacity",
            "projects",
            "platform",
            "backpressure_events",
            "backpressure_count",
        ):
            self.assertIn(key, snapshot)
        self.assertEqual(snapshot["capacity"], MAX_PLATFORM_OBJECTS)
        self.assertEqual(snapshot["total"], 0)
        for key in ("queued", "running", "total", "overflow", "capacity"):
            self.assertIn(key, snapshot["platform"])

    def test_total_counts_queued_not_only_running(self):
        """total 口径含排队对象：8 running + 4 pending_claim = 12。"""
        for i in range(12):
            self.published("T%d" % i)
        tasks = self.registry.list(status=STATUS_PENDING_CLAIM)
        for i, task in enumerate(tasks[:8]):
            self.start(task, i)
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 8)
        self.assertEqual(snap["queued"], 4)
        self.assertEqual(snap["total"], 12)
        self.assertEqual(snap["total"], snap["queued"] + snap["running"])
        self.assertLessEqual(snap["total"], MAX_PLATFORM_OBJECTS)
        self.assertEqual(snap["projects"]["proj-1"]["total"], 12)
        self.assertEqual(snap["projects"]["proj-1"]["queued"], 4)


class ProjectCapacityTest(SchedulerTestBase):
    def test_concurrency_limit_constants(self):
        self.assertEqual(MAX_PROJECT_RUNNING, 8)
        self.assertEqual(MAX_PLATFORM_OBJECTS, 32)

    def test_ninth_parallel_task_queues_with_visible_backpressure(self):
        tasks = [self.published("P%d" % i, project="proj-1") for i in range(9)]
        for i in range(8):
            claimed = self.start(tasks[i], i)
            self.assertEqual(claimed.status, STATUS_RUNNING)
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 8)
        self.assertEqual(snap["queued"], 1)
        self.assertEqual(snap["total"], 9)
        self.assertEqual(snap["overflow"], 0)

        # 第 9 个并行认领：不报错，进入排队（保持 pending_claim）+ 背压事件可见
        ninth = self.start(tasks[8], 8)
        self.assertEqual(ninth.status, STATUS_PENDING_CLAIM)
        self.assertEqual(ninth.assignee, self.workers[8])
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 8)
        self.assertEqual(snap["queued"], 1)
        self.assertEqual(snap["total"], 9)
        self.assertGreaterEqual(snap["backpressure_count"], 1)
        project_events = [
            e
            for e in snap["backpressure_events"]
            if e["scope"] == "project" and e["reason"] == BACKPRESSURE_PROJECT_LIMIT
        ]
        self.assertTrue(project_events)
        self.assertEqual(project_events[-1]["task_id"], tasks[8].task_id)
        self.assertEqual(project_events[-1]["project"], "proj-1")
        # 不静默丢弃：任务可查、仍在列表中
        self.assertEqual(self.registry.get(tasks[8].task_id).status, STATUS_PENDING_CLAIM)
        self.assertEqual(len(self.registry.list(project="proj-1")), 9)

    def test_release_promotes_queued_task_fifo(self):
        tasks = [self.published("P%d" % i, project="proj-1") for i in range(9)]
        for i in range(8):
            self.start(tasks[i], i)
        ninth = self.start(tasks[8], 8)
        self.assertEqual(ninth.status, STATUS_PENDING_CLAIM)

        # 完成一个运行中任务 → 第 9 个自动提升为 running
        done = self.registry.complete(tasks[0].task_id, worker_id=self.workers[0])
        self.assertEqual(done.status, STATUS_COMPLETED)
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 8)
        self.assertEqual(snap["queued"], 0)
        self.assertEqual(snap["total"], 8)
        promoted = self.registry.get(tasks[8].task_id)
        self.assertEqual(promoted.status, STATUS_RUNNING)
        entry = self.registry.history(tasks[8].task_id)[-1]
        self.assertEqual((entry["from"], entry["to"]), (STATUS_PENDING_CLAIM, STATUS_RUNNING))
        self.assertEqual(entry["reason"], "capacity_released")

    def test_no_preemption_and_priority_order(self):
        running = [self.published("R%d" % i, project="proj-1") for i in range(8)]
        for i, task in enumerate(running):
            self.assertEqual(self.start(task, i).status, STATUS_RUNNING)

        low = self.published("low", project="proj-1", priority=0)
        high_first = self.published("high-1", project="proj-1", priority=5)
        high_second = self.published("high-2", project="proj-1", priority=5)
        for worker_index, task in enumerate(
            (low, high_first, high_second), start=0
        ):
            self.assertEqual(self.start(task, worker_index).status, STATUS_PENDING_CLAIM)

        # 不抢占：运行中的 8 个任务状态不变
        for task in running:
            self.assertEqual(self.registry.get(task.task_id).status, STATUS_RUNNING)

        # 释放一个槽 → 先提升优先级高且先排队的 high_first
        self.registry.complete(running[0].task_id, worker_id=self.workers[0])
        self.assertEqual(self.registry.get(high_first.task_id).status, STATUS_RUNNING)
        self.assertEqual(self.registry.get(high_second.task_id).status, STATUS_PENDING_CLAIM)
        self.assertEqual(self.registry.get(low.task_id).status, STATUS_PENDING_CLAIM)

        # 再释放一个 → 同为优先级 5 的 high_second（FIFO）
        self.registry.complete(running[1].task_id, worker_id=self.workers[1])
        self.assertEqual(self.registry.get(high_second.task_id).status, STATUS_RUNNING)
        self.assertEqual(self.registry.get(low.task_id).status, STATUS_PENDING_CLAIM)

        # 再释放一个 → 低优先级 low
        self.registry.complete(running[2].task_id, worker_id=self.workers[2])
        self.assertEqual(self.registry.get(low.task_id).status, STATUS_RUNNING)

    def test_fail_running_task_releases_slot_and_promotes(self):
        tasks = [self.published("P%d" % i, project="proj-1") for i in range(9)]
        for i in range(8):
            self.start(tasks[i], i)
        self.start(tasks[8], 8)
        self.registry.fail(tasks[0].task_id, reason="failure")
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 8)
        self.assertEqual(snap["total"], 8)
        self.assertEqual(self.registry.get(tasks[8].task_id).status, STATUS_RUNNING)


class PromotionDependencyGuardTest(SchedulerTestBase):
    """审查意见：提升排队任务前必须复验依赖就绪，失败不得把账本与状态分叉。"""

    def test_queued_task_with_unready_dependency_stays_queued_on_release(self):
        tasks = [self.published("P%d" % i, project="proj-1") for i in range(9)]
        for i in range(8):
            self.start(tasks[i], i)
        ninth = self.start(tasks[8], 8)
        self.assertEqual(ninth.status, STATUS_PENDING_CLAIM)

        # 依赖任务在另一项目且未完成：排队任务追加依赖（pending_claim 允许）
        dep = self.published("dep", project="proj-2")
        self.registry.add_dependency(ninth.task_id, dep.task_id)

        # 释放槽位：complete 必须成功，不能因提升未就绪任务抛 dependency_not_ready
        done = self.registry.complete(tasks[0].task_id, worker_id=self.workers[0])
        self.assertEqual(done.status, STATUS_COMPLETED)
        self.assertEqual(self.registry.get(tasks[0].task_id).status, STATUS_COMPLETED)
        # 未就绪的排队任务保持 pending_claim，账本与任务状态一致
        self.assertEqual(self.registry.get(ninth.task_id).status, STATUS_PENDING_CLAIM)
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 7)
        self.assertEqual(snap["queued"], 2)  # ninth + dep
        self.assertEqual(snap["total"], 9)
        self.assertEqual(snap["projects"]["proj-1"]["running"], 7)
        self.assertEqual(snap["projects"]["proj-1"]["queued"], 1)

        # 依赖完成后，下一次容量事件可正常提升
        self.registry.claim(dep.task_id, self.workers[0])
        self.registry.complete(dep.task_id, worker_id=self.workers[0])
        promoted = self.registry.get(ninth.task_id)
        self.assertEqual(promoted.status, STATUS_RUNNING)
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 8)
        self.assertEqual(snap["queued"], 0)
        self.assertEqual(snap["total"], 8)

    def test_release_skips_unready_task_and_promotes_next_ready(self):
        tasks = [self.published("P%d" % i, project="proj-1") for i in range(9)]
        for i in range(8):
            self.start(tasks[i], i)
        ninth = self.start(tasks[8], 8)
        dep = self.published("dep", project="proj-2")
        self.registry.add_dependency(ninth.task_id, dep.task_id)
        # 后续排队任务无依赖，应跳过未就绪的第九个被提升
        tenth = self.published("P9", project="proj-1")
        self.assertEqual(self.start(tenth, 0).status, STATUS_PENDING_CLAIM)

        done = self.registry.complete(tasks[0].task_id, worker_id=self.workers[0])
        self.assertEqual(done.status, STATUS_COMPLETED)
        self.assertEqual(self.registry.get(ninth.task_id).status, STATUS_PENDING_CLAIM)
        self.assertEqual(self.registry.get(tenth.task_id).status, STATUS_RUNNING)
        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 8)
        self.assertEqual(snap["queued"], 2)  # ninth + dep
        self.assertEqual(snap["total"], 10)


class PlatformCapacityTest(SchedulerTestBase):
    def fill_platform_objects(self):
        """4 个项目 × 8 个 = 32 个已准入活动任务对象（含排队）。"""
        made = []
        for project_index in range(4):
            project = "proj-%d" % project_index
            for i in range(8):
                made.append(self.published("%s-T%d" % (project, i), project=project))
        return made

    def test_thirty_third_task_object_queues_with_backpressure_event(self):
        first_32 = self.fill_platform_objects()
        self.assertEqual(len(first_32), 32)
        snap = self.registry.snapshot()
        self.assertEqual(snap["queued"], 32)
        self.assertEqual(snap["running"], 0)
        self.assertEqual(snap["total"], 32)
        self.assertEqual(snap["overflow"], 0)

        # 第 33 个任务对象：不静默丢弃，保持 pending_claim 进入 overflow 背压队列
        thirty_third = support.make_published_task(
            self.registry,
            project="proj-overflow",
            title="T33",
            initiator="pm-1",
        )
        self.assertEqual(thirty_third.status, STATUS_PENDING_CLAIM)
        self.assertEqual(self.registry.get(thirty_third.task_id).status, STATUS_PENDING_CLAIM)
        self.assertEqual(len(self.registry.list()), 33)

        snap = self.registry.snapshot()
        self.assertEqual(snap["running"], 0)
        self.assertEqual(snap["queued"], 32)
        self.assertEqual(snap["total"], 32)
        self.assertEqual(snap["overflow"], 1)
        self.assertIn(thirty_third.task_id, snap["overflow_task_ids"])
        self.assertLessEqual(snap["total"], MAX_PLATFORM_OBJECTS)
        platform_events = [
            e
            for e in snap["backpressure_events"]
            if e["scope"] == "platform" and e["reason"] == BACKPRESSURE_PLATFORM_LIMIT
        ]
        self.assertTrue(platform_events)
        self.assertEqual(platform_events[-1]["task_id"], thirty_third.task_id)
        self.assertEqual(platform_events[-1]["project"], "proj-overflow")

    def test_overflow_task_promoted_when_platform_slot_frees(self):
        made = self.fill_platform_objects()
        overflow_task = support.make_published_task(
            self.registry, project="proj-overflow", title="T33", initiator="pm-1"
        )
        # 第 33 个认领请求：仍排队（overflow + run_requested），task 保持 pending_claim
        queued = self.start(overflow_task, 0)
        self.assertEqual(queued.status, STATUS_PENDING_CLAIM)
        snap = self.registry.snapshot()
        self.assertEqual(snap["overflow"], 1)
        self.assertEqual(snap["total"], 32)

        # 释放一个平台对象（fail 一个待认领任务）→ overflow 对象获准入并提升运行
        self.registry.fail(made[0].task_id, reason="released")
        snap = self.registry.snapshot()
        self.assertEqual(snap["overflow"], 0)
        self.assertEqual(snap["running"], 1)
        self.assertEqual(snap["total"], 32)
        self.assertEqual(self.registry.get(overflow_task.task_id).status, STATUS_RUNNING)
        self.assertEqual(
            self.registry.snapshot()["projects"]["proj-overflow"]["running"], 1
        )

    def test_overflow_platform_respects_per_project_running_cap(self):
        made = self.fill_platform_objects()
        # proj-0 已有 8 个待认领，先认领 8 个使其运行到位
        by_project = {}
        for task in made:
            by_project.setdefault(task.project, []).append(task)
        for i, task in enumerate(by_project["proj-0"]):
            self.start(task, i)
        overflow_task = support.make_published_task(
            self.registry, project="proj-0", title="T33-proj0", initiator="pm-1"
        )
        self.start(overflow_task, 8)
        self.assertEqual(self.registry.get(overflow_task.task_id).status, STATUS_PENDING_CLAIM)
        # 释放 proj-1 的一个平台对象：overflow 任务获准入了但 proj-0 已满，仍排队
        self.registry.fail(by_project["proj-1"][0].task_id, reason="released")
        snap = self.registry.snapshot()
        self.assertEqual(snap["overflow"], 0)
        self.assertEqual(snap["running"], 8)
        self.assertEqual(self.registry.get(overflow_task.task_id).status, STATUS_PENDING_CLAIM)
        # 释放 proj-0 的运行中任务 → 第 33 个提升运行
        self.registry.complete(by_project["proj-0"][0].task_id, worker_id=self.workers[0])
        self.assertEqual(self.registry.get(overflow_task.task_id).status, STATUS_RUNNING)
        self.assertEqual(self.registry.snapshot()["projects"]["proj-0"]["running"], 8)


class LedgerExternalResumeCapacityTest(unittest.TestCase):
    """审查意见 ④：账本外 paused 对象（跨实例恢复）resume 也必须受平台 ≤32 约束。"""

    def setUp(self):
        self.identity = support.make_registry(self)
        self.store = InMemoryTaskStore()
        self.worker_id = support.make_started_worker(self.identity)

    def seed_paused_tasks(self, count):
        """用宽容量账本把 count 个任务持久化为 paused（模拟落盘恢复的数据源）。"""
        wide = TaskRegistry(
            store=self.store,
            identity_registry=self.identity,
            max_platform_objects=count + 1,
        )
        task_ids = []
        for index in range(count):
            task = support.make_published_task(
                wide, project="proj-r%d" % index, title="R%02d" % index, initiator="pm-1"
            )
            wide.claim(task.task_id, self.worker_id)
            wide.pause(task.task_id)
            task_ids.append(task.task_id)
        return task_ids

    def test_resume_outside_ledger_cannot_exceed_platform_capacity(self):
        task_ids = self.seed_paused_tasks(MAX_PLATFORM_OBJECTS + 1)
        # 新实例：账本为空，33 个 paused 对象只存在于 store（账本外）
        registry = TaskRegistry(store=self.store, identity_registry=self.identity)
        self.assertEqual(registry.snapshot()["total"], 0)
        self.assertEqual(len(registry.list(status=STATUS_PAUSED)), MAX_PLATFORM_OBJECTS + 1)

        for task_id in task_ids[:MAX_PLATFORM_OBJECTS]:
            resumed = registry.resume(task_id)
            self.assertEqual(resumed.status, STATUS_RUNNING)
        self.assertEqual(registry.snapshot()["total"], MAX_PLATFORM_OBJECTS)

        last = task_ids[MAX_PLATFORM_OBJECTS]
        before = registry.snapshot()["backpressure_count"]
        with self.assertRaises(TaskError) as ctx:
            registry.resume(last)
        self.assertEqual(ctx.exception.reason, REASON_PLATFORM_CAPACITY)
        self.assertEqual(ctx.exception.details.get("task_id"), last)

        # 任务保持 paused，平台对象数不越限，背压事件可查
        self.assertEqual(registry.get(last).status, STATUS_PAUSED)
        snap = registry.snapshot()
        self.assertEqual(snap["total"], MAX_PLATFORM_OBJECTS)
        self.assertLessEqual(snap["total"], MAX_PLATFORM_OBJECTS)
        self.assertGreaterEqual(snap["backpressure_count"], before + 1)
        self.assertEqual(
            [e["task_id"] for e in snap["backpressure_events"] if e["scope"] == "platform"],
            [last],
        )

    def test_resume_reuses_existing_ledger_slot_of_own_object(self):
        """已在账本内的 paused 对象不受平台上限二次计费（不影响既有 pause/resume 语义）。"""
        registry = support.make_task_registry(self, identity_registry=self.identity)
        task = support.make_published_task(registry, title="own-slot", initiator="pm-1")
        registry.claim(task.task_id, self.worker_id)
        registry.pause(task.task_id)
        self.assertEqual(registry.snapshot()["total"], 1)
        resumed = registry.resume(task.task_id)
        self.assertEqual(resumed.status, STATUS_RUNNING)
        self.assertEqual(registry.snapshot()["total"], 1)

    def test_resume_project_capacity_rejected_without_ledger_write(self):
        """同项目账本外 paused 对象：项目槽不足拒绝时不得把对象提前写入账本。"""
        wide = TaskRegistry(
            store=self.store,
            identity_registry=self.identity,
            max_project_running=2,
        )
        task_ids = []
        for index in range(2):
            task = support.make_published_task(
                wide, project="proj-shared", title="S%d" % index, initiator="pm-1"
            )
            wide.claim(task.task_id, self.worker_id)
            wide.pause(task.task_id)
            task_ids.append(task.task_id)

        registry = TaskRegistry(
            store=self.store,
            identity_registry=self.identity,
            max_project_running=1,
        )
        self.assertEqual(registry.snapshot()["total"], 0)
        self.assertEqual(registry.resume(task_ids[0]).status, STATUS_RUNNING)

        before = registry.snapshot()["backpressure_count"]
        with self.assertRaises(TaskError) as ctx:
            registry.resume(task_ids[1])
        self.assertEqual(ctx.exception.reason, REASON_PROJECT_CAPACITY)

        # 被拒任务保持 paused（store），账本保持与任务状态一致（无 queued 泄漏）
        self.assertEqual(registry.get(task_ids[1]).status, STATUS_PAUSED)
        snap = registry.snapshot()
        self.assertEqual(snap["running"], 1)
        self.assertEqual(snap["queued"], 0)
        self.assertEqual(snap["total"], 1)
        self.assertEqual(snap["projects"]["proj-shared"]["total"], 1)
        self.assertEqual(snap["projects"]["proj-shared"]["queued"], 0)
        self.assertGreaterEqual(snap["backpressure_count"], before + 1)
        project_events = [
            e
            for e in snap["backpressure_events"]
            if e["scope"] == "project" and e["reason"] == BACKPRESSURE_PROJECT_LIMIT
        ]
        self.assertEqual(project_events[-1]["task_id"], task_ids[1])


class SchedulerApiTest(unittest.TestCase):
    def test_ready_and_admit_api(self):
        identity = support.make_registry(self)
        registry = support.make_task_registry(self, identity_registry=identity)
        scheduler = registry.scheduler
        self.assertIsInstance(scheduler, TaskScheduler)
        a = support.make_published_task(registry, title="A")
        b = support.make_published_task(registry, title="B", dependencies=[a.task_id])
        self.assertFalse(scheduler.ready(b))
        self.assertTrue(scheduler.ready(a))
        decision = scheduler.admit(b, request_run=True)
        for key in ("admitted", "queued", "scope", "reason"):
            self.assertIn(key, decision)
        self.assertTrue(decision["admitted"])
        self.assertFalse(decision["queued"])


if __name__ == "__main__":
    unittest.main()