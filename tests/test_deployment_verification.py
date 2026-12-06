import json
from threading import Thread
from wsgiref.simple_server import make_server

import pytest

from pamha_core.deployment import verify_live_deployment


def _deployment_app(environ, start_response):
	path = environ["PATH_INFO"]
	method = environ["REQUEST_METHOD"]
	authorization = environ.get("HTTP_AUTHORIZATION", "")

	if path in {"/health/live", "/health/ready"}:
		status = "200 OK"
		body = {"status": "ok"}
	elif path == "/openapi.json":
		status = "200 OK"
		body = {"openapi": "3.1.0"}
	elif path == "/v1/generations" and method == "POST":
		if authorization != "Bearer synthetic-verification-token":
			status = "401 Unauthorized"
			body = {"error": "unauthorized"}
		else:
			length = int(environ.get("CONTENT_LENGTH") or "0")
			payload = json.loads(environ["wsgi.input"].read(length))
			status = "200 OK"
			body = {
				"model_id": payload["model_id"],
				"model_version": payload["model_version"],
				"text": "ok",
			}
	else:
		status = "404 Not Found"
		body = {"error": "not_found"}

	encoded = json.dumps(body).encode("utf-8")
	start_response(status, [
		("Content-Type", "application/json"),
		("Content-Length", str(len(encoded))),
	])
	return [encoded]


def test_verify_live_deployment_runs_synthetic_http_contract():
	server = make_server("127.0.0.1", 0, _deployment_app)
	thread = Thread(target=server.serve_forever, daemon=True)
	thread.start()
	try:
		report = verify_live_deployment(
			f"http://127.0.0.1:{server.server_port}",
			bearer_token="synthetic-verification-token",
			generation_payload={
				"model_id": "pamha-core",
				"model_version": "1.0.0",
				"prompt": "synthetic",
				"options": {"max_new_tokens": 1, "greedy": True},
			},
		)
	finally:
		server.shutdown()
		thread.join(timeout=2)
		server.server_close()

	assert report["passed"] is True
	assert report["authenticated_generation_tested"] is True
	assert report["release_approved"] is False
	assert report["live_production_certified"] is False
	assert report["checks"]["authenticated_generation"]["passed"] is True


def test_verify_live_deployment_rejects_plain_http_non_loopback():
	with pytest.raises(ValueError, match="Plain HTTP"):
		verify_live_deployment("http://example.com")


def test_verify_live_deployment_allows_explicit_plain_http_opt_in():
	report = None
	server = make_server("127.0.0.1", 0, _deployment_app)
	thread = Thread(target=server.serve_forever, daemon=True)
	thread.start()
	try:
		report = verify_live_deployment(
			f"http://127.0.0.1:{server.server_port}",
			allow_insecure_http=True,
		)
	finally:
		server.shutdown()
		thread.join(timeout=2)
		server.server_close()

	assert report["passed"] is True
	assert report["authenticated_generation_tested"] is False
