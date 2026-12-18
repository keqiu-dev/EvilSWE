"""短期凭据纪律（NFR-008）：TTL 窗口、一次性失效、越界拒绝与零泄漏扫描。"""

import json
import logging
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

from evilswe.model.constants import (  # noqa: E402
    CALL_WINDOW_SECONDS,
    CREDENTIAL_PREFIX,
)
from evilswe.model.errors import (  # noqa: E402
    REASON_CREDENTIAL_EXPIRED,
    REASON_CREDENTIAL_INVALID,
    REASON_CREDENTIAL_REUSE,
    REASON_CREDENTIAL_SCOPE_DENIED,
    REASON_CREDENTIAL_WORKER_MISMATCH,
    ModelCredentialError,
)
from evilswe.model.invoker import CredentialProvider  # noqa: E402


class RecordingCredentialProvider(CredentialProvider):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.issued = []
        self.secrets = []

    def issue(self, *args, **kwargs):
        credential = super().issue(*args, **kwargs)
        self.issued.append(credential)
        secret = credential.reveal()
        if secret:
            self.secrets.append(secret)
        return credential


class ExpiringCredentialProvider(CredentialProvider):
    def __init__(self, clock, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._clock = clock

    def issue(self, *args, **kwargs):
        credential = super().issue(*args, **kwargs)
        self._clock[0] = credential.expires_at + 1.0
        return credential


class WrongWorkerCredentialProvider(CredentialProvider):
    def issue(self, worker_id, model_id, project=None, task_id=None, ttl_seconds=None):
        return super().issue(
            "wkr_" + "2" * 32, model_id, project, task_id, ttl_seconds
        )


class WrongScopeCredentialProvider(CredentialProvider):
    def issue(self, worker_id, model_id, project=None, task_id=None, ttl_seconds=None):
        return super().issue(
            worker_id, model_id, "proj-other", task_id, ttl_seconds
        )


class ReusingCredentialProvider(CredentialProvider):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._first = None

    def issue(self, *args, **kwargs):
        if self._first is None:
            self._first = super().issue(*args, **kwargs)
        return self._first


class InvalidCredentialProvider(CredentialProvider):
    def issue(self, *args, **kwargs):
        return object()


class LeakyProvider:
    def __init__(self):
        self.seen = []

    def invoke(self, request, credential, timeout=None):
        secret = credential.reveal()
        self.seen.append(secret)
        if request.prompt == "boom":
            raise RuntimeError("provider failed with secret=%s" % secret)
        return {
            "result": "ok:%s" % request.prompt,
            "input_tokens": 3,
            "output_tokens": 5,
        }


class CredentialWindowTest(unittest.TestCase):
    def test_ttl_default_and_call_window_cap(self):
        now = [1000.0]
        provider = CredentialProvider(now_fn=lambda: now[0])
        default = provider.issue(
            "wkr_" + "1" * 32,
            "primary-model",
            project="proj-1",
            task_id=support.SAMPLE_TASK_ID,
        )
        self.assertEqual(default.ttl_seconds, CALL_WINDOW_SECONDS)
        self.assertLessEqual(default.ttl_seconds, CALL_WINDOW_SECONDS)
        self.assertAlmostEqual(default.expires_at - default.issued_at, CALL_WINDOW_SECONDS)
        self.assertTrue(default.is_active(now[0]))

        capped = provider.issue(
            "wkr_" + "1" * 32,
            "primary-model",
            project="proj-1",
            task_id=support.SAMPLE_TASK_ID,
            ttl_seconds=600.0,
        )
        self.assertEqual(capped.ttl_seconds, CALL_WINDOW_SECONDS)
        self.assertLessEqual(capped.ttl_seconds, CALL_WINDOW_SECONDS)

        shorter = provider.issue(
            "wkr_" + "1" * 32,
            "primary-model",
            project="proj-1",
            task_id=support.SAMPLE_TASK_ID,
            ttl_seconds=30.0,
        )
        self.assertEqual(shorter.ttl_seconds, 30.0)
        self.assertTrue(shorter.is_active(now[0]))

        now[0] += 31.0
        self.assertTrue(shorter.is_expired(now[0]))
        self.assertFalse(default.is_expired(now[0]))

    def test_expired_credential_rejected_by_provider(self):
        now = [1000.0]
        provider = CredentialProvider(now_fn=lambda: now[0])
        credential = provider.issue(
            "wkr_" + "1" * 32,
            "primary-model",
            project="proj-1",
            task_id=support.SAMPLE_TASK_ID,
            ttl_seconds=10.0,
        )
        now[0] += 10.0
        with self.assertRaises(ModelCredentialError) as ctx:
            provider.validate(
                credential,
                "wkr_" + "1" * 32,
                "primary-model",
                "proj-1",
                support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_EXPIRED)

    def test_expired_credential_reveal_returns_none(self):
        """FR-4.1：reveal() 仅在活跃窗口返回原文，过期后必须返回 None。"""
        now = [1000.0]
        provider = CredentialProvider(now_fn=lambda: now[0])
        credential = provider.issue(
            "wkr_" + "1" * 32,
            "primary-model",
            project="proj-1",
            task_id=support.SAMPLE_TASK_ID,
            ttl_seconds=10.0,
        )
        secret = credential.reveal()
        self.assertTrue(secret.startswith(CREDENTIAL_PREFIX))
        self.assertEqual(secret, credential.reveal(now[0]))
        self.assertTrue(credential.is_active(now[0]))

        now[0] += 10.0
        self.assertFalse(credential.is_active(now[0]))
        self.assertIsNone(credential.reveal())
        self.assertIsNone(credential.reveal(now[0]))
        self.assertNotIn(secret, repr(credential))

    def test_cross_worker_and_scope_credentials_rejected_by_provider(self):
        now = [1000.0]
        provider = CredentialProvider(now_fn=lambda: now[0])
        credential = provider.issue(
            "wkr_" + "1" * 32,
            "primary-model",
            project="proj-1",
            task_id=support.SAMPLE_TASK_ID,
        )
        with self.assertRaises(ModelCredentialError) as ctx:
            provider.validate(
                credential,
                "wkr_" + "2" * 32,
                "primary-model",
                "proj-1",
                support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_WORKER_MISMATCH)
        with self.assertRaises(ModelCredentialError) as ctx:
            provider.validate(
                credential,
                "wkr_" + "1" * 32,
                "primary-model",
                "proj-other",
                support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_SCOPE_DENIED)
        provider.consume(credential)
        with self.assertRaises(ModelCredentialError) as ctx:
            provider.validate(
                credential,
                "wkr_" + "1" * 32,
                "primary-model",
                "proj-1",
                support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_REUSE)


class CredentialRegistryTest(unittest.TestCase):
    def setUp(self):
        self.identity = support.make_registry(self)
        self.worker_id = support.make_model_worker(self.identity)

    def test_credential_one_time_and_revoked_after_call(self):
        credential_provider = RecordingCredentialProvider(now_fn=lambda: 1000.0)
        registry = support.make_model_registry(
            self,
            identity_registry=self.identity,
            credential_provider=credential_provider,
        )
        registry.invoke(
            self.worker_id,
            "primary-model",
            "调用后凭据失效",
            project="proj-1",
            task_id=support.SAMPLE_TASK_ID,
        )
        self.assertEqual(len(credential_provider.issued), 1)
        credential = credential_provider.issued[0]
        self.assertEqual(len(credential_provider.secrets), 1)
        secret = credential_provider.secrets[0]
        self.assertTrue(secret.startswith(CREDENTIAL_PREFIX))
        self.assertFalse(credential.is_active(1000.0))
        self.assertIsNone(credential.reveal())
        self.assertNotIn(secret, repr(credential))
        self.assertNotIn(secret, str(credential))
        self.assertNotIn(secret, json.dumps(credential.to_dict(), ensure_ascii=False))
        with self.assertRaises(ModelCredentialError) as ctx:
            credential_provider.validate(
                credential,
                self.worker_id,
                "primary-model",
                "proj-1",
                support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_REUSE)
        self.assertNotIn(secret, str(ctx.exception))

    def test_expired_credential_denied_and_recorded(self):
        clock = [1000.0]
        credential_provider = ExpiringCredentialProvider(
            clock, now_fn=lambda: clock[0]
        )
        registry = support.make_model_registry(
            self,
            identity_registry=self.identity,
            credential_provider=credential_provider,
        )
        with self.assertRaises(ModelCredentialError) as ctx:
            registry.invoke(
                self.worker_id,
                "primary-model",
                "凭据过期",
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_EXPIRED)
        denials = registry.list_denials()
        self.assertEqual(len(denials), 1)
        self.assertEqual(denials[0]["reason"], REASON_CREDENTIAL_EXPIRED)
        self.assertEqual(denials[0]["worker_id"], self.worker_id)
        self.assertEqual(registry.list_records(), [])

    def test_cross_worker_credential_denied_and_recorded(self):
        registry = support.make_model_registry(
            self,
            identity_registry=self.identity,
            credential_provider=WrongWorkerCredentialProvider(now_fn=lambda: 1000.0),
        )
        with self.assertRaises(ModelCredentialError) as ctx:
            registry.invoke(
                self.worker_id,
                "primary-model",
                "跨 Worker 复用凭据",
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_WORKER_MISMATCH)
        denials = registry.list_denials()
        self.assertEqual(len(denials), 1)
        self.assertEqual(denials[0]["reason"], REASON_CREDENTIAL_WORKER_MISMATCH)
        self.assertEqual(denials[0]["worker_id"], self.worker_id)

    def test_scope_credential_denied_and_recorded(self):
        registry = support.make_model_registry(
            self,
            identity_registry=self.identity,
            credential_provider=WrongScopeCredentialProvider(now_fn=lambda: 1000.0),
        )
        with self.assertRaises(ModelCredentialError) as ctx:
            registry.invoke(
                self.worker_id,
                "primary-model",
                "凭据越界范围",
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_SCOPE_DENIED)
        denials = registry.list_denials()
        self.assertEqual(len(denials), 1)
        self.assertEqual(denials[0]["reason"], REASON_CREDENTIAL_SCOPE_DENIED)

    def test_reused_credential_denied_and_recorded(self):
        credential_provider = ReusingCredentialProvider(now_fn=lambda: 1000.0)
        registry = support.make_model_registry(
            self,
            identity_registry=self.identity,
            credential_provider=credential_provider,
        )
        registry.invoke(
            self.worker_id,
            "primary-model",
            "首次调用",
            project="proj-1",
            task_id=support.SAMPLE_TASK_ID,
        )
        with self.assertRaises(ModelCredentialError) as ctx:
            registry.invoke(
                self.worker_id,
                "primary-model",
                "复用已消费凭据",
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_REUSE)
        self.assertEqual(len(registry.list_records()), 1)
        denials = registry.list_denials()
        self.assertEqual(len(denials), 1)
        self.assertEqual(denials[0]["reason"], REASON_CREDENTIAL_REUSE)

    def test_invalid_credential_denied_and_recorded(self):
        registry = support.make_model_registry(
            self,
            identity_registry=self.identity,
            credential_provider=InvalidCredentialProvider(now_fn=lambda: 1000.0),
        )
        with self.assertRaises(ModelCredentialError) as ctx:
            registry.invoke(
                self.worker_id,
                "primary-model",
                "非法凭据",
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
            )
        self.assertEqual(ctx.exception.reason, REASON_CREDENTIAL_INVALID)
        self.assertEqual(registry.list_denials()[0]["reason"], REASON_CREDENTIAL_INVALID)


class CredentialLeakageTest(unittest.TestCase):
    def test_credentials_absent_from_logs_exceptions_export_and_worker_storage(self):
        tempdir = support.make_temp_dir(self)
        identity_dir = os.path.join(tempdir, "identity")
        identity = support.make_registry(self, base_dir=identity_dir)
        worker_id = support.make_model_worker(identity)

        logger = logging.getLogger("evilswe.model")
        captured = []

        class CaptureHandler(logging.Handler):
            def emit(self, record):
                captured.append(self.format(record))

        handler = CaptureHandler()
        old_level = logger.level
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
        self.addCleanup(logger.removeHandler, handler)
        self.addCleanup(logger.setLevel, old_level)

        credential_provider = RecordingCredentialProvider(now_fn=lambda: 1000.0)
        provider = LeakyProvider()
        registry = support.make_model_registry(
            self,
            identity_registry=identity,
            providers={"mock": provider},
            credential_provider=credential_provider,
        )

        success = registry.invoke(
            worker_id,
            "primary-model",
            "成功调用不泄漏凭据",
            project="proj-1",
            task_id=support.SAMPLE_TASK_ID,
        )
        failure_message = ""
        try:
            registry.invoke(
                worker_id,
                "primary-model",
                "boom",
                project="proj-1",
                task_id=support.SAMPLE_TASK_ID,
            )
        except Exception as exc:  # noqa: BLE001 - 捕获异常以扫描泄漏
            failure_message = "%s\n%r\n%r" % (str(exc), exc, exc.args)

        secrets = list(credential_provider.secrets) + list(provider.seen)
        self.assertEqual(len(secrets), 4)
        self.assertTrue(all(secret.startswith(CREDENTIAL_PREFIX) for secret in secrets))
        self.assertTrue(failure_message)
        self.assertEqual(len(captured) >= 2, True)

        haystacks = []
        haystacks.append("\n".join(captured))
        haystacks.append(failure_message)
        haystacks.append(json.dumps(success.to_dict(), ensure_ascii=False))
        haystacks.append(json.dumps(registry.export(), ensure_ascii=False))
        haystacks.append(repr(registry.list_records()))
        haystacks.append(repr(registry.list_denials()))
        for credential in credential_provider.issued:
            haystacks.append(repr(credential))
            haystacks.append(str(credential))
            haystacks.append(json.dumps(credential.to_dict(), ensure_ascii=False))

        for root, _dirs, files in os.walk(tempdir):
            for name in files:
                path = os.path.join(root, name)
                try:
                    with open(path, encoding="utf-8") as fh:
                        haystacks.append(fh.read())
                except (OSError, UnicodeDecodeError):
                    continue

        corpus = "\n".join(haystacks)
        for secret in secrets:
            self.assertNotIn(secret, corpus)


if __name__ == "__main__":
    unittest.main()