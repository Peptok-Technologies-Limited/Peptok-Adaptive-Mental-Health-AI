import io
import json
import sys
import types

import pytest

from pamha_core import deployment
from pamha_core.idempotency import SQLiteIdempotencyStore
from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.api import EngineOperation, create_engine_wsgi_app
from pamha_core.intelligence.contracts import EngineResponse, EngineResponseStatus
from pamha_core.intelligence.orchestration import (
	IntelligenceRequestOrchestrator,
	OperationPolicy,
)
from pamha_core.secrets import EnvironmentSecretProvider

TENANT = "tenant:platform-infrastructure"
SUBJECT = "subject:platform-infrastructure"
CONSENT = "consent:platform-infrastructure"
SCOPE = "engine:invoke"
PATH = "/v1/engines/test_engine/run"


class Consent:
	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		return tenant_id == TENANT and subject_ref == SUBJECT and consent_ref == CONSENT


def _request(app, data, *, key=None, request_id="request-platform-infrastructure"):
	payload = {
		"contract_version": "v1",
		"subject_ref": SUBJECT,
		"consent_ref": CONSENT,
		"data": data,
	}
	body = json.dumps(payload).encode("utf-8")
	environ = {
		"PATH_INFO": PATH,
		"REQUEST_METHOD": "POST",
		"CONTENT_TYPE": "application/json",
		"CONTENT_LENGTH": str(len(body)),
		"HTTP_AUTHORIZATION": "Bearer token",
		"HTTP_X_CORRELATION_ID": request_id,
		"wsgi.input": io.BytesIO(body),
	}
	if key is not None:
		environ["HTTP_IDEMPOTENCY_KEY"] = key
	captured = {}

	def start_response(status, headers):
		captured["status"] = status
		captured["headers"] = dict(headers)

	captured["body"] = b"".join(app(environ, start_response))
	captured["json"] = json.loads(captured["body"])
	return captured


def _principal(token):
	assert token == "token"
	return TenantPrincipal(TENANT, "integration:platform-infrastructure", frozenset({SCOPE}))


def _response(context, result=None):
	return EngineResponse(
		"test_engine",
		context.request_id,
		EngineResponseStatus.COMPLETED,
		{"result": "ok"} if result is None else result,
	)


def test_engine_operation_schema_is_enforced_before_handler_execution():
	calls = []
	operation = EngineOperation(
		PATH,
		"test_engine",
		SCOPE,
		"pamha.test",
		lambda context, data: calls.append(data) or _response(context),
		consent_verifier=Consent(),
		request_data_schema={
			"type": "object",
			"properties": {"question": {"type": "string"}},
			"required": ["question"],
			"additionalProperties": False,
		},
	)
	app = create_engine_wsgi_app([operation], _principal)

	invalid = _request(app, {"question": 7})
	valid = _request(app, {"question": "How have you been?"})

	assert invalid["status"].startswith("422 ")
	assert invalid["json"]["error"] == "invalid_operation_data"
	assert "7" not in invalid["body"].decode()
	assert valid["status"].startswith("200 ")
	assert calls == [{"question": "How have you been?"}]


def test_engine_operation_deadline_returns_gateway_timeout():
	now = [0.0]

	def handler(context, _data):
		assert context.remaining_seconds(now=now[0]) == 1
		now[0] = 2.0
		return _response(context)

	operation = EngineOperation(
		PATH,
		"test_engine",
		SCOPE,
		"pamha.test",
		handler,
		consent_verifier=Consent(),
		execution_policy=OperationPolicy(timeout_seconds=1),
	)
	app = create_engine_wsgi_app(
		[operation],
		_principal,
		orchestrator=IntelligenceRequestOrchestrator(
			clock=lambda: now[0],
			sleep=lambda _seconds: None,
		),
	)

	response = _request(app, {})

	assert response["status"].startswith("504 ")
	assert response["json"]["error"] == "operation_timeout"


def test_idempotent_engine_retries_and_replays_completed_response(tmp_path, monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "test")
	calls = []

	def handler(context, _data):
		calls.append(True)
		if len(calls) == 1:
			raise ConnectionError("temporary dependency failure")
		return _response(context)

	operation = EngineOperation(
		PATH,
		"test_engine",
		SCOPE,
		"pamha.test",
		handler,
		consent_verifier=Consent(),
		execution_policy=OperationPolicy(max_retries=1, retry_safe=True),
		idempotency_enabled=True,
	)
	app = create_engine_wsgi_app(
		[operation],
		_principal,
		idempotency_store=SQLiteIdempotencyStore(tmp_path / "idempotency.sqlite3"),
		orchestrator=IntelligenceRequestOrchestrator(sleep=lambda _seconds: None),
	)

	first = _request(app, {"value": "same"}, key="request-key-004")
	replayed = _request(
		app, {"value": "same"}, key="request-key-004",
		request_id="request-platform-replay",
	)
	conflict = _request(
		app, {"value": "different"}, key="request-key-004",
		request_id="request-platform-conflict",
	)

	assert first["status"].startswith("200 ")
	assert replayed["status"].startswith("200 ")
	assert replayed["json"]["request_id"] == "request-platform-replay"
	assert len(calls) == 2
	assert conflict["status"].startswith("409 ")


def test_retry_policy_requires_idempotency_for_post_operations():
	with pytest.raises(ValueError, match="enable idempotency"):
		EngineOperation(
			PATH,
			"test_engine",
			SCOPE,
			"pamha.test",
			lambda context, _data: _response(context),
			consent_verifier=Consent(),
			execution_policy=OperationPolicy(max_retries=1, retry_safe=True),
		)


def test_deployment_factory_receives_settings_and_secret_provider(monkeypatch):
	captured = {}
	module = types.ModuleType("test_deployment_factory")

	def build_application(*, settings, secrets):
		captured["settings"] = settings
		captured["secret"] = secrets.get_secret("SIGNING_KEY")
		return lambda _environ, _start_response: []

	module.build_application = build_application
	monkeypatch.setitem(sys.modules, "test_deployment_factory", module)
	monkeypatch.setattr(deployment, "configure_platform_logging", lambda: None)
	monkeypatch.setattr(deployment, "configure_structured_logging", lambda **_kwargs: None)

	class Secrets:
		def get_secret(self, name):
			assert name == "SIGNING_KEY"
			return "test-secret"

	application = deployment.create_application(
		"test_deployment_factory:build_application",
		secrets=Secrets(),
	)

	assert callable(application)
	assert captured["settings"].api_version == "v1"
	assert captured["secret"] == "test-secret"


def test_deployment_factory_path_must_be_explicit_and_valid():
	with pytest.raises(ValueError, match="PAMHA_DEPLOYMENT_FACTORY"):
		deployment.create_application(factory_path="invalid path")


def test_environment_secret_provider_returns_only_explicitly_requested_values():
	provider = EnvironmentSecretProvider({
		"PAMHA_SECRET_SIGNING_KEY": "test-key",
	})

	assert provider.get_secret("SIGNING_KEY") == "test-key"
	with pytest.raises(KeyError, match="MISSING_KEY"):
		provider.get_secret("MISSING_KEY")
