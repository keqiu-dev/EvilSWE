"""模型调用与权限核验门面（K-010/K-008）。

`ModelRegistry` 串联「身份 model 属性解析 → 权限核验（默认拒绝）→ 短期凭据
窗口 → provider 调用 → 调用记账 / 拒绝留证」。只读 `IdentityRegistry`，不反向
依赖 `task` 模块（`task_id` 由调用方/任务上下文透传）。
"""

import logging
import re
import time
import uuid

from ..identity.clock import utc_now
from ..identity.errors import IdentityError
from .catalog import DEFAULT_CONFIG_PATH, ModelCatalog
from .constants import (
    CALL_ID_PREFIX,
    CALL_WINDOW_SECONDS,
    COST_PRECISION,
    DEFAULT_OPERATION,
    DENIAL_ID_PREFIX,
    EVIDENCE_ID_PREFIX,
    MODEL_ID_PATTERN,
    PRICE_UNIT,
    SCHEMA_VERSION,
    STATUS_COMPLETED,
    STATUS_FAILED,
)
from .errors import (
    REASON_EMPTY_MODEL_LIST,
    REASON_INVALID_INVOCATION,
    REASON_MODEL_ATTRIBUTE_MISSING,
    REASON_MODEL_NOT_FOUND,
    REASON_MODEL_NOT_GRANTED,
    REASON_PROVIDER_ERROR,
    REASON_PROVIDER_TIMEOUT,
    REASON_WORKER_NOT_FOUND,
    ModelCredentialError,
    ModelError,
    ModelPermissionDenied,
)
from .invoker import (
    CredentialProvider,
    MockModelProvider,
    ScopedCredential,
    redact_secret,
)
from .ledger import CallLedger, DenialLedger
from .model import InvocationRequest, InvocationResult
from .permission import evaluate_permissions

logger = logging.getLogger("evilswe.model")
logger.addHandler(logging.NullHandler())

_DEFAULT_PERMISSION_RULE = "model:invoke:<model_id|*> + project/task scope"


