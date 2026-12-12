import io
import json
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.api import EngineOperation, create_engine_wsgi_app
from pamha_core.intelligence.contracts import (
	EngineResponse,
	EngineResponseStatus,
)
from pamha_core.intelligence.engines import (
	AssessmentIntelligenceEngine,
	ClinicalEngine,
	EmotionEngine,
	EnterpriseEngine,
	LongitudinalIntelligenceEngine,
	MentalHealthKnowledgeEngine,
	ReasoningEngine,
	RecommendationIntelligenceEngine,
	RiskIntelligenceEngine,
	SocialSupportEngine,
)
from pamha_core.intelligence.runtime import (
	ENGINE_IDS,
	create_intelligence_wsgi_app,
	create_pamha_platform_wsgi_app,
)
from pamha_core.rate_limit import RateLimitDecision
from pamha_core.state import LongitudinalStateModel

TENANT = "tenant:engine-api"
SUBJECT = "subject:engine-api"
CONSENT = "consent:engine-api"
PURPOSE = "pamha.reasoning"
SCOPE = "reasoning:analyze"


class Consent:
	def __init__(self, authorized=True):
		self.authorized = authorized
		self.calls = []

	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		self.calls.append((tenant_id, subject_ref, consent_ref, purpose))
		return self.authorized


def _principal(*scopes):
	return TenantPrincipal(TENANT, "integration:engine-api", frozenset(scopes))


def _operation(handler, consent=None):
	return EngineOperation(
		path="/v1/reasoning/analyses",
		engine_id="mental_health_reasoning",
		required_scope=SCOPE,
		purpose=PURPOSE,
		handler=handler,
		consent_verifier=consent or Consent(),
	)


def _request(
	app, payload, *, path="/v1/reasoning/analyses", request_id="request:engine-api",
):
	body = json.dumps(payload).encode("utf-8")
	response = {}

	def start_response(status, headers):
		response["status"] = status
		response["headers"] = dict(headers)

	result = app({
		"PATH_INFO": path,
		"REQUEST_METHOD": "POST",
		"CONTENT_TYPE": "application/json",
		"CONTENT_LENGTH": str(len(body)),
		"HTTP_AUTHORIZATION": "Bearer test-token",
		"HTTP_X_CORRELATION_ID": request_id,
		"wsgi.input": io.BytesIO(body),
	}, start_response)
	response["body"] = json.loads(b"".join(result))
	return response


def _payload():
	return {
		"contract_version": "v1",
		"subject_ref": SUBJECT,
		"consent_ref": CONSENT,
		"data": {"observations": []},
	}


def test_authenticated_subject_route_verifies_scope_consent_and_version():
	consent = Consent()
	contexts = []

	def handler(context, data):
		contexts.append((context, data))
		return EngineResponse(
			engine_id="mental_health_reasoning",
			request_id=context.request_id,
			status=EngineResponseStatus.INSUFFICIENT_EVIDENCE,
			result={"missing_information": ["context"]},
		)

	app = create_engine_wsgi_app(
		[_operation(handler, consent)],
		lambda token: _principal(SCOPE),
	)
	response = _request(app, _payload())

	assert response["status"].startswith("200 ")
	assert response["body"]["contract_version"] == "v1"
	assert response["body"]["request_id"] == "request:engine-api"
	assert contexts[0][0].tenant_id == TENANT
	assert contexts[0][1] == {"observations": []}
	assert consent.calls == [(TENANT, SUBJECT, CONSENT, PURPOSE)]


def test_engine_api_rejects_missing_scope_and_revoked_consent():
	consent = Consent(authorized=False)
	called = []
	app = create_engine_wsgi_app(
		[_operation(lambda context, data: called.append(True), consent)],
		lambda token: _principal(),
	)

	missing_scope = _request(app, _payload())
	app = create_engine_wsgi_app(
		[_operation(lambda context, data: called.append(True), consent)],
		lambda token: _principal(SCOPE),
	)
	revoked_consent = _request(app, _payload())

	assert missing_scope["status"].startswith("403 ")
	assert revoked_consent["status"].startswith("403 ")
	assert called == []
	assert consent.calls == [(TENANT, SUBJECT, CONSENT, PURPOSE)]


