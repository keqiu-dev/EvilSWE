"""GitHub 指定 commit / ref 版本读取测试（Issue #32 / 任务 12 / GH-003 + NFR-006）。

断言口径：按 ref/sha 读取历史版本内容；留证记录完整 40 位 commit sha 且
ref_kind 区分 commit 与分支；简称 sha 先解析再留证；留证 checksum 变异即
拒绝；抽样 ≥20 条逐条回查 commit sha。
"""

import json
import os
import unittest

from support import (
    GITHUB_PROJECT,
    GITHUB_SHA_V1,
    GITHUB_SHA_V2,
    GITHUB_TOKEN,
    bind_github_repo,
    make_github_env,
)

from evilswe.github import (
    GithubError,
    NAMESPACE_GITHUB_EVIDENCE,
    REASON_BINDING_UNBOUND,
    REASON_CREDENTIAL_EXPIRED,
    REASON_CREDENTIAL_INVALID,
    REASON_EVIDENCE_CORRUPT,
    REASON_INVALID_REQUEST,
    REASON_NOT_FOUND,
    seal,
    validate_evidence,
)
from evilswe.github.model import new_evidence_id


class CommitReadTest(unittest.TestCase):
    def setUp(self):
        self.env = make_github_env(self)
        self.manager = self.env["manager"]
        self.binding, _ = bind_github_repo(self.env)

    def test_read_commit_returns_historical_content(self):
        result = self.manager.read_commit(
            self.binding["binding_id"], GITHUB_SHA_V1, "README.md", token=GITHUB_TOKEN
        )
        self.assertEqual(result["content"], "demo v1\n")
        self.assertEqual(result["commit_sha"], GITHUB_SHA_V1)
        self.assertEqual(result["ref_kind"], "commit")
        self.assertEqual(result["operation"], "read_commit")

    def test_branch_and_commit_reads_return_different_versions(self):
        head = self.manager.read_file(
            self.binding["binding_id"], "README.md", token=GITHUB_TOKEN
        )
        old = self.manager.read_commit(
            self.binding["binding_id"], GITHUB_SHA_V1, "README.md", token=GITHUB_TOKEN
        )
        self.assertEqual(head["commit_sha"], GITHUB_SHA_V2)
        self.assertNotEqual(head["content"], old["content"])
        self.assertNotEqual(head["evidence_id"], old["evidence_id"])

    def test_abbreviated_sha_resolves_to_full_sha(self):
        result = self.manager.read_commit(
            self.binding["binding_id"], GITHUB_SHA_V1[:8], "src/app.py", token=GITHUB_TOKEN
        )
        self.assertEqual(result["commit_sha"], GITHUB_SHA_V1)
        self.assertEqual(result["ref"], GITHUB_SHA_V1[:8])
        evidence = self.manager.list_evidence(self.binding["binding_id"])[-1]
        self.assertEqual(evidence["ref"], GITHUB_SHA_V1[:8])
        self.assertEqual(evidence["commit_sha"], GITHUB_SHA_V1)
        self.assertEqual(len(evidence["commit_sha"]), 40)

    def test_read_commit_rejects_branch_name_instead_of_sha(self):
        for ref in ("main", "v1", "not-a-sha"):
            with self.assertRaises(GithubError) as ctx:
                self.manager.read_commit(
                    self.binding["binding_id"], ref, "README.md", token=GITHUB_TOKEN
                )
            self.assertEqual(ctx.exception.reason, REASON_INVALID_REQUEST)

    def test_unknown_commit_is_not_found(self):
        with self.assertRaises(GithubError) as ctx:
            self.manager.read_commit(
                self.binding["binding_id"], "c" * 40, "README.md", token=GITHUB_TOKEN
            )
        self.assertEqual(ctx.exception.reason, REASON_NOT_FOUND)

    def test_evidence_records_commit_sha_for_branch_reads_too(self):
        result = self.manager.read_tree(self.binding["binding_id"], token=GITHUB_TOKEN)
        self.assertEqual(result["ref_kind"], "branch")
        evidence = self.manager.list_evidence(self.binding["binding_id"])[-1]
        self.assertEqual(evidence["commit_sha"], GITHUB_SHA_V2)
        self.assertEqual(evidence["ref"], "main")

    def test_sample_of_twenty_evidence_records_is_verifiable(self):
        paths = ["README.md", "src/app.py", "docs/guide.md"]
        for index in range(21):
            path = paths[index % len(paths)]
            if index % 3 == 0:
                self.manager.read_commit(
                    self.binding["binding_id"], GITHUB_SHA_V1, path, token=GITHUB_TOKEN
                )
            else:
                self.manager.read_file(
                    self.binding["binding_id"], path, token=GITHUB_TOKEN
                )
        self.assertEqual(len(self.manager.list_evidence()), 21)
        sample = self.manager.sample_evidence(size=20, token=GITHUB_TOKEN)
        self.assertEqual(sample["checked"], 20)
        self.assertTrue(sample["ok"])
        self.assertTrue(all(item["recorded_sha"] == item["resolved_sha"] for item in sample["samples"]))

    def test_sample_evidence_rejects_wrong_or_missing_token(self):
        self.manager.read_file(
            self.binding["binding_id"], "README.md", token=GITHUB_TOKEN
        )
        with self.assertRaises(GithubError) as ctx:
            self.manager.sample_evidence(size=20, token="ghp_wrong_token")
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_INVALID)
        with self.assertRaises(GithubError) as ctx:
            self.manager.sample_evidence(size=20)
        self.assertEqual(ctx.exception.reason, "github_credential_required")

    def test_sample_evidence_rejects_expired_credential(self):
        env = make_github_env(self)
        binding, _ = bind_github_repo(env, ttl_seconds=60)
        env["manager"].read_file(binding["binding_id"], "README.md", token=GITHUB_TOKEN)
        env["clock"].advance(61)
        with self.assertRaises(GithubError) as ctx:
            env["manager"].sample_evidence(size=20, token=GITHUB_TOKEN)
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_EXPIRED)

    def test_sample_evidence_rejects_unbound_binding_and_revoked_permission(self):
        self.manager.read_file(
            self.binding["binding_id"], "README.md", token=GITHUB_TOKEN
        )
        self.env["permissions"]["worker-1"] = []
        with self.assertRaises(GithubError) as ctx:
            self.manager.sample_evidence(size=20, token=GITHUB_TOKEN)
        self.assertEqual(ctx.exception.reason, "github_empty_permission")
        self.env["permissions"]["worker-1"] = ["repo:read"]
        self.manager.unbind(self.binding["binding_id"])
        with self.assertRaises(GithubError) as ctx:
            self.manager.sample_evidence(size=20, token=GITHUB_TOKEN)
        self.assertEqual(ctx.exception.reason, REASON_BINDING_UNBOUND)

    def test_evidence_checksum_detects_tampering(self):
        result = self.manager.read_commit(
            self.binding["binding_id"], GITHUB_SHA_V1, "README.md", token=GITHUB_TOKEN
        )
        path = os.path.join(self.env["base_dir"], "evilswe-state.json")
        with open(path, encoding="utf-8") as fh:
            document = json.load(fh)
        record = document["namespaces"][NAMESPACE_GITHUB_EVIDENCE][result["evidence_id"]]
        record["size"] = record["size"] + 1
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(document, fh, ensure_ascii=False, indent=2, sort_keys=True)
        with self.assertRaises(GithubError) as ctx:
            self.manager.list_evidence(self.binding["binding_id"])
        self.assertEqual(ctx.exception.reason, REASON_EVIDENCE_CORRUPT)

    def test_orphan_evidence_is_counted(self):
        result = self.manager.read_commit(
            self.binding["binding_id"], GITHUB_SHA_V1, "README.md", token=GITHUB_TOKEN
        )
        orphan = seal(
            {
                "schema_version": 1,
                "evidence_id": new_evidence_id(),
                "binding_id": "ghbind_" + "0" * 32,
                "repo_key": "octo/demo",
                "operation": "read_commit",
                "path": "README.md",
                "ref": GITHUB_SHA_V1,
                "ref_kind": "commit",
                "commit_sha": GITHUB_SHA_V1,
                "content_sha256": "d" * 64,
                "size": 8,
                "worker_id": "worker-1",
                "task_id": None,
                "project": GITHUB_PROJECT,
                "read_at": self.env["clock"](),
                "memory_entry_id": result["memory_entry_id"],
            }
        )
        validate_evidence(orphan)
        self.env["store"].put(NAMESPACE_GITHUB_EVIDENCE, orphan["evidence_id"], orphan)
        report = self.manager.evidence_integrity()
        self.assertEqual(report["total"], 2)
        self.assertEqual(report["orphan"], 1)
        self.assertEqual(report["unbound_memory"], 0)
        self.assertEqual(report["corrupt"], 0)


if __name__ == "__main__":
    unittest.main()