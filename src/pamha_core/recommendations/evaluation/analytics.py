from __future__ import annotations

import hashlib
import hmac
import math
import re
from collections import Counter, defaultdict, deque
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any, Mapping

from ...consent import verify_purpose_consent
from ...data.governance.retention import (
	DataRetentionPolicy,
	retention_expiry,
	validate_retention_policy,
)
from ...integration import TenantPrincipal, authorize_tenant
from ..intelligence.contracts import ConsentVerifier
from ..storage import RecommendationRepository

DATA_PURPOSE_EVALUATION_ANALYTICS = "pamha.recommendations.evaluation_analytics"
EVALUATION_EVENT_WRITE_SCOPE = "recommendations:evaluation:events:write"
EVALUATION_REPORT_READ_SCOPE = "recommendations:evaluation:reports:read"
OPERATIONS_REPORT_READ_SCOPE = "recommendations:operations:metrics:read"

_EVENT_TYPES = frozenset({
	"generated", "delivered", "displayed", "viewed", "saved", "dismissed",
	"started", "completed", "feedback_submitted", "safety_restricted",
	"eligibility_excluded",
})
_RECOMMENDATION_EVENT_TYPES = frozenset({
	"delivered", "displayed", "viewed", "saved", "dismissed", "started",
	"completed", "feedback_submitted",
})
_FEEDBACK_TYPES = frozenset({"relevant", "not_relevant"})
_ENGAGEMENT_TYPES = frozenset({"not_started", "started", "completed", "saved", "dismissed"})
_PILLARS = frozenset({"REC-001", "REC-002", "REC-003", "REC-004"})
_OPAQUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_EVENT_RECORD = "recommendation_evaluation_event"
_RECOMMENDATION_RECORD = "recommendation"


def _opaque(value: Any, name: str) -> str:
	if not isinstance(value, str) or not _OPAQUE.fullmatch(value):
		raise ValueError(f"{name} must be a non-empty opaque reference")
	return value


def _timestamp(value: Any, name: str) -> datetime:
	if isinstance(value, str):
		try:
			value = datetime.fromisoformat(value.replace("Z", "+00:00"))
		except ValueError as error:
			raise ValueError(f"{name} must be an ISO timezone-aware datetime") from error
	if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
		raise ValueError(f"{name} must be timezone-aware")
	return value.astimezone(timezone.utc)


