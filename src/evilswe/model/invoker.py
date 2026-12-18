"""模型调用通道与短期凭据纪律（NFR-008 / NFR-012 seam）。

- `ScopedCredential` 只在内存中持凭据原文，repr/str/to_dict 固定脱敏；
- `CredentialProvider` 发放 TTL ≤ 调用窗口的短期凭据，一次性使用、调用后失效；
- `ModelProvider` 协议 + `MockModelProvider`（测试/演示用，不访问外部网络）。
"""

import re
import time
import uuid

from .constants import (
    CALL_WINDOW_SECONDS,
    CREDENTIAL_PREFIX,
    DEFAULT_CREDENTIAL_TTL_SECONDS,
)
from .errors import (
    REASON_CREDENTIAL_EXPIRED,
    REASON_CREDENTIAL_INVALID,
    REASON_CREDENTIAL_REUSE,
    REASON_CREDENTIAL_SCOPE_DENIED,
    REASON_CREDENTIAL_WORKER_MISMATCH,
    REASON_INVALID_INVOCATION,
    ModelCredentialError,
    ModelError,
)

_CREDENTIAL_SECRET_RE = re.compile(re.escape(CREDENTIAL_PREFIX) + r"[0-9a-f]{32}")
REDACTED = "[REDACTED]"


def redact_secret(text, secret=None):
    """统一脱敏：替换已知凭据原文与 cred_<32hex> 形态。"""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    if secret:
        text = text.replace(secret, REDACTED)
    return _CREDENTIAL_SECRET_RE.sub(REDACTED, text)


def _new_secret():
    return CREDENTIAL_PREFIX + uuid.uuid4().hex


class ScopedCredential:
    """仅在调用窗口内有效的短期凭据（内存对象）。"""

    def __init__(
        self,
        worker_id,
        model_id,
        project,
        task_id,
        ttl_seconds,
        issued_at,
        expires_at,
        secret,
        now_fn=None,
    ):
        self.worker_id = worker_id
        self.model_id = model_id
        self.project = project
        self.task_id = task_id
        self.ttl_seconds = ttl_seconds
        self.issued_at = issued_at
        self.expires_at = expires_at
        self._secret = secret
        self._consumed = False
        self._invalidated = False
        # 过期判定必须与发放时使用同一时钟（注入的 now_fn），否则注入假时钟的场景下
        # reveal()/is_expired() 会按墙钟把仍活跃的凭据判为过期。
        self._now_fn = now_fn or time.time

    @property
    def consumed(self):
        return self._consumed

    @property
    def invalidated(self):
        return self._invalidated

    def _now(self):
        return float(self._now_fn())

    def is_expired(self, now=None):
        if now is None:
            now = self._now()
        return now >= self.expires_at

    def is_active(self, now=None):
        return (
            not self._consumed
            and not self._invalidated
            and not self.is_expired(now)
        )

    def reveal(self, now=None):
        """仅在活跃窗口返回凭据原文；消费/失效/过期后返回 None（FR-4.1）。"""
        if not self.is_active(now):
            return None
        return self._secret

    def revoke(self):
        self._secret = None
        self._invalidated = True

    def consume(self):
        self._secret = None
        self._consumed = True
        self._invalidated = True

    def to_dict(self):
        return {
            "worker_id": self.worker_id,
            "model_id": self.model_id,
            "project": self.project,
            "task_id": self.task_id,
            "ttl_seconds": self.ttl_seconds,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "secret": REDACTED,
            "consumed": self._consumed,
            "invalidated": self._invalidated,
        }

    def __repr__(self):
        if self._consumed:
            state = "consumed"
        elif self._invalidated:
            state = "invalidated"
        elif self.is_expired():
            state = "expired"
        else:
            state = "active"
        return (
            "<ScopedCredential worker_id=%r model_id=%r project=%r task_id=%r "
            "ttl_seconds=%s state=%s secret=%s>"
            % (
                self.worker_id,
                self.model_id,
                self.project,
                self.task_id,
                self.ttl_seconds,
                state,
                REDACTED,
            )
        )

    def __str__(self):
        return self.__repr__()


