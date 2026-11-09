import io
import json

from pamha_core.inference import (
    GenerationResult,
    HealthChecker,
    MetricsRegistry,
    Principal,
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


def _app(*, quota=None):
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
        DummyEngine(),
        DummyManager(),
        lambda raw: principal if raw == "valid" else None,
        guard,
        health=health,
        metrics=metrics,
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
