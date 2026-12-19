"""黑板存储与投影测试（Issue #22 / ADR-0005 方案 A）。

存储口径：消息日志只追加不改写、空间元数据原子写、跨实例可读回；
投影口径：群聊/看板/任务视图全部由日志重放得到，呈现延迟可统计。
"""

import json
import os
import threading
import unittest

from support import make_temp_dir

from evilswe.blackboard import (
    BlackboardCatalog,
    BlackboardStoreError,
    ChatProjection,
    LatencyTracker,
    BlackboardStore,
    validate_message,
    validate_space,
)


def _space(**overrides):
    record = {
        "space_id": "space_dept_software",
        "space_kind": "department",
        "source_object_id": "dept_software",
        "name": "软件开发部门",
        "members": ["wrk_" + "a" * 32],
        "decision_authority": ["实现方案选择"],
        "status": "active",
        "version": 1,
        "created_at": "2026-12-19T09:00:00+00:00",
        "updated_at": "2026-12-19T09:00:00+00:00",
    }
    record.update(overrides)
    return record


def _envelope(kind="discussion", payload=None, at="2026-12-19T09:00:00+00:00", **overrides):
    if payload is None:
        payload = {"topic": "接口契约", "body": "先定事件信封"}
    envelope = {
        "space_id": "space_dept_software",
        "kind": kind,
        "actor": "wrk_" + "a" * 32,
        "at": at,
        "payload": payload,
        "refs": {},
    }
    envelope.update(overrides)
    return envelope


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.catalog = BlackboardCatalog.load()
        self.root = make_temp_dir(self)
        self.store = BlackboardStore(self.root)

    def _append(self, store=None, **kwargs):
        store = store or self.store
        return store.append_message(
            validate_message(_envelope(**kwargs), self.catalog)
        )

    def test_append_assigns_monotonic_seq(self):
        for index in range(3):
            stored = self._append(payload={"topic": "第 %d 条" % index, "body": "内容"})
            self.assertEqual(stored["seq"], index + 1)
        self.assertEqual(self.store.last_seq("space_dept_software"), 3)

    def test_messages_read_back_unchanged(self):
        stored = self._append()
        messages = self.store.read_messages("space_dept_software")
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["message_id"], stored["message_id"])
        self.assertEqual(messages[0]["payload"], {"topic": "接口契约", "body": "先定事件信封"})

    def test_journal_is_append_only(self):
        self._append()
        self._append(payload={"topic": "第二条", "body": "内容"})
        path = self.store.journal_path("space_dept_software")
        with open(path, encoding="utf-8") as fh:
            lines = [line for line in fh.read().splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        first = json.loads(lines[0])
        self.assertEqual(first["seq"], 1)

    def test_restart_reads_back_from_same_directory(self):
        self._append()
        self._append(payload={"topic": "第二条", "body": "内容"})
        reopened = BlackboardStore(self.root)
        self.assertEqual(reopened.last_seq("space_dept_software"), 2)
        self.assertEqual(len(reopened.read_messages("space_dept_software")), 2)
        third = self._append(store=reopened)
        self.assertEqual(third["seq"], 3)

    def test_since_seq_and_limit(self):
        for index in range(5):
            self._append(payload={"topic": "第 %d 条" % index, "body": "内容"})
        tail = self.store.read_messages("space_dept_software", since_seq=3)
        self.assertEqual([message["seq"] for message in tail], [4, 5])
        window = self.store.read_messages("space_dept_software", since_seq=1, limit=2)
        self.assertEqual([message["seq"] for message in window], [2, 3])

    def test_empty_space_reads_nothing(self):
        self.assertEqual(self.store.last_seq("space_dept_software"), 0)
        self.assertEqual(self.store.read_messages("space_dept_software"), [])

    def test_concurrent_appends_do_not_lose_or_repeat(self):
        threads = []
        errors = []

        def worker(index):
            try:
                for step in range(25):
                    self._append(
                        payload={"topic": "线程 %d 第 %d 条" % (index, step), "body": "内容"}
                    )
            except Exception as exc:  # pragma: no cover - 失败即测试失败
                errors.append(exc)

        for index in range(8):
            thread = threading.Thread(target=worker, args=(index,))
            threads.append(thread)
            thread.start()
        for thread in threads:
            thread.join(60)

        self.assertEqual(errors, [])
        messages = self.store.read_messages("space_dept_software")
        self.assertEqual(len(messages), 200)
        self.assertEqual([message["seq"] for message in messages], list(range(1, 201)))
        self.assertEqual(len({message["message_id"] for message in messages}), 200)

    def test_corrupted_journal_fails_closed(self):
        self._append()
        path = self.store.journal_path("space_dept_software")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("{not json}\n")
        with self.assertRaises(BlackboardStoreError):
            self.store.read_messages("space_dept_software")

    def test_truncated_tail_rejected_instead_of_reusing_seq(self):
        # 尾部半行（写入中断）且日志 ≤ 8 KiB：末条记录不可得时必须 fail-loud，
        # 绝不能静默返回 0 —— 否则下一条消息取到 seq=1 与既有记录冲突，
        # 空间连同此前合法消息永久不可读（append 路径全程不报错）。
        for index in range(3):
            self._append(payload={"topic": "第 %d 条" % index, "body": "内容"})
        path = self.store.journal_path("space_dept_software")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write('{"kind": "discussion", "seq": 4')  # 写入中断：残行且无换行
        self.assertLessEqual(os.path.getsize(path), 8192)
        with self.assertRaises(BlackboardStoreError) as caught:
            self.store.last_seq("space_dept_software")
        self.assertEqual(caught.exception.reason, "store_error")
        with self.assertRaises(BlackboardStoreError):
            self._append(payload={"topic": "追加重用 seq", "body": "内容"})
        with open(path, encoding="utf-8") as fh:
            total = len([line for line in fh.read().splitlines() if line.strip()])
        self.assertEqual(total, 4, "损坏尾部被静默追加：出现 seq 冲突或半行被改写")

    def test_last_seq_fails_loudly_on_garbage_tail_line(self):
        self._append()
        path = self.store.journal_path("space_dept_software")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("garbage tail\n")
        with self.assertRaises(BlackboardStoreError):
            self.store.last_seq("space_dept_software")
        with self.assertRaises(BlackboardStoreError):
            self.store.message_count("space_dept_software")

    def test_large_payload_tail_seq_still_correct(self):
        big = {"knowledge_share": None}
        payload = {"title": "大载荷", "body": "x" * 20000}
        self._append(kind="knowledge_share", payload=payload)
        self._append(kind="knowledge_share", payload=payload)
        reopened = BlackboardStore(self.root)
        self.assertEqual(reopened.last_seq("space_dept_software"), 2)
        self.assertEqual(big["knowledge_share"], None)

    def test_rejects_message_without_space_id(self):
        with self.assertRaises(BlackboardStoreError):
            self.store.append_message({"kind": "discussion"})

    # ---- 空间元数据 ----

    def test_space_metadata_roundtrip(self):
        record = validate_space(_space(), self.catalog)
        self.store.save_space(record)
        self.assertTrue(self.store.exists("space_dept_software"))
        loaded = self.store.load_space("space_dept_software")
        self.assertEqual(loaded["name"], "软件开发部门")
        self.assertEqual(self.store.list_space_ids(), ["space_dept_software"])
        self.store.remove_space("space_dept_software")
        self.assertFalse(self.store.exists("space_dept_software"))
        self.assertIsNone(self.store.load_space("space_dept_software"))

    def test_space_metadata_is_rewritten_atomically(self):
        record = validate_space(_space(), self.catalog)
        self.store.save_space(record)
        updated = dict(record, members=["wrk_" + "b" * 32], version=2)
        self.store.save_space(updated)
        loaded = self.store.load_space("space_dept_software")
        self.assertEqual(loaded["version"], 2)
        self.assertEqual(loaded["members"], ["wrk_" + "b" * 32])

    def test_concurrent_space_metadata_writes_leave_no_tmp_residue(self):
        # 空间元数据是成员授权面：并发 sync_members 争用同一 tmp 会破坏原子性
        record = validate_space(_space(), self.catalog)
        self.store.save_space(record)
        errors = []

        def writer(index):
            try:
                for step in range(20):
                    updated = dict(
                        record,
                        members=["wrk_%s%d" % ("a" * 31, index)],
                        version=index * 100 + step + 2,
                    )
                    self.store.save_space(updated)
            except Exception as exc:  # pragma: no cover - 失败即测试失败
                errors.append(exc)

        threads = [threading.Thread(target=writer, args=(index,)) for index in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual(errors, [])
        loaded = self.store.load_space("space_dept_software")
        self.assertEqual(len(loaded["members"]), 1)
        leftovers = [
            name
            for name in os.listdir(self.store.spaces_dir)
            if ".tmp" in name
        ]
        self.assertEqual(leftovers, [])

    def test_corrupted_metadata_fails_closed(self):
        record = validate_space(_space(), self.catalog)
        self.store.save_space(record)
        with open(self.store.metadata_path("space_dept_software"), "w", encoding="utf-8") as fh:
            fh.write("[not an object]")
        with self.assertRaises(BlackboardStoreError):
            self.store.load_space("space_dept_software")

    def test_rejects_invalid_space_id_path_traversal(self):
        with self.assertRaises(BlackboardStoreError):
            self.store.journal_path("../escape")
        with self.assertRaises(BlackboardStoreError):
            self.store.metadata_path("space/../../escape")


class ProjectionTest(unittest.TestCase):
    def setUp(self):
        self.catalog = BlackboardCatalog.load()
        self.root = make_temp_dir(self)
        self.store = BlackboardStore(self.root)
        self.projection = ChatProjection(self.catalog)

    def _append(self, kind, payload, at="2026-12-19T09:00:00+00:00", refs=None):
        return self.store.append_message(
            validate_message(
                _envelope(kind=kind, payload=payload, at=at, refs=refs or {}),
                self.catalog,
            )
        )

    def test_chat_view_covers_all_ten_kinds(self):
        payloads = {
            "task_published": {"task_id": "tsk_1", "title": "任务一"},
            "task_claimed": {"task_id": "tsk_1", "worker_id": "wrk_a"},
            "progress_report": {"task_id": "tsk_1", "progress": 50},
            "discussion": {"topic": "议题", "body": "正文"},
            "knowledge_share": {"title": "经验", "body": "正文"},
            "result_publication": {"task_id": "tsk_1", "artifact_refs": ["docs/a.md"]},
            "invitation_coordination": {"target_department": "dept_qa", "purpose": "联调"},
            "review_feedback": {"task_id": "tsk_1", "verdict": "pass"},
            "decision_record": {"decision": "采用方案 A"},
            "user_participation": {
                "user": "owner",
                "role": "discussion",
                "body": "关注协同",
            },
        }
        refs = {"doc_version": "v1.2", "git_sha": "d1c9922"}
        for kind, payload in payloads.items():
            use_refs = refs if kind == "decision_record" else {}
            self._append(kind, payload, refs=use_refs)
        messages = self.store.read_messages("space_dept_software")
        view = self.projection.chat_view(messages)
        self.assertEqual(len(view), 10)
        self.assertEqual([entry["seq"] for entry in view], list(range(1, 11)))
        for entry in view:
            self.assertTrue(entry["text"])
        texts = {entry["kind"]: entry["text"] for entry in view}
        self.assertIn("采用方案 A", texts["decision_record"])
        self.assertIn("v1.2", texts["decision_record"])
        self.assertIn("dept_qa", texts["invitation_coordination"])

    def test_chat_view_records_presentation_latency(self):
        self._append(
            "discussion",
            {"topic": "延迟", "body": "统计"},
            at="2026-12-19T09:00:00+00:00",
        )
        messages = self.store.read_messages("space_dept_software")
        view = self.projection.chat_view(
            messages, now="2026-12-19T09:00:01+00:00"
        )
        self.assertAlmostEqual(view[0]["presentation_latency_ms"], 1000.0, places=3)
        summary = self.projection.latency_summary()
        self.assertEqual(summary["count"], 1)
        self.assertAlmostEqual(summary["p95_ms"], 1000.0, places=3)

    def test_latency_summary_uses_sample_window(self):
        tracker = LatencyTracker(window=5)
        for value in (1, 2, 3, 4, 5, 100):
            tracker.record(value)
        self.assertEqual(tracker.samples(), [2.0, 3.0, 4.0, 5.0, 100.0])
        summary = tracker.summary()
        self.assertEqual(summary["count"], 5)
        self.assertAlmostEqual(summary["max_ms"], 100.0, places=3)
        self.assertAlmostEqual(summary["p95_ms"], 100.0, places=3)

    def test_latency_summary_empty(self):
        summary = LatencyTracker().summary()
        self.assertEqual(summary["count"], 0)
        self.assertEqual(summary["p95_ms"], 0.0)

    def test_board_view_groups_by_kind(self):
        self._append("task_published", {"task_id": "tsk_1", "title": "任务一"})
        self._append("discussion", {"topic": "议题", "body": "正文"})
        self._append("discussion", {"topic": "议题二", "body": "正文"})
        board = self.projection.board_view(self.store.read_messages("space_dept_software"))
        self.assertEqual(sorted(board), ["discussion", "task_published"])
        self.assertEqual(len(board["discussion"]), 2)

    def test_task_view_filters_across_spaces(self):
        self._append("task_published", {"task_id": "tsk_1", "title": "任务一"})
        self._append("invitation_coordination", {"target_department": "dept_qa", "purpose": "联调"})
        self.store.save_space(
            validate_space(
                _space(space_id="space_grp_platform", space_kind="group", source_object_id="grp_platform"),
                self.catalog,
            )
        )
        self.store.append_message(
            validate_message(
                _envelope(
                    space_id="space_grp_platform",
                    kind="progress_report",
                    payload={"task_id": "tsk_1", "progress": 80},
                ),
                self.catalog,
            )
        )
        messages = self.store.read_messages("space_dept_software") + self.store.read_messages(
            "space_grp_platform"
        )
        view = self.projection.task_view(messages, "tsk_1")
        self.assertEqual([entry["kind"] for entry in view], ["task_published", "progress_report"])
        self.assertEqual(self.projection.task_view(messages, "tsk_missing"), [])

    def test_projection_rebuilt_after_restart_is_consistent(self):
        self._append("discussion", {"topic": "重启", "body": "投影一致"})
        reopened = BlackboardStore(self.root)
        messages = reopened.read_messages("space_dept_software")
        view = ChatProjection(self.catalog).chat_view(messages)
        self.assertEqual(len(view), 1)
        self.assertIn("投影一致", view[0]["text"])

    def test_chat_view_hides_non_chat_visible_kinds(self):
        messages = [
            validate_message(
                _envelope(kind="discussion", payload={"topic": "议题", "body": "正文"}),
                self.catalog,
            )
        ]
        view = self.projection.chat_view(messages)
        self.assertEqual(len(view), 1)
        self.assertIn("kind", view[0])


if __name__ == "__main__":
    unittest.main()