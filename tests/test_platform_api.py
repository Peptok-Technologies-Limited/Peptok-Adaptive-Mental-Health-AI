from __future__ import annotations

import io
import json

import pytest
from jsonschema import Draft202012Validator

from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.api import EngineOperation, create_engine_wsgi_app
from pamha_core.intelligence.contracts import EngineResponse, EngineResponseStatus
from pamha_core.platform_api import create_platform_wsgi_app


def _call(app, path, method="GET", headers=None):
	captured = {}
	environ = {
		"PATH_INFO": path,
		"REQUEST_METHOD": method,
		"wsgi.input": io.BytesIO(b""),
		"CONTENT_LENGTH": "0",
	}
	for name, value in (headers or {}).items():
		environ[name] = value

	def start_response(status, response_headers, exc_info=None):
		captured["status"] = status
		captured["headers"] = dict(response_headers)

	body = b"".join(app(environ, start_response))
	captured["body"] = body
	return captured


def test_capability_catalog_reflects_mounted_service_apps():
	def service_app(environ, start_response):
		body = json.dumps({
			"seen_correlation_id": environ["HTTP_X_CORRELATION_ID"],
		}).encode()
		start_response("200 OK", [("Content-Type", "application/json")])
		return [body]

	app = create_platform_wsgi_app({
		"knowledge": service_app,
		"recommendations": service_app,
	})
	response = _call(app, "/v1/capabilities", headers={
		"HTTP_X_CORRELATION_ID": "request-42",
	})
	catalog = json.loads(response["body"])
	services = {item["service_id"]: item for item in catalog["services"]}

	assert response["status"].startswith("200")
	assert len(services) == 17
	assert services["commercial"]["mounted"] is False
	assert services["conversation"]["mounted"] is True
	assert services["conversation"]["status"] == "integration_boundary"
	assert services["recommendations"]["mounted"] is True
	assert services["engines"]["mounted"] is False
	assert services["emotion"]["status"] == "integration_boundary"
	assert services["emotion"]["route_prefixes"] == [
		"/v1/engines/emotional_intelligence/interpretations",
	]
	assert services["enterprise"]["status"] == "integration_boundary"
	assert services["enterprise"]["route_prefixes"] == [
		"/v1/engines/enterprise_intelligence/insights",
	]
	assert services["employer_insights"]["mounted"] is False
	assert services["employer_insights"]["status"] == "reference_available"
	assert services["therapist"]["mounted"] is False
	assert services["safety"]["mounted"] is False
	assert services["screening"]["status"] == "not_implemented"
	assert "required_services" not in services["conversation"]
	product_capabilities = {
		item["capability_id"]: item for item in catalog["product_capabilities"]
	}
	assert set(product_capabilities) == {
		"pamha-memory", "pamha-safety", "pamha-adapt", "pamha-converse",
		"pamha-employer-insights",
	}
	assert product_capabilities["pamha-memory"]["status"] == "reference_available"
	assert product_capabilities["pamha-safety"]["status"] == "integration_boundary"
	assert product_capabilities["pamha-adapt"]["status"] == "reference_available"
	assert product_capabilities["pamha-converse"]["status"] == "integration_boundary"
	assert product_capabilities["pamha-converse"]["reference_surfaces"] == [
		"/v1/converse/conversations",
		"/v1/knowledge/conversations",
	]
	assert product_capabilities["pamha-converse"]["required_integrations"] == [
		"external grounded response generator",
		"trusted external safety assessor",
		"host-authoritative conversation-consent verifier",
		"independent answer safety and grounding validator",
		"host-owned escalation router",
		"voice transcription provider for audio input",
		"optional voice synthesis provider for audio output",
	]
	assert product_capabilities["pamha-employer-insights"]["status"] == "reference_available"
	assert "not clinically validated" in product_capabilities[
		"pamha-employer-insights"
	]["description"]
	assert "compatibility reference surface" in product_capabilities[
		"pamha-converse"
	]["description"]
	openapi = json.loads(_call(app, "/openapi.json")["body"])
	product_schema = openapi["components"]["schemas"]["ProductCapability"]
	Draft202012Validator.check_schema(product_schema)
	assert all(
		Draft202012Validator(product_schema).is_valid(item)
		for item in product_capabilities.values()
	)