class RecommendationEvaluationAnalytics:
	"""Consent-scoped, metadata-only reference event capture and tenant aggregation."""

	def __init__(
		self,
		repository: RecommendationRepository,
		consent_verifier: ConsentVerifier,
		*,
		subject_fingerprint_key: bytes,
		retention_days: int | None = None,
		retention_policy: DataRetentionPolicy | None = None,
		max_events: int = 500,
		minimum_cohort_size: int = 5,
	):
		if retention_days is not None and (
			not isinstance(retention_days, int) or isinstance(retention_days, bool)
			or retention_days < 1
		):
			raise ValueError("retention_days must be a positive integer")
		if (
			not isinstance(max_events, int) or isinstance(max_events, bool)
			or not 1 <= max_events <= 500
		):
			raise ValueError("max_events must be between 1 and 500")
		if (
			not isinstance(minimum_cohort_size, int) or isinstance(minimum_cohort_size, bool)
			or not 2 <= minimum_cohort_size <= 1000
		):
			raise ValueError("minimum_cohort_size must be between 2 and 1000")
		if not isinstance(subject_fingerprint_key, bytes) or len(subject_fingerprint_key) < 32:
			raise ValueError("subject_fingerprint_key must contain at least 32 secret bytes")
		self.repository = repository
		self.consent_verifier = consent_verifier
		self.subject_fingerprint_key = subject_fingerprint_key
		validate_retention_policy(retention_policy)
		self.retention_days = retention_days
		self.retention_policy = retention_policy
		self.max_events = max_events
		self.minimum_cohort_size = minimum_cohort_size

	def record_event(
		self, principal: TenantPrincipal, payload: dict[str, Any],
	) -> dict[str, Any]:
		authorize_tenant(principal, principal.tenant_id, EVALUATION_EVENT_WRITE_SCOPE)
		allowed = {
			"event_id", "subject_ref", "consent_ref", "recommendation_id",
			"pillar_id", "event_type", "occurred_at", "recommendation_version",
			"configuration_version", "feedback_type", "engagement_status",
			"user_reported_usefulness",
		}
		required = {
			"event_id", "subject_ref", "consent_ref", "event_type", "occurred_at",
		}
		if not isinstance(payload, dict) or set(payload).difference(allowed):
			raise ValueError("Evaluation event contains unsupported fields")
		if not required.issubset(payload):
			raise ValueError("Evaluation event is missing required fields")
		event_id = _opaque(payload["event_id"], "event_id")
		subject_ref = _opaque(payload["subject_ref"], "subject_ref")
		consent_ref = _opaque(payload["consent_ref"], "consent_ref")
		event_type = payload["event_type"]
		if not isinstance(event_type, str) or event_type not in _EVENT_TYPES:
			raise ValueError("event_type is not supported")
		occurred_at = _timestamp(payload["occurred_at"], "occurred_at")
		now = datetime.now(timezone.utc)
		if occurred_at > now + timedelta(minutes=5):
			raise ValueError("occurred_at cannot be in the future")
		if occurred_at < now - timedelta(days=365):
			raise ValueError("occurred_at is outside the accepted one-year ingestion window")
		recommendation_id = payload.get("recommendation_id")
		pillar_id = payload.get("pillar_id")
		if event_type in _RECOMMENDATION_EVENT_TYPES:
			recommendation_id = _opaque(recommendation_id, "recommendation_id")
			if not isinstance(pillar_id, str) or pillar_id not in _PILLARS:
				raise ValueError("pillar_id must be an official pillar for recommendation events")
			record = self.repository.get(
				principal.tenant_id, _RECOMMENDATION_RECORD,
				recommendation_id, owner_ref=subject_ref,
			)
			if record is None:
				raise ValueError("Recommendation not found for the authorized subject")
			recommendation = record.get("recommendation", {})
			if not isinstance(recommendation, Mapping) or recommendation.get("pillar_id") != pillar_id:
				raise ValueError("pillar_id does not match the stored recommendation")
		elif recommendation_id is not None:
			recommendation_id = _opaque(recommendation_id, "recommendation_id")
		if pillar_id is not None and (
			not isinstance(pillar_id, str) or pillar_id not in _PILLARS
		):
			raise ValueError("pillar_id must be an official pillar")
		if event_type == "feedback_submitted":
			if (
				not isinstance(payload.get("feedback_type"), str)
				or payload["feedback_type"] not in _FEEDBACK_TYPES
			):
				raise ValueError("feedback_type is required and must be a supported category")
		elif "feedback_type" in payload:
			raise ValueError("feedback_type is only valid for feedback_submitted events")
		engagement = payload.get("engagement_status")
		if engagement is not None and (
			not isinstance(engagement, str) or engagement not in _ENGAGEMENT_TYPES
		):
			raise ValueError("engagement_status is not supported")
		usefulness = payload.get("user_reported_usefulness")
		if usefulness is not None and (
			event_type != "feedback_submitted" or not isinstance(usefulness, bool)
		):
			raise ValueError("user_reported_usefulness must be boolean and attached to feedback_submitted")
		recommendation_version = payload.get("recommendation_version")
		configuration_version = payload.get("configuration_version")
		for name, version in (
			("recommendation_version", recommendation_version),
			("configuration_version", configuration_version),
		):
			if version is not None and (
				not isinstance(version, str) or not version.strip() or len(version) > 80
			):
				raise ValueError(f"{name} must be a non-empty string of at most 80 characters")
		if not verify_purpose_consent(
			self.consent_verifier,
			principal.tenant_id,
			subject_ref,
			consent_ref,
			DATA_PURPOSE_EVALUATION_ANALYTICS,
		):
			raise PermissionError("Current evaluation-analytics consent is required")
		data = {
			"event_id": event_id, "recommendation_id": recommendation_id,
			"subject_fingerprint": hmac.new(
				self.subject_fingerprint_key,
				f"{principal.tenant_id}:{subject_ref}".encode("utf-8"),
				hashlib.sha256,
			).hexdigest(),
			"pillar_id": pillar_id, "event_type": event_type,
			"occurred_at": occurred_at.isoformat(),
			"recommendation_version": recommendation_version,
			"configuration_version": configuration_version,
			"feedback_type": payload.get("feedback_type"),
			"engagement_status": engagement,
			"user_reported_usefulness": usefulness,
		}
		existing = self.repository.get(
			principal.tenant_id, _EVENT_RECORD, event_id, owner_ref=subject_ref,
		)
		if existing is not None:
			if _event_data(existing) != data:
				raise ValueError("Duplicate event_id has a different payload")
			return {"event_id": event_id, "accepted": True, "duplicate": True}
		try:
			self.repository.create(
				principal.tenant_id, _EVENT_RECORD, event_id, subject_ref, data,
				actor_ref=principal.subject,
				expires_at=retention_expiry(
					self.retention_policy, "recommendation_analytics",
					override_days=self.retention_days, created_at=now,
				),
			)
		except ValueError as error:
			existing = self.repository.get(
				principal.tenant_id, _EVENT_RECORD, event_id, owner_ref=subject_ref,
			)
			if existing is None or _event_data(existing) != data:
				raise error
			return {"event_id": event_id, "accepted": True, "duplicate": True}
		return {"event_id": event_id, "accepted": True, "duplicate": False}

	def report(
		self, principal: TenantPrincipal, *,
		since: datetime | str | None = None, until: datetime | str | None = None,
	) -> dict[str, Any]:
		authorize_tenant(principal, principal.tenant_id, EVALUATION_REPORT_READ_SCOPE)
		start = _timestamp(since, "since") if since is not None else datetime.min.replace(tzinfo=timezone.utc)
		end = _timestamp(until, "until") if until is not None else datetime.now(timezone.utc)
		if start >= end:
			raise ValueError("since must be earlier than until")
		rows = self.repository.list(
			principal.tenant_id, _EVENT_RECORD, include_all_owners=True,
			limit=self.max_events,
		)
		filtered = [
			item for item in rows
			if start <= _timestamp(item["occurred_at"], "occurred_at") <= end
		]
		cohort = {
			item["subject_fingerprint"] for item in filtered
			if item.get("subject_fingerprint")
		}
		report: dict[str, Any] = {
			"tenant_id": principal.tenant_id,
			"window": {"since": start.isoformat(), "until": end.isoformat()},
			"truncated": len(rows) == self.max_events,
			"suppressed": len(cohort) < self.minimum_cohort_size,
			"minimum_cohort_size": self.minimum_cohort_size,
		}
		if report["suppressed"]:
			report["reason"] = "cohort_below_minimum"
			return report
		by_type = Counter(item["event_type"] for item in filtered)
		by_pillar: dict[str, dict[str, int]] = defaultdict(dict)
		for item in filtered:
			pillar = item.get("pillar_id")
			if pillar:
				counts = by_pillar[pillar]
				counts[item["event_type"]] = counts.get(item["event_type"], 0) + 1
		relevance_feedback = Counter(
			item["feedback_type"] for item in filtered if item.get("feedback_type") is not None
		)
		usefulness = Counter(
			"useful" if item["user_reported_usefulness"] else "not_useful"
			for item in filtered if item.get("user_reported_usefulness") is not None
		)
		engagement = Counter(
			item["engagement_status"] for item in filtered
			if item.get("engagement_status") is not None
		)
		report.update({
			"event_count": len(filtered),
			"distinct_subjects": len(cohort),
			"by_event_type": dict(sorted(by_type.items())),
			"by_pillar": {key: dict(sorted(value.items())) for key, value in sorted(by_pillar.items())},
			"relevance_feedback": dict(sorted(relevance_feedback.items())),
			"user_reported_usefulness": dict(sorted(usefulness.items())),
			"engagement_statuses": dict(sorted(engagement.items())),
		})
		return report


