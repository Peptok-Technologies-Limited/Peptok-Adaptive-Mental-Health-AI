import io
import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from jwt.exceptions import InvalidTokenError

from pamha_core.api import create_wsgi_app
from pamha_core.assessment_instruments import (
	AssessmentInstrumentDefinition,
	AssessmentInstrumentRegistry,
	AssessmentInstrumentUnavailable,
	AssessmentScoringRule,
	GovernedAssessmentProcessor,
	InstrumentStatus,
)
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


class ApprovedInstrumentVerifier:
	def __init__(self, approved=True, error=None):
		self.approved = approved
		self.error = error
		self.calls = []

	def is_approved(self, tenant_id, instrument_id, version, clinical_ref, psychometric_ref):
		self.calls.append((tenant_id, instrument_id, version, clinical_ref, psychometric_ref))
		if self.error:
			raise self.error
		return self.approved


def _approved_instrument():
	return AssessmentInstrumentDefinition(
		instrument_id="test-checkin",
		version="1.0",
		capability="wellbeing.signal",
		scoring_rule_version="rules-1",
		rules=(
			AssessmentScoringRule("mood", 0, 4),
			AssessmentScoringRule("sleep", 1, 5, weight=2, reverse_scored=True),
		),
		minimum_answered_items=1,
		status=InstrumentStatus.APPROVED,
		clinical_approval_ref="clinical-approval:1",
		psychometric_evaluation_ref="psychometric-evaluation:1",
	)


def test_governed_assessment_uses_exact_approved_version_and_scoring_rules():
	verifier = ApprovedInstrumentVerifier()
	processor = GovernedAssessmentProcessor(
		AssessmentInstrumentRegistry([_approved_instrument()], verifier),
	)
	request = AssessmentRequest(
		subject_ref="subject-123",
		observed_at=datetime.now(timezone.utc),
		signals={"mood": 2, "sleep": 1},
		capabilities=("wellbeing.signal",),
		instrument_id="test-checkin",
		instrument_version="1.0",
	)

	result = processor.assess("tenant-a", request)

	assert result.outputs[0].value == {
		"instrument_id": "test-checkin",
		"instrument_version": "1.0",
		"scoring_rule_version": "rules-1",
		"status": "scored",
		"score": 83.33,
		"coverage": 1.0,
		"interpretation": None,
	}
	assert "No diagnosis or clinical interpretation is generated." in result.outputs[0].explanations
	assert verifier.calls == [(
		"tenant-a", "test-checkin", "1.0",
		"clinical-approval:1", "psychometric-evaluation:1",
	)]


def test_governed_assessment_withholds_unapproved_or_unavailable_instruments():
	request = AssessmentRequest(
		"subject-123",
		datetime.now(timezone.utc),
		{"mood": 2},
		("wellbeing.signal",),
		instrument_id="test-checkin",
		instrument_version="1.0",
	)
	for verifier in (
		ApprovedInstrumentVerifier(approved=False),
		ApprovedInstrumentVerifier(error=RuntimeError("approval service unavailable")),
	):
		processor = GovernedAssessmentProcessor(
			AssessmentInstrumentRegistry([_approved_instrument()], verifier),
		)
		with pytest.raises(AssessmentInstrumentUnavailable):
			processor.assess("tenant-a", request)

	processor = GovernedAssessmentProcessor(
		AssessmentInstrumentRegistry([_approved_instrument()], ApprovedInstrumentVerifier()),
	)
	with pytest.raises(AssessmentInstrumentUnavailable):
		processor.assess("tenant-a", AssessmentRequest(
			"subject-123",
			datetime.now(timezone.utc),
			{"mood": 2},
			("wellbeing.signal",),
			instrument_id="test-checkin",
			instrument_version="2.0",
		))


def test_governed_assessment_rejects_invalid_answers_and_requires_complete_version_pair():
	processor = GovernedAssessmentProcessor(
		AssessmentInstrumentRegistry([_approved_instrument()], ApprovedInstrumentVerifier()),
	)
	with pytest.raises(ValueError, match="response scale"):
		processor.assess("tenant-a", AssessmentRequest(
			"subject-123", datetime.now(timezone.utc), {"mood": 5},
			("wellbeing.signal",), instrument_id="test-checkin", instrument_version="1.0",
		))
	with pytest.raises(ValueError, match="supplied together"):
		AssessmentRequest(
			"subject-123", datetime.now(timezone.utc), {},
			("wellbeing.signal",), instrument_id="test-checkin",
		)


def test_governed_assessment_reports_insufficient_coverage_without_a_score():
	processor = GovernedAssessmentProcessor(
		AssessmentInstrumentRegistry([_approved_instrument()], ApprovedInstrumentVerifier()),
	)
	result = processor.assess("tenant-a", AssessmentRequest(
		"subject-123", datetime.now(timezone.utc), {},
		("wellbeing.signal",), instrument_id="test-checkin", instrument_version="1.0",
	))

	assert result.outputs[0].value["status"] == "insufficient_data"
	assert result.outputs[0].value["score"] is None
	assert result.outputs[0].value["coverage"] == 0.0


def test_python_client_uses_shared_contract_and_bearer_token(monkeypatch):
	request = AssessmentRequest(
		"subject-123", datetime.now(timezone.utc), {"check_in": "positive"}, ("wellbeing.signal",),
		instrument_id="test-checkin", instrument_version="1.0")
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
	assert json.loads(captured["request"].data)["instrument_id"] == "test-checkin"
	assert json.loads(captured["request"].data)["instrument_version"] == "1.0"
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
	app = create_wsgi_app(service, lambda _token: (_ for _ in ()).throw(InvalidTokenError()))
	status, _ = request(body, "Bearer invalid-token")
	assert status.startswith("401")


