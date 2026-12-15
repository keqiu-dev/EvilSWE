"""跨实例恢复：进程重启后按身份 ID 完整读回十项属性（验收标准 3，M1 判据 ② 身份部分）。"""

import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.identity.catalog import BASELINE_ATTRIBUTES  # noqa: E402

RELOAD_PROGRAM = """
import json, sys
sys.path.insert(0, sys.argv[1])
from evilswe.identity.catalog import AttributeCatalog
from evilswe.identity.registry import IdentityRegistry
from evilswe.identity.store import JsonFileStore

registry = IdentityRegistry(
    store=JsonFileStore(sys.argv[2]), catalog=AttributeCatalog.load(sys.argv[3])
)
profile = registry.get(sys.argv[4])
print(json.dumps({
    "worker_id": profile.worker_id,
    "status": profile.status,
    "schema_version": profile.schema_version,
    "attributes": profile.attributes,
}, ensure_ascii=False, sort_keys=True))
"""


class RestartRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.base_dir = support.make_temp_dir(self)
        self.registry = support.make_registry(self, base_dir=self.base_dir)
        self.worker = self.registry.create(
            attributes=support.sample_attributes(), label="跨实例-身份"
        )

    def test_new_store_instance_reads_back_ten_attributes(self):
        restarted = support.make_registry(self, base_dir=self.base_dir)
        profile = restarted.get(self.worker.worker_id)

        self.assertEqual(profile.worker_id, self.worker.worker_id)
        self.assertEqual(set(profile.attributes), set(BASELINE_ATTRIBUTES))
        for name in BASELINE_ATTRIBUTES:
            self.assertEqual(
                profile.attributes[name],
                self.worker.attributes[name],
                "属性 %s 跨实例读回不一致" % name,
            )

    def test_state_and_audit_survive_restart(self):
        self.registry.transition(self.worker.worker_id, "started")
        restarted = support.make_registry(self, base_dir=self.base_dir)
        profile = restarted.get(self.worker.worker_id)
        self.assertEqual(profile.status, "started")
        self.assertEqual([t["to"] for t in profile.transitions], ["created", "started"])

    def test_attribute_change_survives_restart(self):
        self.registry.update_attributes(
            self.worker.worker_id, {"department": "architecture", "level": "P6"}
        )
        restarted = support.make_registry(self, base_dir=self.base_dir)
        profile = restarted.get(self.worker.worker_id)
        self.assertEqual(profile.attributes["department"], "architecture")
        self.assertEqual(profile.attributes["level"], "P6")

    def test_experience_index_survives_restart(self):
        self.registry.append_experience(
            self.worker.worker_id, task_id="T-0009", status="done",
            artifact_refs=[{"git_sha": "b" * 40, "doc_version": "v1.0"}],
        )
        restarted = support.make_registry(self, base_dir=self.base_dir)
        index = restarted.get(self.worker.worker_id).attributes["experience"]["task_index"]
        self.assertEqual(index[0]["task_id"], "T-0009")
        self.assertEqual(index[0]["artifact_refs"][0]["git_sha"], "b" * 40)

    def test_separate_process_reads_back_profile(self):
        """真跨进程：子进程独立解释器读取同一存储目录。"""
        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                RELOAD_PROGRAM,
                support.SRC,
                self.base_dir,
                support.CONFIG_PATH,
                self.worker.worker_id,
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        reloaded = json.loads(completed.stdout)

        self.assertEqual(reloaded["worker_id"], self.worker.worker_id)
        self.assertEqual(reloaded["schema_version"], 1)
        self.assertEqual(set(reloaded["attributes"]), set(BASELINE_ATTRIBUTES))
        for name in BASELINE_ATTRIBUTES:
            self.assertEqual(
                reloaded["attributes"][name],
                json.loads(json.dumps(self.worker.attributes[name])),
                "子进程读回属性 %s 不一致" % name,
            )


if __name__ == "__main__":
    unittest.main()