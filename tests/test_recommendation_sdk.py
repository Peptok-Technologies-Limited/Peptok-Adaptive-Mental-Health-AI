from __future__ import annotations

import io
import json
import time
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

import pytest

import pamha_core.recommendations.sdk as sdk_module
from pamha_core.integration import TenantPrincipal
from pamha_core.recommendations import (
	ContentCatalogService,
	CopingToolsService,
	PAMHAAPIError,
	PAMHAClient,
	PAMHAConnectionError,
	PAMHARequestTimeoutError,
	ProfessionalHelpService,
	RecommendationFeedbackService,
	SQLiteRecommendationRepository,
	SupportGroupsService,
	create_wsgi_app,
)
from pamha_core.timeouts import request_deadline_scope


class FakeResponse(io.BytesIO):
	def __init__(self, value: dict, status: int = 200, request_id: str = "response-id"):
		super().__init__(json.dumps(value).encode())
		self.status = status
		self.headers = Message()
		self.headers["X-Request-ID"] = request_id

	def __enter__(self):
		return self

	def __exit__(self, *_args):
		self.close()


def test_sdk_sends_typed_json_and_uses_existing_routes(monkeypatch):
	captured = []

	def fake_urlopen(request, timeout):
		captured.append((request, timeout))
		return FakeResponse({"status": "generated"})

	client = PAMHAClient("https://pamha.example", "server-secret", timeout=4)
	monkeypatch.setattr(client._opener, "open", fake_urlopen)
	result = client.generate({
		"subject_ref": "external-user:opaque",
		"consent_ref": "consent:opaque",
		"focus_pillars": ["REC-001", "REC-002"],
	})

	assert result == {"status": "generated"}
	request, timeout = captured[0]
	assert request.full_url == "https://pamha.example/v1/recommendations/generate"
	assert request.get_method() == "POST"
	assert request.get_header("Authorization") == "Bearer server-secret"
	assert request.get_header("X-request-id")
	assert timeout == 4
	assert json.loads(request.data) == {
		"request": {
			"subject_ref": "external-user:opaque",
			"consent_ref": "consent:opaque",
			"focus_pillars": ["REC-001", "REC-002"],
		},
	}


def test_sdk_operations_target_existing_api_contract(monkeypatch):
	captured = []

	def fake_urlopen(request, timeout):
		captured.append(request)
		return FakeResponse({"ok": True})

	client = PAMHAClient("https://pamha.example", "token")
	monkeypatch.setattr(client._opener, "open", fake_urlopen)
	client.refresh({"subject_ref": "u", "consent_ref": "c"})
	client.get_recommendation("rec/1", "u")
	client.history("u", limit=10)
	client.explanation("rec/1", "u")
	client.preferences("u", "c")
	client.update_preferences("u", "c", {"disabled_pillars": ["REC-003"]}, expected_version=1)
	client.dismiss("rec-1", "u", "c")
	client.save("rec-1", "u", "c")
	client.activity("rec-1", "u", "c", "completed")
	client.feedback("rec-1", "u", "c", {"feedback_type": "helpful"})
	client.reset_history("u", "c")
	client.erase_subject("u")
	client.status()
	client.health()
	client.evaluation_event({"event_id": "event:one"})
	client.evaluation_report(since="2026-01-01T00:00:00Z")
	client.operations_report()

	assert [request.get_method() for request in captured] == [
		"POST", "GET", "GET", "GET", "GET", "POST", "POST", "POST",
		"POST", "POST", "POST", "POST", "GET", "GET", "POST", "GET", "GET",
	]
	assert captured[1].full_url.endswith("/v1/recommendations/rec%2F1?subject_ref=u")
	assert captured[2].full_url.endswith("/v1/recommendations/history?subject_ref=u&limit=10")
	assert captured[13].full_url.endswith("/v1/health")
	assert captured[14].full_url.endswith("/v1/recommendations/evaluation/events")
	assert captured[15].full_url.endswith(
		"/v1/recommendations/evaluation/report?since=2026-01-01T00%3A00%3A00Z",
	)
	assert captured[16].full_url.endswith("/v1/recommendations/evaluation/operations")
	assert json.loads(captured[5].data)["expected_version"] == 1
	assert json.loads(captured[7].data)["feedback"]["feedback_type"] == "saved"
	assert json.loads(captured[8].data)["feedback"]["engagement_status"] == "completed"
	assert json.loads(captured[9].data)["feedback"]["user_reported_experience"] is None


