import io
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from pamha_core.inference import (
    GenerationRequest,
    GenerationResult,
    HealthChecker,
    InferenceContext,
    MetricsRegistry,
    Principal,
    RegistryInferenceService,
    RequestGuard,
    TenantManager,
    TenantQuota,
    create_inference_wsgi_app,
)


class DummyEngine:
    device = "cpu"
    precision = "fp32"

    def generate(self, prompt, *, model_id, model_version, manager, options):
        return GenerationResult(
            text=prompt + " generated",
            prompt=prompt,
            prompt_tokens=[1, 2],
            generated_tokens=[3],
            model_id=model_id,
            model_version=model_version,
        )


class DummyTokenizer:
    def encode(self, prompt, *, add_bos=True, add_eos=False):
        return list(prompt)


class DummyManager:
    class Registry:
        def active_version(self, model_id):
            return "1.0.0" if model_id == "pamha-core" else None

    def __init__(self):
        self.registry = self.Registry()

    def load(self, model_id, model_version, *, device, precision):
        return type(
            "Loaded",
            (),
            {
                "tokenizer": DummyTokenizer(),
                "manifest": {"context_length": 4096},
            },
        )()


def _call(app, *, path="/v1/generations", method="POST", payload=None, key="valid"):
    body = b"" if payload is None else json.dumps(payload).encode()
    captured = {}

    def start_response(status, headers):
        captured["status"] = status
        captured["headers"] = dict(headers)

    environ = {
        "PATH_INFO": path,
        "REQUEST_METHOD": method,
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": str(len(body)),
        "HTTP_AUTHORIZATION": f"Bearer {key}",
        "wsgi.input": io.BytesIO(body),
    }
    response = b"".join(app(environ, start_response))
    return captured, response


def _app(*, quota=None, engine=None, authenticate=None, rate_limiter=None):
    tenant_manager = TenantManager()
    tenant_manager.register_tenant(
        "tenant-a",
        name="Tenant A",
        permissions={"inference:generate", "inference:metrics:read"},
        model_access={"pamha-core"},
    )
    principal = Principal(
        tenant_id="tenant-a",
        subject="service-key",
        permissions=("inference:generate", "inference:metrics:read"),
    )
    guard = RequestGuard(tenant_manager, quota or TenantQuota())
    metrics = MetricsRegistry()
    health = HealthChecker()
    health.set_model_status("pamha-core", "active", required=True)
    app = create_inference_wsgi_app(
        engine or DummyEngine(),
        DummyManager(),
        authenticate if authenticate is not None else (
            lambda raw: principal if raw == "valid" else None
        ),
        guard,
        health=health,
        metrics=metrics,
        rate_limiter=rate_limiter,
    )
    return app, metrics


def test_wsgi_generation_authenticates_authorizes_and_returns_no_prompt_metrics():
    app, metrics = _app()
    status, body = _call(app, payload={
        "model_id": "pamha-core",
        "model_version": "1.0.0",
        "prompt": "private text",
        "options": {"max_new_tokens": 1, "greedy": True},
    })

    assert status["status"].startswith("200")
    result = json.loads(body)
    assert result["text"] == "private text generated"
    assert result["input_tokens"] == 2
    assert result["output_tokens"] == 1
    assert result["request_id"] == status["headers"]["X-Request-ID"]
    assert "private text" not in metrics.render_prometheus()


def test_wsgi_generation_fails_closed_when_shared_limiter_is_unavailable():
    class FailingLimiter:
        def check(self, _tenant_id):
            raise OSError("database unavailable")

    app, _ = _app(rate_limiter=FailingLimiter())
    response, body = _call(app, payload={
        "model_id": "pamha-core",
        "model_version": "1.0.0",
        "prompt": "private text",
        "options": {"max_new_tokens": 1, "greedy": True},
    })

    assert response["status"].startswith("503 ")
    assert json.loads(body)["error"] == "rate_limiter_unavailable"


def test_wsgi_authentication_dependency_failure_is_not_reported_as_unauthorized():
    def unavailable(_token):
        raise RuntimeError("authentication dependency unavailable")

    app, _ = _app(authenticate=unavailable)
    with pytest.raises(RuntimeError, match="authentication dependency unavailable"):
        _call(app, payload={})


def test_internal_inference_contract_uses_shared_registry_gateway():
    tenant_manager = TenantManager()
    tenant_manager.register_tenant(
        "tenant-a",
        name="Tenant A",
        permissions={"inference:generate"},
        model_access={"pamha-core"},
    )
    principal = Principal(
        tenant_id="tenant-a",
        subject="reasoning-service",
        permissions=("inference:generate",),
    )
    service = RegistryInferenceService(
        DummyEngine(),
        DummyManager(),
        RequestGuard(tenant_manager),
    )

    result = service.generate(
        InferenceContext(
            principal=principal,
            request_id="internal-request-1",
            caller="mental_health_reasoning",
            purpose="mental_health_reasoning",
        ),
        GenerationRequest(
            prompt="evidence-bound internal request",
            model_id="pamha-core",
            model_version="1.0.0",
        ),
    )

    assert result.model_id == "pamha-core"
    assert result.text == "evidence-bound internal request generated"