class CredentialProvider:
    """短期凭据发放/核验 seam（默认内存实现，不落盘、不写日志）。"""

    def __init__(
        self,
        max_ttl_seconds=DEFAULT_CREDENTIAL_TTL_SECONDS,
        now_fn=None,
        secret_factory=None,
    ):
        max_ttl = float(max_ttl_seconds)
        if max_ttl <= 0:
            raise ModelError(REASON_INVALID_INVOCATION, "max_ttl_seconds 必须大于 0")
        self.max_ttl_seconds = min(max_ttl, float(CALL_WINDOW_SECONDS))
        self.now_fn = now_fn or time.time
        self.secret_factory = secret_factory or _new_secret

    def issue(
        self,
        worker_id,
        model_id,
        project=None,
        task_id=None,
        ttl_seconds=None,
    ):
        if ttl_seconds is None:
            ttl = self.max_ttl_seconds
        else:
            if isinstance(ttl_seconds, bool) or not isinstance(
                ttl_seconds, (int, float)
            ):
                raise ModelError(
                    REASON_INVALID_INVOCATION,
                    "ttl_seconds 必须为数值：%r" % (ttl_seconds,),
                    ttl_seconds=ttl_seconds,
                )
            ttl = float(ttl_seconds)
            if ttl < 0:
                raise ModelError(
                    REASON_INVALID_INVOCATION,
                    "ttl_seconds 不得为负：%r" % (ttl_seconds,),
                    ttl_seconds=ttl_seconds,
                )
            if ttl > self.max_ttl_seconds:
                ttl = self.max_ttl_seconds
        now = float(self.now_fn())
        return ScopedCredential(
            worker_id=worker_id,
            model_id=model_id,
            project=project,
            task_id=task_id,
            ttl_seconds=ttl,
            issued_at=now,
            expires_at=now + ttl,
            secret=self.secret_factory(),
            now_fn=self.now_fn,
        )

    def validate(self, credential, worker_id, model_id, project=None, task_id=None):
        if not isinstance(credential, ScopedCredential):
            raise ModelCredentialError(
                REASON_CREDENTIAL_INVALID, "凭据对象非法", credential_type=type(credential).__name__
            )
        if credential.consumed:
            raise ModelCredentialError(
                REASON_CREDENTIAL_REUSE, "凭据已消费，禁止复用", worker_id=worker_id
            )
        if credential.invalidated:
            raise ModelCredentialError(
                REASON_CREDENTIAL_INVALID, "凭据已失效", worker_id=worker_id
            )
        if credential.is_expired(float(self.now_fn())):
            raise ModelCredentialError(
                REASON_CREDENTIAL_EXPIRED, "凭据已超出调用窗口", worker_id=worker_id
            )
        if credential.worker_id != worker_id:
            raise ModelCredentialError(
                REASON_CREDENTIAL_WORKER_MISMATCH,
                "凭据归属 Worker 不匹配",
                expected_worker_id=worker_id,
                credential_worker_id=credential.worker_id,
            )
        if credential.model_id != model_id:
            raise ModelCredentialError(
                REASON_CREDENTIAL_SCOPE_DENIED,
                "凭据模型作用域不匹配",
                expected_model=model_id,
                credential_model=credential.model_id,
            )
        if credential.project != project or credential.task_id != task_id:
            raise ModelCredentialError(
                REASON_CREDENTIAL_SCOPE_DENIED,
                "凭据 project/task 作用域不匹配",
                expected_project=project,
                expected_task_id=task_id,
            )
        return credential

    def consume(self, credential):
        if isinstance(credential, ScopedCredential):
            credential.consume()

    def revoke(self, credential):
        if isinstance(credential, ScopedCredential):
            credential.revoke()


class ModelProvider:
    """模型调用 provider 协议（M6 降级/切换可替换实现）。"""

    name = "base"

    def invoke(self, request, credential, timeout=None):
        raise NotImplementedError


class MockModelProvider(ModelProvider):
    """确定性 mock provider：测试/演示用，不访问外部网络、不消耗预算。"""

    name = "mock"

    def invoke(self, request, credential, timeout=None):
        reveal = getattr(credential, "reveal", None)
        if callable(reveal) and reveal() is None:
            raise ModelCredentialError(
                REASON_CREDENTIAL_INVALID, "mock provider 未拿到有效凭据"
            )
        prompt = request.prompt.strip()
        input_tokens = max(1, (len(prompt) + 3) // 4)
        result = "mock[%s]: %s" % (request.model_id, prompt)
        output_tokens = max(1, (len(result) + 3) // 4)
        return {
            "result": result,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        }