def test_sdk_surfaces_structured_api_errors(monkeypatch):
	headers = Message()
	headers["X-Request-ID"] = "request-123"

	def fake_urlopen(_request, timeout):
		raise HTTPError(
			"https://pamha.example/v1/recommendations/status",
			403, "Forbidden", headers, io.BytesIO(b'{"error":"forbidden","message":"Denied"}'),
		)

	client = PAMHAClient("https://pamha.example", "token", max_retries=0)
	monkeypatch.setattr(client._opener, "open", fake_urlopen)
	with pytest.raises(PAMHAAPIError) as raised:
		client.status()
	assert raised.value.status_code == 403
	assert raised.value.code == "forbidden"
	assert raised.value.request_id == "request-123"


def test_sdk_enforces_response_size_limit(monkeypatch):
	client = PAMHAClient("https://pamha.example", "token", max_response_bytes=4)
	monkeypatch.setattr(
		client._opener, "open",
		lambda _request, timeout: FakeResponse({"payload": "larger than limit"}),
	)
	with pytest.raises(sdk_module.PAMHAClientError, match="size limit"):
		client.status()


def test_sdk_retries_idempotent_get_but_not_post(monkeypatch):
	requests = []
	responses = [
		HTTPError(
			"https://pamha.example/v1/recommendations/status",
			503, "Unavailable", Message(), io.BytesIO(b"{}"),
		),
		FakeResponse({"status": "available"}),
	]

	def fake_urlopen(request, timeout):
		requests.append(request)
		result = responses.pop(0)
		if isinstance(result, Exception):
			raise result
		return result

	monkeypatch.setattr(sdk_module.time, "sleep", lambda _seconds: None)
	client = PAMHAClient("https://pamha.example", "token", max_retries=1)
	monkeypatch.setattr(client._opener, "open", fake_urlopen)
	assert client.status() == {"status": "available"}
	assert len(requests) == 2

	def unavailable(_request, timeout):
		raise URLError("unavailable")

	monkeypatch.setattr(client._opener, "open", unavailable)
	with pytest.raises(PAMHAConnectionError):
		client.generate({"subject_ref": "u", "consent_ref": "c"})


def test_sdk_retry_backoff_cannot_extend_total_timeout(monkeypatch):
	now = [0.0]
	timeouts = []

	def fake_urlopen(_request, timeout):
		timeouts.append(timeout)
		now[0] += 0.03
		raise URLError("temporary provider failure")

	def fake_sleep(seconds):
		now[0] += seconds

	client = PAMHAClient(
		"https://pamha.example", "token", timeout=0.1,
		max_retries=3, retry_backoff=0.08,
	)
	monkeypatch.setattr(client._opener, "open", fake_urlopen)
	monkeypatch.setattr(sdk_module.time, "sleep", fake_sleep)

	with (
		request_deadline_scope(0.1, clock=lambda: now[0]),
		pytest.raises(PAMHARequestTimeoutError),
	):
		client.status()

	assert len(timeouts) == 1
	assert timeouts[0] == pytest.approx(0.1)
	assert now[0] <= 0.1


