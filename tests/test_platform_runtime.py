import io
import json

from pamha_core.platform_api import create_platform_wsgi_app
from pamha_core.platform_runtime import PlatformRequestOrchestrator, PlatformSettings


def _call(app, path, *, method="GET", headers=None, body=b"", environ=None):
	captured = {}
	values = {
		"PATH_INFO": path,
		"REQUEST_METHOD": method,
		"CONTENT_LENGTH": str(len(body)),
		"wsgi.input": io.BytesIO(body),
	}
	if headers:
		values.update(headers)
	if environ:
		values.update(environ)

	def start_response(status, response_headers, exc_info=None):
		captured["status"] = status
		captured["headers"] = dict(response_headers)

	captured["body"] = b"".join(app(values, start_response))
	return captured


def test_platform_settings_load_and_validate_environment_values():
	settings = PlatformSettings.from_environment({
		"PAMHA_MAX_REQUEST_BYTES": "4096",
		"PAMHA_REQUEST_TIMEOUT_SECONDS": "2.5",
		"PAMHA_SAFE_METHOD_RETRIES": "0",
	})

	assert settings.max_request_bytes == 4096
	assert settings.request_timeout_seconds == 2.5
	assert settings.safe_method_retries == 0


def test_platform_gateway_retries_safe_get_and_overwrites_platform_headers():
	calls = []

	def service(_environ, start_response):
		calls.append(True)
		if len(calls) == 1:
			start_response("503 Service Unavailable", [
				("Content-Type", "application/json"),
				("Content-Length", "999"),
				("X-Correlation-ID", "untrusted"),
				("X-PAMHA-API-Version", "v2"),
				("Cache-Control", "public"),
			])
			return [b'{"retry":true}']
		start_response("200 OK", [
			("Content-Type", "application/json"),
			("Content-Length", "1"),
		])
		return [b'{"ok":true}']

	app = create_platform_wsgi_app(
		{"knowledge": service},
		settings=PlatformSettings(
			safe_method_retries=1, retry_backoff_seconds=0,
		),
	)
	response = _call(
		app, "/v1/knowledge/search",
		headers={"HTTP_X_CORRELATION_ID": "trace-safe-get"},
	)

	assert len(calls) == 2
	assert response["status"].startswith("200 ")
	assert response["headers"]["Content-Length"] == str(len(response["body"]))
	assert response["headers"]["X-Correlation-ID"] == "trace-safe-get"
	assert response["headers"]["X-PAMHA-API-Version"] == "v1"
	assert response["headers"]["Cache-Control"] == "no-store"
	assert response["headers"]["X-Content-Type-Options"] == "nosniff"


def test_platform_gateway_does_not_retry_post_and_normalizes_timeout():
	calls = []

	def failing_service(_environ, start_response):
		calls.append(True)
		start_response("503 Service Unavailable", [("Content-Type", "text/plain")])
		return [b"down"]

	post_app = create_platform_wsgi_app(
		{"knowledge": failing_service},
		settings=PlatformSettings(safe_method_retries=2, retry_backoff_seconds=0),
	)
	post = _call(
		post_app, "/v1/knowledge/search", method="POST",
		environ={"CONTENT_LENGTH": "0"},
	)
	assert len(calls) == 1
	assert post["status"].startswith("503 ")

	now = [0.0]

	def slow_service(_environ, start_response):
		now[0] = 2.0
		start_response("200 OK", [])
		return [b"done"]

	# Inject a deterministic clock at the gateway boundary.
	from pamha_core.platform_runtime import PlatformRequestOrchestrator

	timeout_app = create_platform_wsgi_app(
		{"knowledge": slow_service},
		settings=PlatformSettings(request_timeout_seconds=1, safe_method_retries=0),
		orchestrator=PlatformRequestOrchestrator(
			PlatformSettings(request_timeout_seconds=1, safe_method_retries=0),
			clock=lambda: now[0],
			sleep=lambda _seconds: None,
		),
	)
	timeout = _call(timeout_app, "/v1/knowledge/search")
	assert timeout["status"].startswith("504 ")
	assert json.loads(timeout["body"])["error"] == "request_timeout"


