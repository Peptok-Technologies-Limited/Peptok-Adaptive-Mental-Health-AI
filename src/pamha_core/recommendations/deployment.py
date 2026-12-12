from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from ..api import Authenticator
from ..rate_limit import TenantRateLimiter
from .api import create_wsgi_app
from .evaluation import RecommendationEvaluationAnalytics, RequestMetrics
from .intelligence import RecommendationIntelligenceService
from .postgres import PostgresRecommendationRepository
from .resources import SupportResourceDirectory
from .services import (
	ContentCatalogService,
	CopingToolsService,
	ProfessionalHelpService,
	RecommendationAuditService,
	RecommendationFeedbackService,
	RecommendationPrivacyService,
	SupportGroupsService,
)


class SharedTenantRateLimiter(TenantRateLimiter, Protocol):
	distributed: bool


def create_production_wsgi_app(
	*,
	repository: PostgresRecommendationRepository,
	content: ContentCatalogService,
	coping: CopingToolsService,
	professionals: ProfessionalHelpService,
	groups: SupportGroupsService,
	feedback: RecommendationFeedbackService,
	authenticate: Authenticator,
	audit: RecommendationAuditService,
	privacy: RecommendationPrivacyService,
	intelligence: RecommendationIntelligenceService,
	rate_limiter: SharedTenantRateLimiter,
	max_request_bytes: int = 262_144,
	evaluation: RecommendationEvaluationAnalytics | None = None,
	request_metrics: RequestMetrics | None = None,
	resources: SupportResourceDirectory | None = None,
) -> Callable[..., list[bytes]]:
	"""Assemble the API only when production storage and required adapters are present."""
	if not isinstance(repository, PostgresRecommendationRepository):
		raise TypeError("Production recommendations require PostgreSQL storage")
	environment = repository.database.environment
	if environment not in {"staging", "production"}:
		raise RuntimeError("Production API assembly requires a staging or production database")
	if not callable(authenticate):
		raise TypeError("A trusted authenticator is required")
	if not callable(getattr(rate_limiter, "check", None)) or getattr(
		rate_limiter, "distributed", False,
	) is not True:
		raise RuntimeError("A deployment-wide tenant rate limiter is required")
	services = (content, coping, professionals, groups, feedback, audit, privacy, intelligence)
	if any(getattr(service, "repository", None) is not repository for service in services):
		raise RuntimeError("All recommendation services must share the configured PostgreSQL repository")
	if privacy.deletion_coordinator is None:
		raise RuntimeError("A coordinated durable subject-deletion provider is required")
	if intelligence.safety_provider is None:
		raise RuntimeError("A PAMHA-Safety provider is required")
	if intelligence.escalation_router is None:
		raise RuntimeError("A human escalation router is required")
	if professionals.verification_lookup is None:
		raise RuntimeError("A current professional-verification provider is required")
	if groups.facilitator_eligibility is None or groups.community_safety is None:
		raise RuntimeError("Facilitator eligibility and community-safety providers are required")

	return create_wsgi_app(
		content, coping, professionals, groups, feedback, authenticate,
		max_request_bytes=max_request_bytes, audit=audit, privacy=privacy,
		intelligence=intelligence, evaluation=evaluation,
		request_metrics=request_metrics, rate_limiter=rate_limiter, resources=resources,
	)


__all__ = ["SharedTenantRateLimiter", "create_production_wsgi_app"]
