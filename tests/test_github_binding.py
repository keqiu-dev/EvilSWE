"""GitHub 授权与仓库绑定测试（Issue #32 / 任务 12 / GH-001）。

断言口径：授权只落指纹不落明文；只读范围与短期时限是硬约束；绑定登记
owner/repo/默认分支且状态可查；未绑定仓、无权限身份、过期凭据、写操作
一律 fail-closed；同一 Worker 重复绑定幂等、他 Worker 抢绑被拒。
"""

import os
import unittest

from support import (
    GITHUB_CONFIG_PATH,
    GITHUB_PROJECT,
    GITHUB_TOKEN,
    bind_github_repo,
    make_github_env,
)

from evilswe.github import (
    GithubCatalog,
    GithubError,
    GithubManager,
    REASON_BINDING_UNBOUND,
    REASON_CREDENTIAL_EXPIRED,
    REASON_CREDENTIAL_INVALID,
    REASON_INVALID_REQUEST,
    REASON_PERMISSION_DENIED,
    REASON_REPO_ALREADY_BOUND,
    REASON_REPO_NOT_BOUND,
    REASON_WRITE_FORBIDDEN,
    STATUS_ACTIVE,
    STATUS_UNBOUND,
    check_repo_permission,
    token_fingerprint,
)


class AuthorizeTest(unittest.TestCase):
    def setUp(self):
        self.env = make_github_env(self)
        self.manager = self.env["manager"]

    def test_authorize_persists_fingerprint_only(self):
        grant = self.manager.authorize("worker-1", GITHUB_TOKEN)
        self.assertEqual(grant["token_fingerprint"], token_fingerprint(GITHUB_TOKEN))
        self.assertNotIn("token", grant)
        state = open(os.path.join(self.env["base_dir"], "evilswe-state.json"), encoding="utf-8").read()
        self.assertNotIn(GITHUB_TOKEN, state)
        self.assertEqual(grant["scopes"], ["repo:read"])
        # 窗口短期有效：15 分钟后到期（默认 TTL 900 秒）
        self.assertEqual(grant["issued_at"], self.env["clock"]())
        self.assertTrue(grant["expires_at"] > grant["issued_at"])

    def test_authorize_rejects_write_scope(self):
        with self.assertRaises(GithubError) as ctx:
            self.manager.authorize("worker-1", GITHUB_TOKEN, scopes=["repo:write"])
        self.assertEqual(ctx.exception.reason, REASON_WRITE_FORBIDDEN)

    def test_authorize_rejects_ttl_above_max(self):
        with self.assertRaises(GithubError) as ctx:
            self.manager.authorize("worker-1", GITHUB_TOKEN, ttl_seconds=7200)
        self.assertEqual(ctx.exception.reason, REASON_INVALID_REQUEST)

    def test_authorize_rejects_worker_without_repo_read(self):
        with self.assertRaises(GithubError) as ctx:
            self.manager.authorize("worker-2", GITHUB_TOKEN)
        self.assertEqual(ctx.exception.reason, REASON_PERMISSION_DENIED)

    def test_authorize_rejects_blank_or_short_token(self):
        for token in ("   ", "short"):
            with self.assertRaises(GithubError) as ctx:
                self.manager.authorize("worker-1", token)
            self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_INVALID)

    def test_authorize_rejects_control_characters_in_token(self):
        for token in ("ghp_token_\x00bad", "ghp_token_\x7fbad", "ghp_token_bad\x01"):
            with self.assertRaises(GithubError) as ctx:
                self.manager.authorize("worker-1", token)
            self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_INVALID)