def test_engine_api_audits_authorization_and_processing_without_request_data():
	class AuditSink:
		def __init__(self):
			self.events = []

		def record(self, event):
			self.events.append(event)

	sink = AuditSink()
	app = create_engine_wsgi_app(
		[_operation(lambda context, data: EngineResponse(
			"mental_health_reasoning",
			context.request_id,
			EngineResponseStatus.COMPLETED,
			{"result": "bounded"},
		))],
		lambda token: _principal(SCOPE),
		audit_sink=sink,
	)

	response = _request(app, _payload())

	assert response["status"].startswith("200 ")
	assert [(event.action, event.decision) for event in sink.events] == [
		("authorization", "allowed"),
		("processing", "started"),
		("processing", "completed"),
	]
	assert all(event.tenant_id == TENANT for event in sink.events)
	assert all(event.subject_ref == SUBJECT for event in sink.events)


def test_engine_api_fails_closed_when_authorization_audit_cannot_be_written():
	class UnavailableAuditSink:
		def record(self, event):
			raise RuntimeError("audit backend unavailable")

	called = []
	app = create_engine_wsgi_app(
		[_operation(lambda context, data: called.append(True))],
		lambda token: _principal(SCOPE),
		audit_sink=UnavailableAuditSink(),
	)

	response = _request(app, _payload())

	assert response["status"].startswith("503 ")
	assert response["body"]["error"] == "audit_unavailable"
	assert called == []


