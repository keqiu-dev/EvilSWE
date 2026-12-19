"""记忆召回时延基线测试（Issue #24 / nfr-baseline §4「记忆召回」行：top-20 P95 ≤1.5 s）。

规模口径对齐 ADR-0004 §5 证据 1：五层共 1 万条。每次采样前使内存索引失效，
使采样包含库文件解析（最坏路径），不靠热缓存粉饰时延。
"""

import datetime
import math
import unittest

from support import make_memory_manager, make_temp_dir, sample_memory_entry

from evilswe.memory import LAYERS, MemoryCatalog, MemoryManager, MemoryStore
from evilswe.memory.model import validate_entry

TOTAL_ENTRIES = 10000
SAMPLES = 40
BASE_TIME = datetime.datetime(2026, 12, 19, 10, 0, 0, tzinfo=datetime.timezone.utc)


def _iso(offset):
    return (BASE_TIME + datetime.timedelta(seconds=offset)).isoformat()


def _seed(manager, catalog):
    per_layer = TOTAL_ENTRIES // len(LAYERS)
    for layer_index, layer in enumerate(LAYERS):
        mapping = {}
        for index in range(per_layer):
            payload = sample_memory_entry(
                layer=layer,
                content="%s 记忆样本 %05d：原子写与分层召回口径" % (layer, index),
                topics=["记忆召回"],
                created_at=_iso(index),
            )
            if layer == "organization":
                payload["verified"] = True
            entry = validate_entry(payload, catalog)
            mapping[entry["entry_id"]] = entry
        manager.store.put_many(catalog.namespace_for(layer), mapping)
    manager.invalidate_cache()


class RecallLatencyTest(unittest.TestCase):
    def test_top20_p95_within_budget_at_10k_entries(self):
        manager = make_memory_manager(self)
        catalog = manager.catalog
        _seed(manager, catalog)
        self.assertEqual(manager.store.count(), TOTAL_ENTRIES)

        context = {
            "worker_id": "wkr_" + "a" * 32,
            "groups": ["grp_platform"],
            "department": "dept_software",
            "project": "proj-1",
        }
        latencies = []
        for _ in range(SAMPLES):
            manager.invalidate_cache()  # 每次采样走「库文件解析 + 全层过滤」最坏路径
            started = datetime.datetime.now()
            result = manager.recall(context)
            elapsed_ms = (datetime.datetime.now() - started).total_seconds() * 1000.0
            latencies.append(elapsed_ms)
            self.assertEqual(result["count"], 20, "top-20 截断失效")
            self.assertEqual(result["candidates"], TOTAL_ENTRIES)

        latencies.sort()
        p95 = latencies[max(0, math.ceil(0.95 * len(latencies)) - 1)]
        print(
            "  10k 条目 top-20 召回：samples=%d p50=%.1f ms p95=%.1f ms budget=%.0f ms"
            % (len(latencies), latencies[len(latencies) // 2], p95, catalog.p95_budget_ms)
        )
        self.assertLessEqual(
            p95,
            catalog.p95_budget_ms,
            "top-20 召回 P95 %.1f ms 超出基线 %.0f ms" % (p95, catalog.p95_budget_ms),
        )


class RecallCorrectnessAtScaleTest(unittest.TestCase):
    def test_dedupe_and_scope_hold_at_scale(self):
        root = make_temp_dir(self)
        catalog = MemoryCatalog.load()
        manager = MemoryManager(MemoryStore(root, catalog=catalog), catalog)
        _seed(manager, catalog)
        context = {"worker_id": "wkr_" + "a" * 32, "groups": [], "department": "dept_software"}
        result = manager.recall({"project": "proj-1"})
        self.assertEqual(result["count"], 20)
        self.assertEqual(result["by_layer"]["personal"], 0)
        result = manager.recall(context)
        self.assertEqual(result["count"], 20)
        self.assertGreater(result["by_layer"]["personal"], 0)
        self.assertEqual(sum(result["by_layer"].values()), 20)


if __name__ == "__main__":
    unittest.main()