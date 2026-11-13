import io
import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pamha_core.api import create_wsgi_app
from pamha_core.client import PAMHAClient, PAMHAClientError
from pamha_core.integration import (
	ASSESSMENT_SUBMIT_SCOPE,
	AssessmentRequest,
	AssessmentResponse,
	AssessmentService,
	TenantIntegrationSettings,
	TenantPrincipal,
	WellnessOutput,
)


class FakeProcessor:
	def __init__(self):
		self.tenant_id = None
		self.calls = 0

	def assess(self, tenant_id, request):
		self.tenant_id = tenant_id
		self.calls += 1
		return AssessmentResponse(
			assessment_id="assessment-1",
			subject_ref=request.subject_ref,
			generated_at=datetime.now(timezone.utc),
			outputs=(WellnessOutput("wellbeing.signal", {"level": "steady"}, confidence=0.8),),
		)


class FakeSettingsProvider:
	def __init__(self, enabled_capabilities):
		self.enabled_capabilities = enabled_capabilities

	def for_tenant(self, tenant_id):
		return TenantIntegrationSettings(tenant_id, self.enabled_capabilities)


def test_assessment_service_enforces_tenant_and_scope():
	processor = FakeProcessor()
	service = AssessmentService(processor, FakeSettingsProvider(frozenset({"wellbeing.signal"})))
	principal = TenantPrincipal("tenant-a", "integration-client", frozenset({ASSESSMENT_SUBMIT_SCOPE}))
	request = AssessmentRequest(
		"subject-123", datetime.now(timezone.utc), {"check_in": "positive"}, ("wellbeing.signal",))

	response = service.assess(principal, "tenant-a", request)
	assert processor.tenant_id == "tenant-a"
	assert response.outputs[0].capability == "wellbeing.signal"
	with pytest.raises(PermissionError, match="Tenant scope mismatch"):
		service.assess(principal, "tenant-b", request)
	with pytest.raises(PermissionError, match="Missing required scope"):
		service.assess(TenantPrincipal("tenant-a", "client", frozenset()), "tenant-a", request)
	limited_service = AssessmentService(processor, FakeSettingsProvider(frozenset({"other.capability"})))
	calls_before_denied_request = processor.calls
	with pytest.raises(PermissionError, match="capability is disabled"):
		limited_service.assess(principal, "tenant-a", request)
	assert processor.calls == calls_before_denied_request


def test_assessment_contract_rejects_unsafe_values():
	with pytest.raises(ValueError, match="timezone"):
		AssessmentRequest("subject-123", datetime(2026, 1, 1), {}, ("wellbeing.signal",))
	with pytest.raises(ValueError, match="finite"):
		AssessmentRequest("subject-123", datetime.now(timezone.utc), {"score": float("nan")},
					  ("wellbeing.signal",))


def test_python_client_uses_shared_contract_and_bearer_token(monkeypatch):
	request = AssessmentRequest(
		"subject-123", datetime.now(timezone.utc), {"check_in": "positive"}, ("wellbeing.signal",))
	response_payload = {
		"contract_version": "v1", "assessment_id": "assessment-1", "subject_ref": "subject-123",
		"generated_at": datetime.now(timezone.utc).isoformat(),
		"outputs": [{"capability": "wellbeing.signal", "value": {"level": "steady"},
			"explanations": ["synthetic explanation"], "confidence": 0.8, "safety_flags": []}],
	}
	captured = {}

	class FakeResponse:
		def __enter__(self):
			return self

		def __exit__(self, *_args):
			return False

		def read(self):
			return json.dumps(response_payload).encode("utf-8")

	def fake_urlopen(http_request, timeout):
		captured["request"] = http_request
		captured["timeout"] = timeout
		return FakeResponse()

	monkeypatch.setattr("pamha_core.client._urlopen_without_redirects", fake_urlopen)
	client = PAMHAClient("https://api.example.test", lambda: "short-lived-token")
	response = client.assess(request)

	assert captured["request"].get_header("Authorization") == "Bearer short-lived-token"
	assert json.loads(captured["request"].data)["capabilities"] == ["wellbeing.signal"]
	assert "tenant_id" not in json.loads(captured["request"].data)
	assert captured["timeout"] == 10.0
	assert response.outputs[0].capability == "wellbeing.signal"


def test_python_client_does_not_forward_bearer_token_through_redirect():
	target_requests = []

	class TargetHandler(BaseHTTPRequestHandler):
		def do_POST(self):
			target_requests.append(self.headers.get("Authorization"))
			self.send_response(200)
			self.end_headers()

		def log_message(self, *_args):
			pass

	with ThreadingHTTPServer(("127.0.0.1", 0), TargetHandler) as target:
		target_thread = threading.Thread(target=target.serve_forever)
		target_thread.start()

		class RedirectHandler(BaseHTTPRequestHandler):
			def do_POST(self):
				self.send_response(302)
				self.send_header(
					"Location",
					f"http://127.0.0.1:{target.server_port}/target",
				)
				self.end_headers()

			def log_message(self, *_args):
				pass

		try:
			with ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler) as redirect:
				redirect_thread = threading.Thread(target=redirect.serve_forever)
				redirect_thread.start()
				try:
					client = PAMHAClient(
						f"http://127.0.0.1:{redirect.server_port}",
						lambda: "test-bearer-token",
					)
					request = AssessmentRequest(
						"subject-123",
						datetime.now(timezone.utc),
						{"check_in": "positive"},
						("wellbeing.signal",),
					)
					with pytest.raises(PAMHAClientError) as error:
						client.assess(request)
					assert error.value.status_code == 302
				finally:
					redirect.shutdown()
					redirect_thread.join()
		finally:
			target.shutdown()
			target_thread.join()

	assert target_requests == []


def test_wsgi_api_uses_authenticated_tenant_not_request_payload():
	principal = TenantPrincipal("tenant-a", "integration-client", frozenset({ASSESSMENT_SUBMIT_SCOPE}))
	service = AssessmentService(FakeProcessor(), FakeSettingsProvider(frozenset({"wellbeing.signal"})))
	app = create_wsgi_app(service, lambda token: principal if token == "valid-token" else (_ for _ in ()).throw(ValueError()))
	body = json.dumps({
		"contract_version": "v1", "subject_ref": "subject-123",
		"observed_at": datetime.now(timezone.utc).isoformat(),
		"capabilities": ["wellbeing.signal"], "signals": {"check_in": "positive"},
	}).encode("utf-8")

	def request(payload: bytes, authorization: str):
		statuses = []
		def start_response(status, _headers):
			statuses.append(status)
		environ = {
			"PATH_INFO": "/v1/assessments", "REQUEST_METHOD": "POST",
			"CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(payload)),
			"HTTP_AUTHORIZATION": authorization, "wsgi.input": io.BytesIO(payload),
		}
		response = json.loads(b"".join(app(environ, start_response)))
		return statuses[0], response

	status, response = request(body, "Bearer valid-token")
	assert status.startswith("200")
	assert response["outputs"][0]["capability"] == "wellbeing.signal"
	status, _ = request(body, "Bearer invalid-token")
	assert status.startswith("401")
	spoofed_payload = {**json.loads(body), "tenant_id": "tenant-b"}
	status, _ = request(json.dumps(spoofed_payload).encode("utf-8"), "Bearer valid-token")
	assert status.startswith("422")