def test_hosted_engine_api_requires_durable_security_audit_sink(monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")
	host_consent = SimpleNamespace(
		host_authoritative=True,
		is_authorized=lambda *args: True,
	)
	with pytest.raises(ValueError, match="durable audit sink"):
		create_engine_wsgi_app(
			[_operation(lambda context, data: None, host_consent)],
			lambda token: _principal(SCOPE),
		)


def test_engine_api_requires_consent_verifier_for_subject_routes():
	with pytest.raises(ValueError, match="consent verifier"):
		EngineOperation(
			"/v1/reasoning/analyses",
			"mental_health_reasoning",
			SCOPE,
			PURPOSE,
			lambda context, data: None,
		)


def test_engine_api_rejects_tenant_body_fields_and_reports_unavailable():
	operation = _operation(lambda context, data: EngineResponse(
		"mental_health_reasoning",
		context.request_id,
		EngineResponseStatus.UNAVAILABLE,
		{},
	))
	app = create_engine_wsgi_app([operation], lambda token: _principal(SCOPE))
	payload = _payload()
	payload["tenant_id"] = TENANT

	invalid = _request(app, payload)
	nested_tenant = _request(app, {
		**_payload(),
		"data": {"record": {"tenant_id": TENANT}},
	})
	unavailable = _request(app, _payload())

	assert invalid["status"].startswith("422 ")
	assert nested_tenant["status"].startswith("422 ")
	assert unavailable["status"].startswith("503 ")
	assert unavailable["body"]["status"] == "unavailable"


def test_engine_api_rejects_duplicate_routes_and_mismatched_response():
	operation = _operation(lambda context, data: EngineResponse(
		"mental_health_reasoning",
		"wrong-request",
		EngineResponseStatus.COMPLETED,
		{},
	))
	with pytest.raises(ValueError, match="unique"):
		create_engine_wsgi_app(
			[operation, operation], lambda token: _principal(SCOPE),
		)
	app = create_engine_wsgi_app([operation], lambda token: _principal(SCOPE))

	response = _request(app, _payload())

	assert response["status"].startswith("500 ")
	assert response["body"]["error"] == "invalid_engine_response"


def test_engine_openapi_lists_exact_routes_scopes_and_consent_purpose():
	app = create_engine_wsgi_app(
		[_operation(lambda context, data: None, Consent())],
		lambda token: _principal(SCOPE),
	)
	response = {}

	def start_response(status, headers):
		response["status"] = status

	body = app({
		"PATH_INFO": "/v1/engine-openapi.json",
		"REQUEST_METHOD": "GET",
		"wsgi.input": io.BytesIO(b""),
		"CONTENT_LENGTH": "0",
	}, start_response)
	spec = json.loads(b"".join(body))

	assert response["status"].startswith("200 ")
	operation = spec["paths"]["/v1/reasoning/analyses"]["post"]
	assert operation["x-required-scope"] == SCOPE
	assert operation["x-consent-purpose"] == PURPOSE
	assert operation["security"] == [{"bearerAuth": []}]
	Draft202012Validator.check_schema(spec["components"]["schemas"]["EngineResponse"])
	assert "escalation_required" in (
		spec["components"]["schemas"]["EngineResponse"]["properties"]["status"]["enum"]
	)


def test_runtime_requires_and_mounts_all_ten_engine_boundaries():
	class Engine:
		def __init__(self, engine_id):
			self.engine_id = engine_id

		def operations(self):
			return (EngineOperation(
				path=f"/v1/engines/{self.engine_id}/run",
				engine_id=self.engine_id,
				required_scope="engines:invoke",
				purpose="pamha.engine",
				handler=lambda context, data: EngineResponse(
					self.engine_id, context.request_id,
					EngineResponseStatus.COMPLETED, {"active": True},
				),
				subject_scoped=False,
			),)

	engines = {engine_id: Engine(engine_id) for engine_id in ENGINE_IDS}
	with pytest.raises(ValueError, match="exactly the ten"):
		create_intelligence_wsgi_app(
			{engine_id: engine for engine_id, engine in engines.items() if engine_id != "assessment"},
			lambda token: _principal("engines:invoke"),
		)
	app = create_intelligence_wsgi_app(
		engines, lambda token: _principal("engines:invoke"),
	)

	response = _request(app, {
		"contract_version": "v1",
		"data": {},
	}, path="/v1/engines/assessment/run")

	assert response["status"].startswith("200 ")


def test_platform_runtime_requires_all_core_service_mounts():
	def service_app(environ, start_response):
		start_response("200 OK", [])
		return [b"{}"]

	engines = {engine_id: SimpleNamespace(operations=lambda: ()) for engine_id in ENGINE_IDS}
	with pytest.raises(ValueError, match="memory"):
		create_pamha_platform_wsgi_app(
			engines,
			{
				"commercial": service_app,
				"employer_insights": service_app,
				"inference": service_app,
				"engines": service_app,
				"insights": service_app,
				"knowledge": service_app,
				"recommendations": service_app,
				"scores": service_app,
			},
			lambda token: _principal("engine:invoke"),
		)


def test_platform_runtime_routes_required_services_through_their_mounts():
	received_paths = []

	def service_app(environ, start_response):
		received_paths.append(environ["PATH_INFO"])
		start_response("200 OK", [("Content-Type", "application/json")])
		return [b'{"ok":true}']

	class Engine:
		def __init__(self, engine_id):
			self.engine_id = engine_id

		def operations(self):
			return (EngineOperation(
				path=f"/v1/engines/{self.engine_id}/run",
				engine_id=self.engine_id,
				required_scope="engine:invoke",
				purpose="pamha.test",
				handler=lambda context, _data: EngineResponse(
					self.engine_id, context.request_id,
					EngineResponseStatus.COMPLETED, {},
				),
				subject_scoped=False,
			),)

	app = create_pamha_platform_wsgi_app(
		{engine_id: Engine(engine_id) for engine_id in ENGINE_IDS},
		{
			"commercial": service_app,
			"employer_insights": service_app,
			"inference": service_app,
			"engines": service_app,
			"insights": service_app,
			"knowledge": service_app,
			"memory": service_app,
			"recommendations": service_app,
			"scores": service_app,
		},
		lambda token: _principal("engine:invoke"),
	)
	response = _request(
		app, {"calculate": True}, path="/v1/scores/calculate",
	)

	assert response["status"].startswith("200 ")
	assert response["body"] == {"ok": True}
	memory_response = _request(app, {}, path="/v1/memory/snapshots")
	assert memory_response["status"].startswith("200 ")
	assert memory_response["body"] == {"ok": True}
	insights_response = _request(app, {}, path="/v1/enterprise-insights")
	assert insights_response["status"].startswith("200 ")
	assert insights_response["body"] == {"ok": True}
	assert received_paths == [
		"/v1/scores/calculate",
		"/v1/memory/snapshots",
		"/v1/enterprise-insights",
	]


def test_platform_runtime_shares_limiter_with_intelligence_routes():
	class SharedLimiter:
		distributed = True

		def __init__(self):
			self.tenants = []

		def check(self, tenant_id):
			self.tenants.append(tenant_id)
			return RateLimitDecision(True)

	class Engine:
		def __init__(self, engine_id):
			self.engine_id = engine_id

		def operations(self):
			return (EngineOperation(
				path=f"/v1/engines/{self.engine_id}/run",
				engine_id=self.engine_id,
				required_scope="engine:invoke",
				purpose="pamha.test",
				handler=lambda context, _data: EngineResponse(
					self.engine_id, context.request_id,
					EngineResponseStatus.COMPLETED, {},
				),
				subject_scoped=False,
			),)

	limiter = SharedLimiter()

	def service_app(_environ, start_response):
		start_response("200 OK", [])
		return [b"{}"]

	app = create_pamha_platform_wsgi_app(
		{engine_id: Engine(engine_id) for engine_id in ENGINE_IDS},
		{
			"commercial": service_app,
			"employer_insights": service_app,
			"inference": service_app,
			"engines": service_app,
			"insights": service_app,
			"knowledge": service_app,
			"memory": service_app,
			"recommendations": service_app,
			"scores": service_app,
		},
		lambda _token: _principal("engine:invoke"),
		rate_limiter=limiter,
	)

	response = _request(
		app, {"contract_version": "v1", "data": {}},
		path="/v1/engines/assessment/run",
	)

	assert response["status"].startswith("200 ")
	assert limiter.tenants == [TENANT]


def test_platform_runtime_builds_mounted_apis_with_the_same_limiter(monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "testing")
	constructed_with = {}
	requested_tenants = []

	class SharedLimiter:
		distributed = True

		def check(self, tenant_id):
			requested_tenants.append(tenant_id)
			return RateLimitDecision(True)

	class Engine:
		def __init__(self, engine_id):
			self.engine_id = engine_id

		def operations(self):
			return (EngineOperation(
				path=f"/v1/engines/{self.engine_id}/run",
				engine_id=self.engine_id,
				required_scope="engine:invoke",
				purpose="pamha.test",
				handler=lambda context, _data: EngineResponse(
					self.engine_id, context.request_id,
					EngineResponseStatus.COMPLETED, {},
				),
				subject_scoped=False,
			),)

	def app_factory(service_id):
		def build(*, rate_limiter):
			constructed_with[service_id] = rate_limiter

			def service(_environ, start_response):
				decision = rate_limiter.check(TENANT)
				start_response(
					"200 OK" if decision.allowed else "429 Too Many Requests",
					[],
				)
				return [b"{}"]

			return service

		return build

	limiter = SharedLimiter()
	service_ids = (
		"assessments", "commercial", "employer_insights", "inference", "insights",
		"knowledge", "recommendations", "memory", "scores", "verification",
	)
	factories = {
		service_id: app_factory(service_id)
		for service_id in service_ids
	}
	app = create_pamha_platform_wsgi_app(
		{engine_id: Engine(engine_id) for engine_id in ENGINE_IDS},
		{},
		lambda _token: _principal("engine:invoke"),
		application_factories=factories,
		rate_limiter=limiter,
	)

	assert set(constructed_with) == set(factories)
	assert all(received is limiter for received in constructed_with.values())
	response = _request(app, {}, path="/v1/knowledge/search")
	assert response["status"].startswith("200 ")
	assert requested_tenants == [TENANT]


def test_platform_runtime_requires_shared_limiter_factories_in_hosted_env(monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")
	engines = {
		engine_id: SimpleNamespace(operations=lambda: ())
		for engine_id in ENGINE_IDS
	}
	service_ids = (
		"assessments", "commercial", "employer_insights", "inference", "insights",
		"knowledge", "recommendations", "memory", "scores", "verification",
	)
	factories = {
		service_id: (
			lambda *, rate_limiter: (
				lambda _environ, start_response: (
					start_response("200 OK", []), [b"{}"],
				)[1]
			)
		)
		for service_id in service_ids
	}
	limiter = SimpleNamespace(
		distributed=True,
		check=lambda _tenant: RateLimitDecision(True),
	)

	with pytest.raises(RuntimeError, match="application_factories"):
		create_pamha_platform_wsgi_app(
			engines,
			{"inference": lambda _environ, _start: []},
			lambda _token: _principal("engine:invoke"),
			rate_limiter=limiter,
		)
	with pytest.raises(RuntimeError, match="deployment-wide"):
		create_pamha_platform_wsgi_app(
			engines,
			{},
			lambda _token: _principal("engine:invoke"),
			application_factories=factories,
			rate_limiter=SimpleNamespace(
				distributed=False,
				check=lambda _tenant: RateLimitDecision(True),
			),
		)


def test_real_engine_adapters_compose_into_one_versioned_runtime():
	consent = Consent()
	engines = {
		"mental_health_knowledge": MentalHealthKnowledgeEngine(object()),
		"mental_health_reasoning": ReasoningEngine(None, consent),
		"emotional_intelligence": EmotionEngine(None, consent),
		"assessment": AssessmentIntelligenceEngine(object(), consent),
		"longitudinal_intelligence": LongitudinalIntelligenceEngine(
			LongitudinalStateModel(consent),
		),
		"recommendation": RecommendationIntelligenceEngine(
			SimpleNamespace(consent_verifier=consent),
		),
		"risk_intelligence": RiskIntelligenceEngine(consent_verifier=consent),
		"clinical_intelligence": ClinicalEngine(None, consent),
		"social_support": SocialSupportEngine(None, consent),
		"enterprise_intelligence": EnterpriseEngine(None),
	}
	app = create_intelligence_wsgi_app(engines, lambda token: _principal("engine:invoke"))
	captured = {}
	body = b"".join(app({
		"PATH_INFO": "/v1/engine-openapi.json",
		"REQUEST_METHOD": "GET",
		"wsgi.input": io.BytesIO(b""),
		"CONTENT_LENGTH": "0",
	}, lambda status, headers, exc_info=None: captured.update(status=status)))

	assert captured["status"].startswith("200 ")
	paths = json.loads(body)["paths"]
	assert len(paths) == 16
	reasoning_schema = paths[
		"/v1/engines/mental_health_reasoning/analyses"
	]["post"]["requestBody"]["content"]["application/json"]["schema"]
	assert reasoning_schema["properties"]["data"]["required"] == ["question", "evidence"]
	enterprise_schema = paths[
		"/v1/engines/enterprise_intelligence/insights"
	]["post"]["requestBody"]["content"]["application/json"]["schema"]
	assert enterprise_schema["properties"]["data"]["required"] == ["metric_codes"]
	for path_item in paths.values():
		request_schema = path_item["post"]["requestBody"]["content"]["application/json"]["schema"]
		Draft202012Validator.check_schema(request_schema)
	assert {
		"/v1/engines/mental_health_knowledge/search",
		"/v1/engines/mental_health_reasoning/analyses",
		"/v1/engines/emotional_intelligence/interpretations",
		"/v1/engines/assessment/assessments",
		"/v1/engines/longitudinal_intelligence/observations",
		"/v1/engines/recommendation/recommendations",
		"/v1/engines/risk_intelligence/assessments",
		"/v1/engines/clinical_intelligence/summaries",
		"/v1/engines/social_support/matches",
		"/v1/engines/enterprise_intelligence/insights",
	}.issubset(paths)