def _new_id(prefix):
    return prefix + uuid.uuid4().hex


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class ModelRegistry:
    """模型调用与权限核验的统一门面（一个实例对应内核的一次运行）。"""

    def __init__(
        self,
        identity_registry,
        catalog=None,
        providers=None,
        credential_provider=None,
        ledger=None,
        denial_ledger=None,
        clock=None,
        now_fn=None,
    ):
        self.identity_registry = identity_registry
        self.catalog = catalog if catalog is not None else ModelCatalog.load()
        self.providers = dict(providers or {})
        if "mock" not in self.providers:
            self.providers["mock"] = MockModelProvider()
        self.credential_provider = credential_provider or CredentialProvider(
            max_ttl_seconds=CALL_WINDOW_SECONDS, now_fn=now_fn
        )
        self.ledger = ledger if ledger is not None else CallLedger()
        self.denial_ledger = denial_ledger if denial_ledger is not None else DenialLedger()
        self.clock = clock or utc_now

    @classmethod
    def bootstrap(
        cls,
        identity_registry=None,
        config_path=None,
        providers=None,
        credential_provider=None,
        now_fn=None,
        root=None,
    ):
        if identity_registry is None:
            from ..identity.registry import IdentityRegistry

            identity_registry = IdentityRegistry.bootstrap(root=root)
        catalog = ModelCatalog.load(config_path or DEFAULT_CONFIG_PATH)
        return cls(
            identity_registry=identity_registry,
            catalog=catalog,
            providers=providers,
            credential_provider=credential_provider,
            now_fn=now_fn,
        )

    # ---- 身份读取（只读） ----

    def _get_profile(self, worker_id):
        if self.identity_registry is None:
            raise ModelError(
                REASON_WORKER_NOT_FOUND,
                "身份注册表未装配，无法读取 Worker：%r" % (worker_id,),
                worker_id=worker_id,
            )
        try:
            return self.identity_registry.get(worker_id)
        except IdentityError as exc:
            raise ModelError(
                REASON_WORKER_NOT_FOUND,
                "身份不存在或不可读：%r" % (worker_id,),
                worker_id=worker_id,
                cause=exc.reason,
            ) from None

    # ---- 模型解析（M6 可替换入口） ----

    def resolve_models(self, worker_id):
        profile = self._get_profile(worker_id)
        raw = profile.attributes.get("model")
        if raw is None or not isinstance(raw, list):
            raise ModelPermissionDenied(
                REASON_MODEL_ATTRIBUTE_MISSING,
                "身份缺少合法 model 属性（应为模型标识列表）",
                worker_id=worker_id,
            )
        if not raw:
            raise ModelPermissionDenied(
                REASON_EMPTY_MODEL_LIST,
                "身份 model 属性为空（无可用模型）",
                worker_id=worker_id,
            )
        for item in raw:
            if not isinstance(item, str) or not item.strip():
                raise ModelPermissionDenied(
                    REASON_MODEL_ATTRIBUTE_MISSING,
                    "身份 model 属性含非法模型标识：%r" % (item,),
                    worker_id=worker_id,
                )
        resolved = self.catalog.resolve(raw)
        if not resolved:
            raise ModelError(
                REASON_MODEL_NOT_FOUND,
                "身份声明的模型均不在模型目录中",
                worker_id=worker_id,
                models=list(raw),
            )
        return resolved

    def available_model_ids(self, worker_id):
        return [spec.model_id for spec in self.resolve_models(worker_id)]

    # ---- 拒绝留证 ----

    def _record_denial(
        self,
        profile,
        reason,
        message,
        model_id,
        operation,
        project,
        task_id,
        rule=None,
    ):
        evidence_ref = _new_id(EVIDENCE_ID_PREFIX)
        record = {
            "denial_id": _new_id(DENIAL_ID_PREFIX),
            "at": self.clock(),
            "reason": reason,
            "message": message,
            "object": {
                "type": "model",
                "id": model_id,
                "version": self.catalog.version,
            },
            "requested_scope": {
                "model": model_id,
                "operation": operation,
                "project": project,
                "task_id": task_id,
            },
            "basis": {
                "object": {
                    "type": "identity",
                    "id": profile.worker_id,
                    "version": profile.schema_version,
                },
                "attribute": "permission",
                "rule": rule or _DEFAULT_PERMISSION_RULE,
                "evidence_ref": evidence_ref,
            },
            "evidence_ref": evidence_ref,
            "worker_id": profile.worker_id,
            "task_id": task_id,
            "project": project,
        }
        self.denial_ledger.append(record)
        return record

    def _deny(
        self,
        profile,
        reason,
        message,
        model_id,
        operation,
        project,
        task_id,
        exc_cls=ModelPermissionDenied,
        rule=None,
    ):
        denial = self._record_denial(
            profile,
            reason,
            message,
            model_id,
            operation,
            project,
            task_id,
            rule=rule,
        )
        raise exc_cls(
            reason,
            message,
            denial_id=denial["denial_id"],
            evidence_ref=denial["evidence_ref"],
            worker_id=profile.worker_id,
        )

    # ---- 调用记账 ----

    def _build_call_record(
        self,
        profile,
        spec,
        task_id,
        project,
        status,
        input_tokens,
        output_tokens,
        duration_ms,
    ):
        input_price = float(spec.input_price)
        output_price = float(spec.output_price)
        cost = round(
            input_tokens / 1000.0 * input_price
            + output_tokens / 1000.0 * output_price,
            COST_PRECISION,
        )
        return {
            "call_id": _new_id(CALL_ID_PREFIX),
            "at": self.clock(),
            "status": status,
            "model": spec.model_id,
            "provider": spec.provider,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "input_price": input_price,
            "output_price": output_price,
            "unit": PRICE_UNIT,
            "cost": cost,
            "duration_ms": duration_ms,
            "task_id": task_id,
            "worker_id": profile.worker_id,
            "project": project,
            "evidence_ref": _new_id(EVIDENCE_ID_PREFIX),
        }

    @staticmethod
    def _parse_provider_response(response):
        if isinstance(response, dict):
            result = response.get("result")
            input_tokens = response.get("input_tokens")
            output_tokens = response.get("output_tokens")
        else:
            result = getattr(response, "result", None)
            input_tokens = getattr(response, "input_tokens", None)
            output_tokens = getattr(response, "output_tokens", None)
        if not isinstance(result, str):
            raise ValueError("provider 返回值缺少字符串 result")
        for field, value in (
            ("input_tokens", input_tokens),
            ("output_tokens", output_tokens),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("provider 返回的 %s 必须为非负整数" % field)
        return result, input_tokens, output_tokens

    # ---- 调用主链路 ----

    def invoke(
        self,
        worker_id,
        model_id,
        prompt,
        *,
        operation=DEFAULT_OPERATION,
        project=None,
        task_id=None,
        timeout=None
    ):
        profile = self._get_profile(worker_id)
        if not isinstance(prompt, str) or not prompt.strip():
            raise ModelError(
                REASON_INVALID_INVOCATION, "prompt 必须为非空字符串", worker_id=worker_id
            )
        if not isinstance(operation, str) or not operation.strip():
            raise ModelError(
                REASON_INVALID_INVOCATION,
                "operation 必须为非空字符串",
                worker_id=worker_id,
            )
        if not isinstance(model_id, str) or not re.match(MODEL_ID_PATTERN, model_id):
            raise ModelError(
                REASON_MODEL_NOT_FOUND,
                "未知或非法模型标识：%r" % (model_id,),
                model_id=model_id,
            )
        if project is not None and (
            not isinstance(project, str) or not project.strip()
        ):
            raise ModelError(
                REASON_INVALID_INVOCATION,
                "project 必须为非空字符串或 None",
                project=project,
            )
        if task_id is not None and (not isinstance(task_id, str) or not task_id.strip()):
            raise ModelError(
                REASON_INVALID_INVOCATION,
                "task_id 必须为非空字符串或 None",
                task_id=task_id,
            )
        if timeout is not None and (
            isinstance(timeout, bool) or not _is_number(timeout) or timeout <= 0
        ):
            raise ModelError(
                REASON_INVALID_INVOCATION,
                "timeout 必须为正数或 None",
                timeout=timeout,
            )

        spec = self.catalog.get(model_id)
        if spec is None:
            raise ModelError(
                REASON_MODEL_NOT_FOUND,
                "模型不在目录中：%r" % (model_id,),
                model_id=model_id,
            )

        raw_models = profile.attributes.get("model")
        if raw_models is None or not isinstance(raw_models, list):
            self._deny(
                profile,
                REASON_MODEL_ATTRIBUTE_MISSING,
                "身份缺少合法 model 属性（应为模型标识列表）",
                model_id,
                operation,
                project,
                task_id,
            )
        if not raw_models:
            self._deny(
                profile,
                REASON_EMPTY_MODEL_LIST,
                "身份 model 属性为空（无可用模型）",
                model_id,
                operation,
                project,
                task_id,
            )
        if model_id not in raw_models:
            self._deny(
                profile,
                REASON_MODEL_NOT_GRANTED,
                "请求模型不在身份 model 属性授权集内：%s" % model_id,
                model_id,
                operation,
                project,
                task_id,
            )

        try:
            decision = evaluate_permissions(
                profile.attributes.get("permission"),
                model_id,
                operation=operation,
                project=project,
                task_id=task_id,
            )
        except ModelError:
            raise
        if not decision.allowed:
            self._deny(
                profile,
                decision.reason,
                decision.message,
                model_id,
                operation,
                project,
                task_id,
            )

        credential = None
        validated = False
        try:
            credential = self.credential_provider.issue(
                worker_id=worker_id,
                model_id=model_id,
                project=project,
                task_id=task_id,
            )
            try:
                self.credential_provider.validate(
                    credential, worker_id, model_id, project, task_id
                )
            except ModelCredentialError as exc:
                denial = self._record_denial(
                    profile,
                    exc.reason,
                    exc.message,
                    model_id,
                    operation,
                    project,
                    task_id,
                    rule="short-lived credential window",
                )
                exc.details["denial_id"] = denial["denial_id"]
                exc.details["evidence_ref"] = denial["evidence_ref"]
                exc.denial_id = denial["denial_id"]
                raise
            validated = True

            request = InvocationRequest(
                model_id=model_id,
                prompt=prompt,
                operation=operation,
                project=project,
                task_id=task_id,
            )
            start = time.perf_counter()
            try:
                provider = self.providers.get(spec.provider)
                if provider is None:
                    raise RuntimeError("provider 未装配：%s" % spec.provider)
                response = provider.invoke(request, credential, timeout=timeout)
                elapsed = time.perf_counter() - start
                if timeout is not None and elapsed > timeout:
                    raise TimeoutError("provider call exceeded timeout")
                result_text, input_tokens, output_tokens = self._parse_provider_response(
                    response
                )
            except Exception as exc:  # noqa: BLE001 - provider 边界统一映射与脱敏
                elapsed = time.perf_counter() - start
                duration_ms = round(elapsed * 1000.0, 3)
                reason = (
                    REASON_PROVIDER_TIMEOUT
                    if isinstance(exc, TimeoutError)
                    else REASON_PROVIDER_ERROR
                )
                secret = (
                    credential.reveal()
                    if isinstance(credential, ScopedCredential)
                    else None
                )
                safe_message = redact_secret(str(exc), secret) or reason
                record = self._build_call_record(
                    profile,
                    spec,
                    task_id,
                    project,
                    STATUS_FAILED,
                    0,
                    0,
                    duration_ms,
                )
                self.ledger.append(record)
                logger.warning(
                    "model_call_failed call_id=%s worker_id=%s task_id=%s project=%s "
                    "model=%s reason=%s duration_ms=%.3f evidence_ref=%s",
                    record["call_id"],
                    profile.worker_id,
                    task_id,
                    project,
                    spec.model_id,
                    reason,
                    duration_ms,
                    record["evidence_ref"],
                )
                raise ModelError(
                    reason,
                    "模型调用失败（%s）：%s" % (reason, safe_message),
                    call_id=record["call_id"],
                    evidence_ref=record["evidence_ref"],
                    worker_id=worker_id,
                    model=spec.model_id,
                ) from None

            duration_ms = round(elapsed * 1000.0, 3)
            record = self._build_call_record(
                profile,
                spec,
                task_id,
                project,
                STATUS_COMPLETED,
                input_tokens,
                output_tokens,
                duration_ms,
            )
            self.ledger.append(record)
            logger.info(
                "model_call call_id=%s worker_id=%s task_id=%s project=%s model=%s "
                "status=%s input_tokens=%d output_tokens=%d duration_ms=%.3f "
                "evidence_ref=%s",
                record["call_id"],
                profile.worker_id,
                task_id,
                project,
                spec.model_id,
                STATUS_COMPLETED,
                input_tokens,
                output_tokens,
                duration_ms,
                record["evidence_ref"],
            )
            return InvocationResult(record=record, result=result_text)
        finally:
            if credential is not None:
                try:
                    if validated:
                        self.credential_provider.consume(credential)
                    else:
                        self.credential_provider.revoke(credential)
                except Exception:  # noqa: BLE001 - 收尾吊销不影响主结果/异常
                    pass

    # ---- 账本查询与导出 ----

    def list_records(self):
        return self.ledger.list_records()

    def iter_records(self):
        return self.ledger.iter_records()

    def get_record(self, call_id):
        return self.ledger.get(call_id)

    def list_denials(self):
        return self.denial_ledger.list_denials()

    def get_denial(self, denial_id):
        return self.denial_ledger.get(denial_id)

    def export(self):
        records = self.ledger.list_records()
        return {
            "schema_version": SCHEMA_VERSION,
            "count": len(records),
            "records": records,
            "denials": self.denial_ledger.list_denials(),
        }