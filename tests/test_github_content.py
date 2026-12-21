"""GitHub 内容读取测试（Issue #32 / 任务 12 / GH-002 + NFR-006/NFR-008）。

断言口径：文件/文件树读取返回完整 commit sha；每次读取生成留证并作为项目
记忆条目落库（游离记录 0）；凭据每次现用现给（明文不落库）；未装配记忆通道、
权限回收、路径越界、响应截断一律 fail-closed。
"""

import os
import unittest

from support import (
    GITHUB_PROJECT,
    GITHUB_SHA_V2,
    GITHUB_TOKEN,
    bind_github_repo,
    github_snapshot,
    make_github_env,
)

from evilswe.github import (
    GithubError,
    MockGithubClient,
    REASON_API_ERROR,
    REASON_CREDENTIAL_INVALID,
    REASON_CREDENTIAL_REQUIRED,
    REASON_EMPTY_PERMISSION,
    REASON_EVIDENCE_UNBOUND,
    REASON_INVALID_RECORD,
    REASON_NOT_FOUND,
    REASON_PERMISSION_DENIED,
)


class TruncatedTreeClient(MockGithubClient):
    """文件树响应被截断的替身（验证拒绝以不完整结果留证）。"""

    def get_json(self, path, params=None, token=None):
        payload = super().get_json(path, params=params, token=token)
        if "/git/trees/" in path:
            payload = dict(payload, truncated=True)
        return payload


