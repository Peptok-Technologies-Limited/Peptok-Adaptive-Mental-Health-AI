from __future__ import annotations

import hashlib
import hmac
import json
import logging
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
_REPORT_RECORD = "recommendation_evaluation_monthly_report"
_FEEDBACK_REPORT_RECORD = "recommendation_feedback_monthly_report"
_REPORT_POLICY_VERSION = "tenant_monthly_totals_v1"
_FEEDBACK_REPORT_POLICY_VERSION = "tenant_monthly_feedback_v1"
_LOGGER = logging.getLogger(__name__)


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


def _month_start(value: datetime) -> datetime:
	return value.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _next_month_start(value: datetime) -> datetime:
	if value.month == 12:
		return value.replace(year=value.year + 1, month=1)
	return value.replace(month=value.month + 1)


def _previous_month_start(value: datetime) -> datetime:
	if value.month == 1:
		return value.replace(year=value.year - 1, month=12)
	return value.replace(month=value.month - 1)


def _report_digest(report: Mapping[str, Any]) -> str:
	serialized = json.dumps(
		report, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False,
	)
	return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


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
			"event_id": event_id, "subject_ref": subject_ref,
			"consent_ref": consent_ref,
			"recommendation_id": recommendation_id,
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
		current_month = _month_start(datetime.now(timezone.utc))
		if since is None and until is None:
			end = current_month
			start = _previous_month_start(end)
		elif since is None or until is None:
			raise ValueError("since and until must specify one complete UTC calendar month")
		else:
			start = _timestamp(since, "since")
			end = _timestamp(until, "until")
			if (
				start != _month_start(start)
				or end != _next_month_start(start)
				or end > current_month
			):
				raise ValueError(
					"Reports are limited to complete, closed UTC calendar months",
				)

		period_id = start.strftime("%Y-%m")
		report_id = f"monthly:{period_id}"
		query = {
			"period": "utc_calendar_month",
			"since": start.isoformat(),
			"until_exclusive": end.isoformat(),
		}
		policy = {
			"version": _REPORT_POLICY_VERSION,
			"minimum_cohort_size": self.minimum_cohort_size,
			"maximum_events": self.max_events,
			"released_metrics": ["event_count", "distinct_subjects"],
			"subgroup_breakdowns": False,
		}
		query_id = hashlib.sha256(json.dumps(
			{
				"tenant_id": principal.tenant_id,
				"query": query,
				"policy": policy,
			},
			sort_keys=True, separators=(",", ":"), ensure_ascii=True,
		).encode("utf-8")).hexdigest()
		query_with_id = {**query, "query_id": query_id}
		existing = self.repository.get(
			principal.tenant_id, _REPORT_RECORD, report_id,
		)
		if existing is not None:
			return self._load_monthly_report(existing, query_with_id, policy, query_id)

		rows = self.repository.list(
			principal.tenant_id, _EVENT_RECORD, include_all_owners=True,
			limit=self.max_events,
		)
		filtered = self._consented_events(principal, rows, start, end)
		cohort = {
			item["subject_fingerprint"] for item in filtered
			if item.get("subject_fingerprint")
		}
		truncated = len(rows) == self.max_events
		if truncated:
			suppression_reason = "event_limit_reached"
		elif len(cohort) < self.minimum_cohort_size:
			suppression_reason = "cohort_below_minimum"
		else:
			suppression_reason = None
		report: dict[str, Any] = {
			"tenant_id": principal.tenant_id,
			"release_id": report_id,
			"query": query_with_id,
			"policy": policy,
			"suppressed": suppression_reason is not None,
			"truncated": truncated,
		}
		if suppression_reason is not None:
			report["reason"] = suppression_reason
		else:
			report.update({
				"event_count": len(filtered),
				"distinct_subjects": len(cohort),
			})

		data = {
			"query": query_with_id,
			"policy": policy,
			"query_id": query_id,
			"report": report,
			"report_digest": _report_digest(report),
		}
		try:
			self.repository.create(
				principal.tenant_id, _REPORT_RECORD, report_id, None, data,
				actor_ref=principal.subject,
			)
		except ValueError:
			existing = self.repository.get(
				principal.tenant_id, _REPORT_RECORD, report_id,
			)
			if existing is None:
				raise
			return self._load_monthly_report(existing, query_with_id, policy, query_id)
		persisted = self.repository.get(
			principal.tenant_id, _REPORT_RECORD, report_id,
		)
		if persisted is None:
			raise RuntimeError("Unable to verify persisted monthly analytics release")
		return self._load_monthly_report(persisted, query_with_id, policy, query_id)

	def feedback_report(
		self, principal: TenantPrincipal, *,
		since: datetime | str | None = None, until: datetime | str | None = None,
	) -> dict[str, Any]:
		"""Release consent-scoped aggregate relevance/usefulness signals, never outcomes."""
		authorize_tenant(principal, principal.tenant_id, EVALUATION_REPORT_READ_SCOPE)
		current_month = _month_start(datetime.now(timezone.utc))
		if since is None and until is None:
			end = current_month
			start = _previous_month_start(end)
		elif since is None or until is None:
			raise ValueError("since and until must specify one complete UTC calendar month")
		else:
			start = _timestamp(since, "since")
			end = _timestamp(until, "until")
			if (
				start != _month_start(start)
				or end != _next_month_start(start)
				or end > current_month
			):
				raise ValueError("Reports are limited to complete, closed UTC calendar months")

		period_id = start.strftime("%Y-%m")
		report_id = f"monthly-feedback:{period_id}"
		query = {
			"period": "utc_calendar_month",
			"since": start.isoformat(),
			"until_exclusive": end.isoformat(),
		}
		policy = {
			"version": _FEEDBACK_REPORT_POLICY_VERSION,
			"minimum_cohort_size": self.minimum_cohort_size,
			"maximum_events": self.max_events,
			"released_metrics": [
				"relevance_response_count", "relevant_rate",
				"usefulness_response_count", "useful_rate",
			],
			"subgroup_breakdowns": False,
		}
		query_id = hashlib.sha256(json.dumps(
			{
				"tenant_id": principal.tenant_id,
				"query": query,
				"policy": policy,
			},
			sort_keys=True, separators=(",", ":"), ensure_ascii=True,
		).encode("utf-8")).hexdigest()
		query_with_id = {**query, "query_id": query_id}
		existing = self.repository.get(
			principal.tenant_id, _FEEDBACK_REPORT_RECORD, report_id,
		)
		if existing is not None:
			return self._load_monthly_report(existing, query_with_id, policy, query_id)

		rows = self.repository.list(
			principal.tenant_id, _EVENT_RECORD, include_all_owners=True,
			limit=self.max_events,
		)
		filtered = [
			item for item in self._consented_events(principal, rows, start, end)
			if item.get("event_type") == "feedback_submitted"
		]
		latest_relevance: dict[tuple[str, str], tuple[tuple[str, str], str]] = {}
		latest_usefulness: dict[tuple[str, str], tuple[tuple[str, str], bool]] = {}
		for item in filtered:
			fingerprint = item.get("subject_fingerprint")
			recommendation_id = item.get("recommendation_id")
			event_id = item.get("event_id")
			if not all(isinstance(value, str) and value for value in (
				fingerprint, recommendation_id, event_id,
			)):
				raise RuntimeError("Persisted feedback event is missing its aggregation keys")
			pair = (fingerprint, recommendation_id)
			order = (_timestamp(item["occurred_at"], "occurred_at").isoformat(), event_id)
			current_relevance = latest_relevance.get(pair)
			if (
				item.get("feedback_type") in _FEEDBACK_TYPES
				and (current_relevance is None or order > current_relevance[0])
			):
				latest_relevance[pair] = (order, item["feedback_type"])
			usefulness = item.get("user_reported_usefulness")
			current_usefulness = latest_usefulness.get(pair)
			if (
				isinstance(usefulness, bool)
				and (current_usefulness is None or order > current_usefulness[0])
			):
				latest_usefulness[pair] = (order, usefulness)

		relevance_subjects = {pair[0] for pair in latest_relevance}
		usefulness_subjects = {pair[0] for pair in latest_usefulness}
		too_many_events = len(rows) == self.max_events
		suppression_reason = (
			"event_limit_reached" if too_many_events else
			"relevance_cohort_below_minimum"
			if len(relevance_subjects) < self.minimum_cohort_size else
			"usefulness_cohort_below_minimum"
			if latest_usefulness and len(usefulness_subjects) < self.minimum_cohort_size else
			None
		)
		report: dict[str, Any] = {
			"tenant_id": principal.tenant_id,
			"release_id": report_id,
			"query": query_with_id,
			"policy": policy,
			"suppressed": suppression_reason is not None,
		}
		if suppression_reason is not None:
			report["reason"] = suppression_reason
		else:
			relevance_count = len(latest_relevance)
			usefulness_count = len(latest_usefulness)
			report.update({
				"relevance_response_count": relevance_count,
				"relevant_rate": (
					sum(value == "relevant" for _, value in latest_relevance.values())
					/ relevance_count
				),
				"relevance_distinct_subjects": len(relevance_subjects),
				"usefulness_response_count": usefulness_count,
				"useful_rate": (
					sum(value is True for _, value in latest_usefulness.values())
					/ usefulness_count if usefulness_count else None
				),
				"usefulness_distinct_subjects": len(usefulness_subjects),
			})

		data = {
			"query": query_with_id,
			"policy": policy,
			"query_id": query_id,
			"report": report,
			"report_digest": _report_digest(report),
		}
		try:
			self.repository.create(
				principal.tenant_id, _FEEDBACK_REPORT_RECORD, report_id, None, data,
				actor_ref=principal.subject,
			)
		except ValueError:
			existing = self.repository.get(
				principal.tenant_id, _FEEDBACK_REPORT_RECORD, report_id,
			)
			if existing is None:
				raise
			return self._load_monthly_report(existing, query_with_id, policy, query_id)
		persisted = self.repository.get(
			principal.tenant_id, _FEEDBACK_REPORT_RECORD, report_id,
		)
		if persisted is None:
			raise RuntimeError("Unable to verify persisted monthly feedback release")
		return self._load_monthly_report(persisted, query_with_id, policy, query_id)

	def _consented_events(
		self, principal: TenantPrincipal, rows: tuple[dict[str, Any], ...],
		start: datetime, end: datetime,
	) -> list[dict[str, Any]]:
		consented: list[dict[str, Any]] = []
		for item in rows:
			occurred_at = _timestamp(item["occurred_at"], "occurred_at")
			if not start <= occurred_at < end:
				continue
			owner_ref = item.get("subject_ref")
			consent_ref = item.get("consent_ref")
			if not isinstance(owner_ref, str) or not isinstance(consent_ref, str):
				raise RuntimeError("Persisted evaluation event is missing consent provenance")
			try:
				authorized = verify_purpose_consent(
					self.consent_verifier, principal.tenant_id, owner_ref,
					consent_ref, DATA_PURPOSE_EVALUATION_ANALYTICS,
				)
			except Exception as error:
				_LOGGER.exception("Evaluation report consent verification failed")
				raise RuntimeError("Evaluation analytics consent status could not be verified") from error
			if authorized:
				consented.append(item)
		return consented

	@staticmethod
	def _load_monthly_report(
		record: Mapping[str, Any], query: Mapping[str, Any],
		policy: Mapping[str, Any], query_id: str,
	) -> dict[str, Any]:
		if (
			record.get("query") != query
			or record.get("policy") != policy
			or record.get("query_id") != query_id
		):
			raise RuntimeError(
				"The monthly analytics release already exists under a different query or policy",
			)
		report = record.get("report")
		stored_digest = record.get("report_digest")
		if (
			not isinstance(report, dict)
			or report.get("query") != query
			or report.get("policy") != policy
			or not isinstance(stored_digest, str)
			or re.fullmatch(r"[a-f0-9]{64}", stored_digest) is None
			or not hmac.compare_digest(stored_digest, _report_digest(report))
		):
			raise RuntimeError("Persisted monthly analytics release failed integrity validation")
		return report


def _event_data(record: Mapping[str, Any]) -> dict[str, Any]:
	fields = (
		"event_id", "subject_ref", "consent_ref", "subject_fingerprint",
		"recommendation_id", "pillar_id",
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