def test_platform_gateway_forwards_routes_with_correlation_and_version_headers():
	received = {}

	def knowledge_app(environ, start_response):
		received["path"] = environ["PATH_INFO"]
		received["correlation_id"] = environ["HTTP_X_CORRELATION_ID"]
		start_response("200 OK", [("Content-Type", "application/json")])
		return [b'{"status":"ok"}']

	app = create_platform_wsgi_app({"knowledge": knowledge_app})
	response = _call(app, "/v1/knowledge/conversations", headers={
		"HTTP_X_CORRELATION_ID": "trace-abc",
	})

	assert response["status"].startswith("200")
	assert received == {
		"path": "/v1/knowledge/conversations",
		"correlation_id": "trace-abc",
	}
	assert response["headers"]["X-Correlation-ID"] == "trace-abc"
	assert response["headers"]["X-PAMHA-API-Version"] == "v1"
	assert response["headers"]["Cache-Control"] == "no-store"


def test_platform_product_aliases_forward_to_guarded_reference_services():
	received = {}

	def app_for(service_id):
		def service_app(environ, start_response):
			received[service_id] = environ["PATH_INFO"]
			start_response("200 OK", [("Content-Type", "application/json")])
			return [json.dumps({"service": service_id}).encode()]
		return service_app

	app = create_platform_wsgi_app({
		"engines": app_for("engines"),
		"knowledge": app_for("knowledge"),
		"recommendations": app_for("recommendations"),
		"memory": app_for("memory"),
		"employer_insights": app_for("employer_insights"),
	})

	assert _call(app, "/v1/memory/snapshots", method="POST")["status"].startswith("200")
	assert received["memory"] == "/v1/memory/snapshots"
	assert _call(app, "/v1/safety/assessments", method="POST")["status"].startswith("200")
	assert received["engines"] == "/v1/engines/risk_intelligence/assessments"
	assert _call(app, "/v1/converse/conversations", method="POST")["status"].startswith("200")
	assert received["knowledge"] == "/v1/knowledge/conversations"
	assert _call(app, "/v1/adapt/generate", method="POST")["status"].startswith("200")
	assert received["recommendations"] == "/v1/recommendations/generate"
	assert _call(app, "/v1/enterprise-insights")["status"].startswith("200")
	assert received["employer_insights"] == "/v1/enterprise-insights"


def test_platform_gateway_routes_nested_engine_api_paths_after_discovery_routes():
	received = {}

	def engines_app(environ, start_response):
		received["path"] = environ["PATH_INFO"]
		start_response("200 OK", [("Content-Type", "application/json")])
		return [b'{"status":"engine"}']

	app = create_platform_wsgi_app({"engines": engines_app})
	response = _call(
		app, "/v1/engines/mental_health_reasoning/analyses", method="POST",
	)

	assert response["status"].startswith("200")
	assert received["path"] == "/v1/engines/mental_health_reasoning/analyses"
	assert _call(app, "/v1/engines")["status"].startswith("200")
	assert _call(app, "/v1/engines/mental_health_reasoning")["status"].startswith("200")
	capabilities = json.loads(_call(app, "/v1/capabilities")["body"])
	assert next(
		item for item in capabilities["services"] if item["service_id"] == "engines"
	)["mounted"] is True


def test_platform_mount_exposes_configured_engine_openapi():
	principal = TenantPrincipal(
		"tenant:platform", "client:platform", frozenset({"engine:invoke"}),
	)
	engine_app = create_engine_wsgi_app(
		[EngineOperation(
			"/v1/engines/test_engine/run",
			"test_engine",
			"engine:invoke",
			"pamha.test",
			lambda context, data: EngineResponse(
				"test_engine", context.request_id,
				EngineResponseStatus.COMPLETED, {},
			),
			subject_scoped=False,
		)],
		lambda token: principal,
	)
	app = create_platform_wsgi_app({"engines": engine_app})

	response = _call(app, "/v1/engine-openapi.json")

	assert response["status"].startswith("200")
	spec = json.loads(response["body"])
	assert "/v1/engines/test_engine/run" in spec["paths"]