def test_wsgi_api_does_not_treat_authentication_dependency_failure_as_invalid_credentials():
	service = AssessmentService(FakeProcessor(), FakeSettingsProvider(frozenset({"wellbeing.signal"})))

	def unavailable(_token):
		raise RuntimeError("authentication dependency unavailable")

	app = create_wsgi_app(service, unavailable)
	body = b"{}"
	environ = {
		"PATH_INFO": "/v1/assessments",
		"REQUEST_METHOD": "POST",
		"CONTENT_TYPE": "application/json",
		"CONTENT_LENGTH": str(len(body)),
		"HTTP_AUTHORIZATION": "Bearer token",
		"wsgi.input": io.BytesIO(body),
	}

	with pytest.raises(RuntimeError, match="authentication dependency unavailable"):
		app(environ, lambda _status, _headers: None)


def test_wsgi_api_fails_closed_when_shared_rate_limiter_is_unavailable():
	principal = TenantPrincipal("tenant-a", "integration-client", frozenset({ASSESSMENT_SUBMIT_SCOPE}))
	service = AssessmentService(FakeProcessor(), FakeSettingsProvider(frozenset({"wellbeing.signal"})))

	class UnavailableLimiter:
		def check(self, _tenant_id):
			raise OSError("database unavailable")

	app = create_wsgi_app(
		service, lambda _token: principal, rate_limiter=UnavailableLimiter(),
	)
	statuses = []
	body = json.dumps({
		"contract_version": "v1",
		"subject_ref": "subject-123",
		"observed_at": datetime.now(timezone.utc).isoformat(),
		"capabilities": ["wellbeing.signal"],
		"signals": {"check_in": "positive"},
	}).encode()
	response = json.loads(b"".join(app({
		"PATH_INFO": "/v1/assessments",
		"REQUEST_METHOD": "POST",
		"CONTENT_TYPE": "application/json",
		"CONTENT_LENGTH": str(len(body)),
		"HTTP_AUTHORIZATION": "Bearer valid-token",
		"wsgi.input": io.BytesIO(body),
	}, lambda status, _headers: statuses.append(status))))

	assert statuses[0].startswith("503")
	assert response["error"] == "rate_limiter_unavailable"


def test_wsgi_api_accepts_versioned_assessment_with_legacy_contract_fields():
	principal = TenantPrincipal(
		"tenant-a", "integration-client", frozenset({ASSESSMENT_SUBMIT_SCOPE}),
	)
	processor = GovernedAssessmentProcessor(
		AssessmentInstrumentRegistry([_approved_instrument()], ApprovedInstrumentVerifier()),
	)
	service = AssessmentService(
		processor, FakeSettingsProvider(frozenset({"wellbeing.signal"})),
	)
	app = create_wsgi_app(service, lambda _token: principal)
	payload = {
		"contract_version": "v1",
		"subject_ref": "subject-123",
		"observed_at": datetime.now(timezone.utc).isoformat(),
		"capabilities": ["wellbeing.signal"],
		"signals": {"mood": 2},
		"instrument_id": "test-checkin",
		"instrument_version": "1.0",
	}
	encoded = json.dumps(payload).encode("utf-8")
	statuses = []
	response = json.loads(b"".join(app({
		"PATH_INFO": "/v1/assessments",
		"REQUEST_METHOD": "POST",
		"CONTENT_TYPE": "application/json",
		"CONTENT_LENGTH": str(len(encoded)),
		"HTTP_AUTHORIZATION": "Bearer valid-token",
		"wsgi.input": io.BytesIO(encoded),
	}, lambda status, _headers: statuses.append(status))))

	assert statuses[0].startswith("200 ")
	assert response["outputs"][0]["value"]["instrument_version"] == "1.0"
	assert response["outputs"][0]["value"]["coverage"] == 0.5


def test_wsgi_api_returns_unavailable_when_instrument_approval_is_not_current():
	principal = TenantPrincipal(
		"tenant-a", "integration-client", frozenset({ASSESSMENT_SUBMIT_SCOPE}),
	)
	processor = GovernedAssessmentProcessor(AssessmentInstrumentRegistry(
		[_approved_instrument()], ApprovedInstrumentVerifier(approved=False),
	))
	service = AssessmentService(
		processor, FakeSettingsProvider(frozenset({"wellbeing.signal"})),
	)
	app = create_wsgi_app(service, lambda _token: principal)
	payload = {
		"contract_version": "v1",
		"subject_ref": "subject-123",
		"observed_at": datetime.now(timezone.utc).isoformat(),
		"capabilities": ["wellbeing.signal"],
		"signals": {"mood": 2},
		"instrument_id": "test-checkin",
		"instrument_version": "1.0",
	}
	encoded = json.dumps(payload).encode("utf-8")
	statuses = []
	response = json.loads(b"".join(app({
		"PATH_INFO": "/v1/assessments",
		"REQUEST_METHOD": "POST",
		"CONTENT_TYPE": "application/json",
		"CONTENT_LENGTH": str(len(encoded)),
		"HTTP_AUTHORIZATION": "Bearer valid-token",
		"wsgi.input": io.BytesIO(encoded),
	}, lambda status, _headers: statuses.append(status))))

	assert statuses[0].startswith("503 ")
	assert response["error"] == "instrument_unavailable"