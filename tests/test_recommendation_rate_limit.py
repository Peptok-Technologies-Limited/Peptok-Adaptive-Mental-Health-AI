import io
import json
from threading import Thread

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.recommendations import (
	ContentCatalogService,
	CopingToolsService,
	ProfessionalHelpService,
	RecommendationFeedbackService,
	SlidingWindowTenantRateLimiter,
	SQLiteRecommendationRepository,
	SupportGroupsService,
	create_wsgi_app,
)


def test_tenant_limiter_enforces_sliding_window_and_expires_requests():
	now = [100.0]
	limiter = SlidingWindowTenantRateLimiter(
		max_requests=2, window_seconds=10, max_tenants=2,
		clock=lambda: now[0],
	)
	assert limiter.check("tenant:a").allowed
	assert limiter.check("tenant:a").allowed
	limited = limiter.check("tenant:a")
	assert not limited.allowed
	assert limited.retry_after_seconds == 10
	assert limiter.check("tenant:b").allowed
	now[0] += 10
	assert limiter.check("tenant:a").allowed
	assert limiter.check("tenant:c").allowed


def test_tenant_limiter_refuses_untracked_tenant_when_capacity_is_full():
	now = [1.0]
	limiter = SlidingWindowTenantRateLimiter(
		max_requests=1, window_seconds=10, max_tenants=1,
		clock=lambda: now[0],
	)
	assert limiter.check("tenant:a").allowed
	assert not limiter.check("tenant:b").allowed
	now[0] = 11.0
	assert limiter.check("tenant:b").allowed


def test_tenant_limiter_is_thread_safe_for_concurrent_requests():
	limiter = SlidingWindowTenantRateLimiter(max_requests=25, window_seconds=60)
	decisions = []
	threads = [
		Thread(target=lambda: decisions.append(limiter.check("tenant:concurrent").allowed))
		for _ in range(100)
	]
	for thread in threads:
		thread.start()
	for thread in threads:
		thread.join()
	assert sum(decisions) == 25


@pytest.mark.parametrize("kwargs", [
	{"max_requests": 0},
	{"max_requests": 1, "window_seconds": float("inf")},
	{"max_requests": 1, "max_tenants": 0},
])
def test_rate_limiter_rejects_invalid_configuration(kwargs):
	with pytest.raises(ValueError):
		SlidingWindowTenantRateLimiter(**kwargs)


def test_wsgi_rate_limit_response_and_authentication_headers(tmp_path):
	repository = SQLiteRecommendationRepository(tmp_path / "rate-limit.sqlite")

	class Consent:
		def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
			return True

	principal = TenantPrincipal("tenant:rate", "integration:test", frozenset())
	app = create_wsgi_app(
		ContentCatalogService(repository),
		CopingToolsService(repository, Consent()),
		ProfessionalHelpService(repository, Consent()),
		SupportGroupsService(repository, Consent()),
		RecommendationFeedbackService(repository, Consent()),
		lambda token: principal if token == "valid" else None,
		rate_limiter=SlidingWindowTenantRateLimiter(max_requests=1),
	)

	def call(token):
		statuses = []
		headers = []

		def start_response(status, response_headers):
			statuses.append(status)
			headers.extend(response_headers)

		body = b"".join(app({
			"PATH_INFO": "/v1/recommendations/feedback",
			"REQUEST_METHOD": "GET",
			"HTTP_AUTHORIZATION": f"Bearer {token}",
			"wsgi.input": io.BytesIO(), "CONTENT_LENGTH": "0",
		}, start_response))
		return statuses[0], json.loads(body), dict(headers)

	status, body, headers = call("valid")
	assert status.startswith("422")
	assert body["error"] == "invalid_request"
	assert headers["X-Frame-Options"] == "DENY"
	assert headers["Referrer-Policy"] == "no-referrer"
	assert headers["X-Request-ID"]

	status, body, headers = call("valid")
	assert status.startswith("429")
	assert body == {"error": "rate_limited", "message": "Request limit exceeded"}
	assert headers["Retry-After"] == "60"
	assert headers["X-Request-ID"]

	status, body, headers = call("invalid")
	assert status.startswith("401")
	assert body["error"] == "unauthorized"
	assert headers["WWW-Authenticate"] == "Bearer"