def _event_data(record: Mapping[str, Any]) -> dict[str, Any]:
	fields = (
		"event_id", "subject_fingerprint", "recommendation_id", "pillar_id",
		"event_type", "occurred_at",
		"recommendation_version", "configuration_version", "feedback_type",
		"engagement_status", "user_reported_usefulness",
	)
	return {name: record.get(name) for name in fields}


class RequestMetrics:
	"""Bounded in-process request samples; use a production telemetry backend for durability."""

	def __init__(self, *, max_samples_per_tenant: int = 10_000):
		if not isinstance(max_samples_per_tenant, int) or isinstance(max_samples_per_tenant, bool) or max_samples_per_tenant < 1:
			raise ValueError("max_samples_per_tenant must be a positive integer")
		self.max_samples_per_tenant = max_samples_per_tenant
		self._lock = Lock()
		self._totals: dict[str, int] = Counter()
		self._statuses: dict[str, Counter[int]] = defaultdict(Counter)
		self._routes: dict[str, Counter[str]] = defaultdict(Counter)
		self._durations: dict[str, deque[float]] = {}

	def record(
		self, tenant_id: str, method: str, route: str,
		status_code: int, duration_ms: float,
	) -> None:
		if any(
			not isinstance(value, str) or not value.strip()
			for value in (tenant_id, method, route)
		):
			raise ValueError("tenant, method, and route labels are required")
		if not isinstance(status_code, int) or isinstance(status_code, bool) or not 100 <= status_code <= 599:
			raise ValueError("status_code must be an HTTP status")
		if (
			isinstance(duration_ms, bool) or not isinstance(duration_ms, (int, float))
			or not math.isfinite(duration_ms) or duration_ms < 0
		):
			raise ValueError("duration_ms must be finite and non-negative")
		with self._lock:
			self._totals[tenant_id] = self._totals.get(tenant_id, 0) + 1
			self._statuses[tenant_id][status_code] += 1
			self._routes[tenant_id][f"{method.upper()} {route}"] += 1
			samples = self._durations.get(tenant_id)
			if samples is None:
				samples = deque(maxlen=self.max_samples_per_tenant)
				self._durations[tenant_id] = samples
			samples.append(float(duration_ms))

	def report(self, principal: TenantPrincipal) -> dict[str, Any]:
		authorize_tenant(principal, principal.tenant_id, OPERATIONS_REPORT_READ_SCOPE)
		with self._lock:
			tenant_id = principal.tenant_id
			samples = sorted(self._durations.get(tenant_id, ()))
			count = self._totals.get(tenant_id, 0)
			statuses = dict(sorted(self._statuses.get(tenant_id, {}).items()))
			routes = dict(sorted(self._routes.get(tenant_id, {}).items()))
		return {
			"tenant_id": tenant_id,
			"sample_count": len(samples),
			"sample_capacity": self.max_samples_per_tenant,
			"requests_total": count,
			"responses_by_status": {str(key): value for key, value in statuses.items()},
			"client_error_count": sum(value for code, value in statuses.items() if 400 <= code < 500),
			"server_error_count": sum(value for code, value in statuses.items() if code >= 500),
			"http_error_rate": (
				sum(value for code, value in statuses.items() if code >= 400) / count
				if count else None
			),
			"requests_by_route": routes,
			"latency_ms": {
				"p50": _percentile(samples, 0.50),
				"p95": _percentile(samples, 0.95),
				"p99": _percentile(samples, 0.99),
			},
			"durable": False,
		}


def _percentile(samples: list[float], percentile: float) -> float | None:
	if not samples:
		return None
	index = max(0, math.ceil(percentile * len(samples)) - 1)
	return round(samples[index], 3)