def test_engine_catalog_reports_related_services_without_claiming_engine_readiness():
	def service_app(_environ, start_response):
		start_response("200 OK", [])
		return [b""]

	app = create_platform_wsgi_app({
		"engines": service_app,
		"knowledge": service_app,
		"assessments": service_app,
		"scores": service_app,
		"insights": service_app,
		"recommendations": service_app,
		"employer_insights": service_app,
	})
	response = _call(app, "/v1/engines")
	systems = {
		system["system_id"]: system
		for system in json.loads(response["body"])["systems"]
	}

	assert set(systems["mental_health_knowledge"]["mounted_services"]) == {
		"knowledge", "engines",
	}
	assert set(systems["assessment"]["mounted_services"]) == {
		"assessments", "scores", "engines",
	}
	assert set(systems["longitudinal_intelligence"]["mounted_services"]) == {
		"insights", "engines",
	}
	assert systems["enterprise_intelligence"]["mounted_services"] == [
		"engines", "employer_insights",
	]
	assert set(systems["social_support"]["mounted_services"]) == {
		"recommendations", "engines",
	}
	assert systems["risk_intelligence"]["mounted_services"] == ["engines"]
	assert systems["risk_intelligence"]["maturity"] == "integration_boundary"
	assert systems["mental_health_reasoning"]["maturity"] == "integration_boundary"


def test_engine_catalog_target_dependencies_are_known_and_acyclic():
	app = create_platform_wsgi_app({})
	response = _call(app, "/v1/engines")
	systems = {
		system["system_id"]: system
		for system in json.loads(response["body"])["systems"]
	}
	visited = set()
	visiting = set()

	def visit(system_id):
		assert system_id in systems
		if system_id in visiting:
			raise AssertionError("Target engine dependencies must be acyclic")
		if system_id in visited:
			return
		visiting.add(system_id)
		for dependency in systems[system_id]["target_dependencies"]:
			visit(dependency)
		visiting.remove(system_id)
		visited.add(system_id)

	for system_id in systems:
		visit(system_id)
	assert len(visited) == 10


def test_platform_gateway_discovery_contract_and_errors():
	app = create_platform_wsgi_app({})
	spec_response = _call(app, "/openapi.json")
	spec = json.loads(spec_response["body"])
	assert spec_response["status"].startswith("200")
	assert spec["openapi"] == "3.1.0"
	assert "/v1/capabilities" in spec["paths"]
	assert "/v1/engines" in spec["paths"]
	assert "/v1/engines/{system_id}" in spec["paths"]
	assert "EngineSystem" in spec["components"]["schemas"]

	engine_response = _call(app, "/v1/engines")
	engine_catalog = json.loads(engine_response["body"])
	assert engine_response["status"].startswith("200")
	assert engine_catalog["catalog_version"] == "v1"
	assert len(engine_catalog["systems"]) == 10
	system_schema = spec["components"]["schemas"]["EngineSystem"]
	Draft202012Validator.check_schema(system_schema)
	validator = Draft202012Validator(system_schema)
	assert all(validator.is_valid(system) for system in engine_catalog["systems"])
	assert {
		system["system_id"] for system in engine_catalog["systems"]
	} == {
		"mental_health_knowledge",
		"mental_health_reasoning",
		"emotional_intelligence",
		"assessment",
		"longitudinal_intelligence",
		"recommendation",
		"risk_intelligence",
		"clinical_intelligence",
		"social_support",
		"enterprise_intelligence",
	}

	engine_detail = _call(app, "/v1/engines/mental_health_knowledge")
	assert engine_detail["status"].startswith("200")
	assert json.loads(engine_detail["body"])["system"]["system_id"] == "mental_health_knowledge"
	unknown_engine = _call(app, "/v1/engines/unknown")
	assert unknown_engine["status"].startswith("404")
	assert json.loads(unknown_engine["body"])["error"] == "not_found"

	error = _call(app, "/v1/not-mounted", headers={
		"HTTP_X_CORRELATION_ID": "trace-not-found",
	})
	assert error["status"].startswith("404")
	assert json.loads(error["body"]) == {
		"error": "not_found",
		"message": "Resource not found",
		"request_id": "trace-not-found",
	}
	assert error["headers"]["X-Correlation-ID"] == "trace-not-found"

	method_error = _call(app, "/v1/capabilities", method="POST")
	assert method_error["status"].startswith("405")
	assert json.loads(method_error["body"])["error"] == "method_not_allowed"


def test_platform_gateway_rejects_unknown_service_mounts():
	with pytest.raises(ValueError, match="unsupported PAMHA service"):
		create_platform_wsgi_app({"unknown": lambda _environ, _start: []})