def test_sdk_times_out_stalled_local_http_provider_without_retrying():
	requests = []

	class StalledProvider(BaseHTTPRequestHandler):
		def do_GET(self):
			requests.append(True)
			time.sleep(0.2)
			try:
				self.send_response(200)
				self.end_headers()
				self.wfile.write(b'{"status":"late"}')
			except OSError:
				pass

		def log_message(self, _format, *_args):
			pass

	class QuietServer(ThreadingHTTPServer):
		daemon_threads = True

	server = QuietServer(("127.0.0.1", 0), StalledProvider)
	thread = Thread(target=server.serve_forever, daemon=True)
	thread.start()
	try:
		client = PAMHAClient(
			f"http://127.0.0.1:{server.server_port}",
			"local-token",
			timeout=0.05,
			max_retries=3,
			allow_insecure_http=True,
		)
		started = time.monotonic()
		with pytest.raises(PAMHARequestTimeoutError):
			client.status()
		elapsed = time.monotonic() - started

		assert elapsed < 0.5
		assert len(requests) == 1
	finally:
		server.shutdown()
		thread.join(timeout=1)
		server.server_close()


@pytest.mark.parametrize("base_url", [
	"http://pamha.example",
	"https://pamha.example/path?secret=bad", "https://user:secret@pamha.example",
])
def test_sdk_rejects_non_tls_or_ambiguous_urls(base_url):
	with pytest.raises(ValueError):
		PAMHAClient(base_url, "token")


def test_sdk_allows_insecure_http_only_for_loopback():
	with pytest.raises(ValueError, match="loopback"):
		PAMHAClient("http://pamha.example", "token", allow_insecure_http=True)


def test_sdk_supports_local_http_for_development_only(monkeypatch):
	client = PAMHAClient(
		"http://127.0.0.1:8000", "local-token", allow_insecure_http=True,
	)
	monkeypatch.setattr(
		client._opener, "open", lambda _request, timeout: FakeResponse({"status": "ok"}),
	)
	assert client.health() == {"status": "ok"}


def test_sdk_refuses_cross_origin_redirects():
	handler = sdk_module._SameOriginRedirectHandler("https://pamha.example")
	request = Request("https://pamha.example/v1/health")
	with pytest.raises(HTTPError, match="Cross-origin redirect refused"):
		handler.redirect_request(
			request, io.BytesIO(), 302, "Found", Message(),
			"https://other.example/v1/health",
		)
	assert handler.redirect_request(
		request, io.BytesIO(), 302, "Found", Message(),
		"https://pamha.example/v1/status",
	).full_url == "https://pamha.example/v1/status"


def test_sdk_health_checks_the_actual_wsgi_adapter(tmp_path):
	class Consent:
		def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
			return True

	repository = SQLiteRecommendationRepository(tmp_path / "sdk-health.sqlite")
	consent = Consent()
	principal = TenantPrincipal("tenant-sdk", "integration:sdk", frozenset())
	app = create_wsgi_app(
		ContentCatalogService(repository),
		CopingToolsService(repository, consent),
		ProfessionalHelpService(repository, consent),
		SupportGroupsService(repository, consent),
		RecommendationFeedbackService(repository, consent),
		lambda _token: principal,
	)

	class QuietHandler(WSGIRequestHandler):
		def log_message(self, _format, *_args):
			pass

	server: WSGIServer = make_server("127.0.0.1", 0, app, handler_class=QuietHandler)
	thread = Thread(target=server.serve_forever, daemon=True)
	thread.start()
	try:
		events = []
		client = PAMHAClient(
			f"http://127.0.0.1:{server.server_port}", "local-token",
			allow_insecure_http=True, event_hook=events.append,
		)
		assert client.health() == {"status": "ok", "check": "liveness"}
		assert events[0].method == "GET"
		assert events[0].status_code == 200
		request = Request(
			f"http://127.0.0.1:{server.server_port}/v1/health",
			headers={"X-Request-ID": "caller-trace-123"},
		)
		with urlopen(request, timeout=2) as response:
			assert response.headers["X-Request-ID"] == "caller-trace-123"
	finally:
		server.shutdown()
		thread.join(timeout=2)
		server.server_close()