def test_platform_timeout_opens_breaker_and_does_not_retry_late_service():
	now = [0.0]
	calls = []
	settings = PlatformSettings(
		request_timeout_seconds=1,
		safe_method_retries=2,
		circuit_failure_threshold=1,
		retry_backoff_seconds=0,
	)

	def late_service(_environ, start_response):
		calls.append(True)
		now[0] += 2
		start_response("200 OK", [])
		return [b"late"]

	app = create_platform_wsgi_app(
		{"knowledge": late_service},
		settings=settings,
		orchestrator=PlatformRequestOrchestrator(
			settings,
			clock=lambda: now[0],
			sleep=lambda _seconds: None,
		),
	)

	first = _call(app, "/v1/knowledge/search")
	second = _call(app, "/v1/knowledge/search")

	assert first["status"].startswith("504 ")
	assert json.loads(first["body"])["error"] == "request_timeout"
	assert second["status"].startswith("503 ")
	assert len(calls) == 1


def test_platform_routing_is_configurable_and_circuit_breaks_failed_services():
	received = []

	def service(environ, start_response):
		received.append(environ["PATH_INFO"])
		start_response("200 OK", [])
		return [b"ok"]

	routed = create_platform_wsgi_app(
		{"knowledge": service},
		service_prefixes={"knowledge": ("/v1/library",)},
	)
	response = _call(routed, "/v1/library/search")
	assert response["status"].startswith("200 ")
	assert received == ["/v1/library/search"]

	failed_calls = []

	def failing_service(_environ, start_response):
		failed_calls.append(True)
		start_response("500 Internal Server Error", [])
		return [b"failed"]

	breaker_app = create_platform_wsgi_app(
		{"knowledge": failing_service},
		settings=PlatformSettings(
			safe_method_retries=0, circuit_failure_threshold=1,
		),
	)
	first = _call(breaker_app, "/v1/knowledge/search")
	second = _call(breaker_app, "/v1/knowledge/search")

	assert first["status"].startswith("500 ")
	assert second["status"].startswith("503 ")
	assert len(failed_calls) == 1


def test_readiness_and_metrics_are_explicitly_configured():
	def service(_environ, start_response):
		start_response("200 OK", [])
		return [b"ok"]

	app = create_platform_wsgi_app(
		{"knowledge": service},
		required_services={"knowledge", "engines"},
		readiness_checks={"knowledge": lambda: True},
		metrics_authorizer=lambda environ: environ.get("HTTP_AUTHORIZATION") == "Bearer metrics",
	)
	not_ready = _call(app, "/health/ready")
	assert not_ready["status"].startswith("503 ")
	report = json.loads(not_ready["body"])
	assert report["readiness_scope"] == "configured_service_composition"
	assert report["services"]["engines"]["status"] == "not_mounted"

	metrics_disabled = _call(
		create_platform_wsgi_app({}), "/metrics",
	)
	assert metrics_disabled["status"].startswith("404 ")

	_call(app, "/v1/knowledge/search")
	metrics_authorized = _call(
		app, "/metrics", headers={"HTTP_AUTHORIZATION": "Bearer metrics"},
	)
	assert metrics_authorized["status"].startswith("200 ")
	assert "pamha_platform_requests_total" in metrics_authorized["body"].decode()


def test_metrics_route_preserves_existing_inference_exporter_when_unconfigured():
	def inference(_environ, start_response):
		start_response("200 OK", [("Content-Type", "text/plain")])
		return [b"inference_metrics"]

	response = _call(
		create_platform_wsgi_app({"inference": inference}),
		"/metrics",
	)

	assert response["status"].startswith("200 ")
	assert response["body"] == b"inference_metrics"