class BindTest(unittest.TestCase):
    def setUp(self):
        self.env = make_github_env(self)
        self.manager = self.env["manager"]

    def test_bind_registers_repo_and_status_readable(self):
        binding, grant = bind_github_repo(self.env)
        self.assertEqual(binding["repo_key"], "octo/demo")
        self.assertEqual(binding["default_branch"], "main")
        self.assertEqual(binding["status"], STATUS_ACTIVE)
        self.assertEqual(binding["worker_id"], "worker-1")
        status = self.manager.status(binding["binding_id"])
        self.assertTrue(status["readable"])
        self.assertEqual(status["credential_status"], "active")
        self.assertEqual(
            status["credential"]["grant_id"], grant["grant_id"]
        )
        self.assertEqual(len(self.manager.list_bindings("worker-1")), 1)

    def test_bind_resolves_default_branch_from_api(self):
        grant = self.manager.authorize("worker-1", GITHUB_TOKEN)
        binding = self.manager.bind(
            grant["grant_id"], "octo", "demo", token=GITHUB_TOKEN
        )
        self.assertEqual(binding["default_branch"], "main")

    def test_bind_requires_token_when_branch_unknown(self):
        grant = self.manager.authorize("worker-1", GITHUB_TOKEN)
        with self.assertRaises(GithubError) as ctx:
            self.manager.bind(grant["grant_id"], "octo", "demo")
        self.assertEqual(ctx.exception.reason, "github_credential_required")

    def test_bind_rejects_expired_credential(self):
        grant = self.manager.authorize("worker-1", GITHUB_TOKEN, ttl_seconds=60)
        self.env["clock"].advance(61)
        with self.assertRaises(GithubError) as ctx:
            self.manager.bind(grant["grant_id"], "octo", "demo", default_branch="main")
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_INVALID)

    def test_bind_rejects_repo_owned_by_another_worker(self):
        binding, _ = bind_github_repo(self.env)
        self.env["permissions"]["worker-2"] = ["repo:read"]
        conflict = self.manager.authorize("worker-2", "ghp_token_other")
        with self.assertRaises(GithubError) as ctx:
            self.manager.bind(
                conflict["grant_id"], "octo", "demo", default_branch="main"
            )
        self.assertEqual(ctx.exception.reason, REASON_REPO_ALREADY_BOUND)
        self.assertEqual(ctx.exception.details["binding_id"], binding["binding_id"])

    def test_rebind_by_same_worker_keeps_binding_id(self):
        binding, _ = bind_github_repo(self.env)
        rebound, grant = bind_github_repo(self.env, ttl_seconds=1200)
        self.assertEqual(rebound["binding_id"], binding["binding_id"])
        self.assertEqual(rebound["credential"]["grant_id"], grant["grant_id"])
        self.assertEqual(rebound["history"][-1]["action"], "rebound")
        self.assertEqual(len(self.manager.list_bindings()), 1)

    def test_unbind_blocks_subsequent_reads(self):
        binding, _ = bind_github_repo(self.env)
        record = self.manager.unbind(binding["binding_id"], actor="security")
        self.assertEqual(record["status"], STATUS_UNBOUND)
        self.assertEqual(record["history"][-1]["action"], "unbound")
        with self.assertRaises(GithubError) as ctx:
            self.manager.read_file(
                binding["binding_id"], "README.md", token=GITHUB_TOKEN
            )
        self.assertEqual(ctx.exception.reason, REASON_BINDING_UNBOUND)

    def test_status_reports_expired_credential_after_window(self):
        binding, _ = bind_github_repo(self.env, ttl_seconds=60)
        self.env["clock"].advance(120)
        status = self.manager.status(binding["binding_id"])
        self.assertEqual(status["credential_status"], "expired")
        self.assertFalse(status["readable"])
        with self.assertRaises(GithubError) as ctx:
            self.manager.read_file(
                binding["binding_id"], "README.md", token=GITHUB_TOKEN
            )
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_EXPIRED)

    def test_read_unbound_repo_is_rejected(self):
        bind_github_repo(self.env)
        with self.assertRaises(GithubError) as ctx:
            self.manager.read_by_repo("octo", "other", "README.md", token=GITHUB_TOKEN)
        self.assertEqual(ctx.exception.reason, REASON_REPO_NOT_BOUND)

    def test_write_operations_are_rejected(self):
        binding, _ = bind_github_repo(self.env)
        with self.assertRaises(GithubError) as ctx:
            self.manager.write_file(binding["binding_id"], "README.md", "x")
        self.assertEqual(ctx.exception.reason, REASON_WRITE_FORBIDDEN)

    def test_unassembled_permission_channel_fails_closed(self):
        manager = GithubManager(
            self.env["store"],
            catalog=GithubCatalog.load(GITHUB_CONFIG_PATH),
            client=self.env["client"],
            memory=self.env["memory"],
            project=GITHUB_PROJECT,
        )
        with self.assertRaises(GithubError) as ctx:
            manager.authorize("worker-1", GITHUB_TOKEN)
        self.assertEqual(ctx.exception.reason, REASON_PERMISSION_DENIED)

    def test_empty_permission_identity_is_denied(self):
        self.env["permissions"]["worker-1"] = []
        with self.assertRaises(GithubError) as ctx:
            self.env["manager"].authorize("worker-1", GITHUB_TOKEN)
        self.assertEqual(ctx.exception.reason, REASON_PERMISSION_DENIED)
        decision = check_repo_permission([], "octo/demo", "read_file")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "github_empty_permission")


if __name__ == "__main__":
    unittest.main()