class ReadFileTest(unittest.TestCase):
    def setUp(self):
        self.env = make_github_env(self)
        self.manager = self.env["manager"]
        self.binding, self.grant = bind_github_repo(self.env)

    def _state_text(self):
        path = os.path.join(self.env["base_dir"], "evilswe-state.json")
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def test_read_file_returns_content_and_full_commit_sha(self):
        result = self.manager.read_file(
            self.binding["binding_id"], "README.md", token=GITHUB_TOKEN
        )
        self.assertEqual(result["commit_sha"], GITHUB_SHA_V2)
        self.assertEqual(result["content"], "demo v2\n")
        self.assertEqual(result["ref"], "main")
        self.assertEqual(result["ref_kind"], "branch")
        self.assertEqual(result["size"], len("demo v2\n"))
        self.assertTrue(result["evidence_id"].startswith("ghread_"))

    def test_read_file_at_branch_ref_returns_that_version(self):
        result = self.manager.read_file(
            self.binding["binding_id"], "README.md", ref="v1", token=GITHUB_TOKEN
        )
        self.assertEqual(result["content"], "demo v1\n")
        self.assertEqual(result["ref"], "v1")

    def test_evidence_is_bound_to_project_memory(self):
        result = self.manager.read_file(
            self.binding["binding_id"], "src/app.py", token=GITHUB_TOKEN
        )
        entry = self.env["memory"].get(result["memory_entry_id"])
        self.assertIsNotNone(entry)
        self.assertEqual(entry["layer"], "project")
        self.assertEqual(entry["scope"], {"kind": "project", "id": GITHUB_PROJECT})
        self.assertEqual(entry["binding"]["git_sha"], GITHUB_SHA_V2)
        self.assertEqual(entry["source"]["ref"], result["evidence_id"])
        self.assertEqual(entry["source"]["commit_sha"], GITHUB_SHA_V2)
        evidence = self.manager.list_evidence(self.binding["binding_id"])
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["commit_sha"], GITHUB_SHA_V2)
        self.assertEqual(evidence[0]["memory_entry_id"], entry["entry_id"])

    def test_evidence_integrity_reports_no_free_floating_records(self):
        for path in ("README.md", "src/app.py"):
            self.manager.read_file(
                self.binding["binding_id"], path, token=GITHUB_TOKEN
            )
        self.manager.read_tree(self.binding["binding_id"], token=GITHUB_TOKEN)
        report = self.manager.evidence_integrity()
        self.assertEqual(report["total"], 3)
        self.assertEqual(report["orphan"], 0)
        self.assertEqual(report["unbound_memory"], 0)
        self.assertEqual(report["corrupt"], 0)
        self.assertEqual(report["with_commit_sha"], 3)

    def test_token_plaintext_never_persisted(self):
        self.manager.read_file(
            self.binding["binding_id"], "README.md", token=GITHUB_TOKEN
        )
        self.assertNotIn(GITHUB_TOKEN, self._state_text())

    def test_read_requires_matching_token(self):
        with self.assertRaises(GithubError) as ctx:
            self.manager.read_file(self.binding["binding_id"], "README.md")
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_REQUIRED)
        with self.assertRaises(GithubError) as ctx:
            self.manager.read_file(
                self.binding["binding_id"], "README.md", token="ghp_other_token"
            )
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_INVALID)

    def test_read_without_memory_channel_fails_closed(self):
        env = make_github_env(self, memory=False)
        binding, _ = bind_github_repo(env)
        with self.assertRaises(GithubError) as ctx:
            env["manager"].read_file(
                binding["binding_id"], "README.md", token=GITHUB_TOKEN
            )
        self.assertEqual(ctx.exception.reason, REASON_EVIDENCE_UNBOUND)
        self.assertEqual(env["manager"].evidence_integrity()["total"], 0)

    def test_missing_path_is_not_found(self):
        with self.assertRaises(GithubError) as ctx:
            self.manager.read_file(
                self.binding["binding_id"], "nope/missing.md", token=GITHUB_TOKEN
            )
        self.assertEqual(ctx.exception.reason, REASON_NOT_FOUND)

    def test_path_escape_is_rejected(self):
        for path in ("../secret", "/etc/passwd"):
            with self.assertRaises(GithubError) as ctx:
                self.manager.read_file(
                    self.binding["binding_id"], path, token=GITHUB_TOKEN
                )
            self.assertEqual(ctx.exception.reason, REASON_INVALID_RECORD)

    def test_permission_revoked_after_binding_is_denied(self):
        self.env["permissions"]["worker-1"] = []
        with self.assertRaises(GithubError) as ctx:
            self.manager.read_file(
                self.binding["binding_id"], "README.md", token=GITHUB_TOKEN
            )
        self.assertEqual(ctx.exception.reason, REASON_EMPTY_PERMISSION)
        self.env["permissions"]["worker-1"] = ["model:invoke:primary-model"]
        with self.assertRaises(GithubError) as ctx:
            self.manager.read_file(
                self.binding["binding_id"], "README.md", token=GITHUB_TOKEN
            )
        self.assertEqual(ctx.exception.reason, REASON_PERMISSION_DENIED)

    def test_read_tree_lists_files_and_filters_prefix(self):
        result = self.manager.read_tree(self.binding["binding_id"], token=GITHUB_TOKEN)
        self.assertEqual(result["commit_sha"], GITHUB_SHA_V2)
        self.assertEqual(
            [entry["path"] for entry in result["entries"]],
            ["README.md", "docs/guide.md", "src/app.py"],
        )
        self.assertEqual(result["size"], 3)
        filtered = self.manager.read_tree(
            self.binding["binding_id"], path="src", token=GITHUB_TOKEN
        )
        self.assertEqual([entry["path"] for entry in filtered["entries"]], ["src/app.py"])
        with self.assertRaises(GithubError) as ctx:
            self.manager.read_tree(
                self.binding["binding_id"], path="docs/../x", token=GITHUB_TOKEN
            )
        self.assertEqual(ctx.exception.reason, REASON_INVALID_RECORD)

    def test_truncated_tree_is_refused(self):
        client = TruncatedTreeClient(github_snapshot())
        env = make_github_env(self, client=client)
        binding, _ = bind_github_repo(env)
        with self.assertRaises(GithubError) as ctx:
            env["manager"].read_tree(binding["binding_id"], token=GITHUB_TOKEN)
        self.assertEqual(ctx.exception.reason, REASON_API_ERROR)
        self.assertEqual(env["manager"].evidence_integrity()["total"], 0)


if __name__ == "__main__":
    unittest.main()