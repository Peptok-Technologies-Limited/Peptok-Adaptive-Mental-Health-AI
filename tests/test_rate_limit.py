from __future__ import annotations

import pytest

from pamha_core.rate_limit import (
	RateLimitDecision,
	RateLimitUnavailable,
	SlidingWindowTenantRateLimiter,
	check_tenant_rate_limit,
	configure_tenant_rate_limiter,
)


class SharedLimiter:
	distributed = True

	def check(self, _tenant_id: str) -> RateLimitDecision:
		return RateLimitDecision(True)


def test_hosted_environments_require_a_distributed_limiter(monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")

	with pytest.raises(RuntimeError, match="deployment-wide"):
		configure_tenant_rate_limiter(None)
	with pytest.raises(RuntimeError, match="deployment-wide"):
		configure_tenant_rate_limiter(SlidingWindowTenantRateLimiter(max_requests=120))

	assert configure_tenant_rate_limiter(SharedLimiter()).distributed is True


@pytest.mark.parametrize("decision", [None, object(), type("Decision", (), {"allowed": "yes"})()])
def test_invalid_backend_decisions_are_unavailable(decision):
	class InvalidLimiter:
		def check(self, _tenant_id: str):
			return decision

	with pytest.raises(RateLimitUnavailable):
		check_tenant_rate_limit(InvalidLimiter(), "tenant-1")


def test_backend_failures_are_reported_as_unavailable():
	class FailingLimiter:
		def check(self, _tenant_id: str):
			raise OSError("database unavailable")

	with pytest.raises(RateLimitUnavailable):
		check_tenant_rate_limit(FailingLimiter(), "tenant-1")