def test_wsgi_rejects_bad_auth_model_access_and_generation_over_limit():
    app, _ = _app(quota=TenantQuota(max_generation_tokens=2))
    payload = {
        "model_id": "pamha-core",
        "model_version": "1.0.0",
        "prompt": "hello",
        "options": {"max_new_tokens": 3},
    }
    status, body = _call(app, payload=payload, key="invalid")
    assert status["status"].startswith("401")
    assert json.loads(body)["error"] == "unauthorized"

    payload["options"]["max_new_tokens"] = 1
    payload["model_id"] = "ungranted-model"
    status, body = _call(app, payload=payload)
    assert status["status"].startswith("403")
    assert json.loads(body)["error"] == "forbidden"

    payload["model_id"] = "pamha-core"
    payload["options"]["max_new_tokens"] = 3
    status, body = _call(app, payload=payload)
    assert status["status"].startswith("422")
    assert json.loads(body)["error"] == "generation_limit_exceeded"


def test_wsgi_enforces_tenant_prompt_token_limit():
    app, _ = _app(quota=TenantQuota(max_prompt_tokens=4))
    status, body = _call(app, payload={
        "model_id": "pamha-core",
        "model_version": "1.0.0",
        "prompt": "longer than four tokens",
    })
    assert status["status"].startswith("422")
    assert json.loads(body)["error"] == "prompt_limit_exceeded"


def test_wsgi_applies_per_tenant_process_local_rate_limit():
    app, _ = _app(quota=TenantQuota(max_requests_per_minute=1))
    payload = {
        "model_id": "pamha-core",
        "model_version": "1.0.0",
        "prompt": "hello",
        "options": {"max_new_tokens": 1},
    }
    first_status, _ = _call(app, payload=payload)
    second_status, second_body = _call(app, payload=payload)
    assert first_status["status"].startswith("200")
    assert second_status["status"].startswith("429")
    assert json.loads(second_body)["error"] == "request_limit_exceeded"


def test_wsgi_returns_429_when_tenant_concurrency_limit_is_reached():
    started = threading.Event()
    release = threading.Event()

    class BlockingEngine(DummyEngine):
        def generate(self, prompt, *, model_id, model_version, manager, options):
            started.set()
            if not release.wait(timeout=2):
                raise TimeoutError("test generation was not released")
            return super().generate(
                prompt,
                model_id=model_id,
                model_version=model_version,
                manager=manager,
                options=options,
            )

    app, _ = _app(
        quota=TenantQuota(
            max_requests_per_minute=60,
            max_concurrent_requests=1,
            max_prompt_tokens=100,
            max_generation_tokens=100,
            queue_capacity=1,
            timeout_seconds=0.02,
        ),
        engine=BlockingEngine(),
    )
    payload = {
        "model_id": "pamha-core",
        "model_version": "1.0.0",
        "prompt": "hello",
        "options": {"max_new_tokens": 1},
    }

    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(_call, app, payload=payload)
        try:
            assert started.wait(timeout=1)
            second_status, second_body = _call(app, payload=payload)
            assert second_status["status"].startswith("429")
            assert json.loads(second_body)["error"] == "request_limit_exceeded"
        finally:
            release.set()
        first_status, _ = first.result(timeout=2)

    assert first_status["status"].startswith("200")


def test_wsgi_rejects_nonstandard_json_numbers_and_duplicate_keys():
    app, _ = _app()
    body = b'{"model_id":"pamha-core","model_version":"1","prompt":"hello","options":{"temperature":NaN}}'
    captured = {}

    def start_response(status, headers):
        captured["status"] = status

    response = b"".join(app({
        "PATH_INFO": "/v1/generations",
        "REQUEST_METHOD": "POST",
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": str(len(body)),
        "HTTP_AUTHORIZATION": "Bearer valid",
        "wsgi.input": io.BytesIO(body),
    }, start_response))
    assert captured["status"].startswith("422")
    assert json.loads(response)["error"] == "invalid_request"

    duplicate_body = b'{"model_id":"pamha-core","model_id":"other","model_version":"1","prompt":"hello"}'
    response = b"".join(app({
        "PATH_INFO": "/v1/generations",
        "REQUEST_METHOD": "POST",
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": str(len(duplicate_body)),
        "HTTP_AUTHORIZATION": "Bearer valid",
        "wsgi.input": io.BytesIO(duplicate_body),
    }, start_response))
    assert captured["status"].startswith("422")
    assert json.loads(response)["error"] == "invalid_request"

    status, body = _call(app, payload={
        "model_id": "pamha-core",
        "model_version": "1.0.0",
        "prompt": "hello",
        "options": {"greedy": "false"},
    })
    assert status["status"].startswith("422")
    assert json.loads(body)["error"] == "invalid_request"


def test_wsgi_health_checks_are_bounded_and_metrics_require_auth():
    app, _ = _app()
    status, body = _call(app, path="/health/live", method="GET", key="")
    assert status["status"].startswith("200")
    assert json.loads(body) == {"status": "ok", "checks": {"process": "ok"}}

    status, body = _call(app, path="/health/ready", method="GET", key="")
    assert status["status"].startswith("200")
    assert json.loads(body) == {"status": "ok"}

    status, body = _call(app, path="/openapi.json", method="GET", key="")
    assert status["status"].startswith("200")
    assert json.loads(body)["openapi"] == "3.1.0"

    status, _ = _call(app, path="/metrics", method="GET", key="invalid")
    assert status["status"].startswith("401")
    status, body = _call(app, path="/metrics", method="GET")
    assert status["status"].startswith("200")
    assert "tenant_id=" not in body.decode()
