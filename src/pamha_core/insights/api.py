from __future__ import annotations

import json
import logging
from datetime import datetime
from http import HTTPStatus
from typing import Any, Callable

from ..api import _AUTHENTICATION_REJECTION_ERRORS, Authenticator, StartResponse
from ..api_security import strict_json_loads
from ..integration import TenantPrincipal
from ..intelligence.api import EngineUnavailableError
from ..rate_limit import (
	RateLimitUnavailable,
	TenantRateLimiter,
	check_tenant_rate_limit,
	configure_tenant_rate_limiter,
)
from ..score.contracts import ObservationOrigin
from .contracts import (
	InsightObservation,
	InsightReport,
	InsightRequest,
)
from .service import InsightAnalysisUnavailableError, WellbeingInsightService

_REQUEST_FIELDS = {
	"contract_version", "subject_ref", "consent_ref", "as_of", "period_days", "observations",
}
_OPTIONAL_REQUEST_FIELDS = {"include_journal_analysis", "include_habit_analysis"}
_OBSERVATION_FIELDS = {"observation_id", "indicator_code", "value", "observed_at", "origin"}
_OPTIONAL_OBSERVATION_FIELDS = {"evidence_ref", "topic_codes"}
_LOGGER = logging.getLogger(__name__)


def create_wsgi_app(service: WellbeingInsightService, authenticate: Authenticator,
					max_request_bytes: int = 262_144,
					rate_limiter: TenantRateLimiter | None = None) -> Callable[..., list[bytes]]:
	if max_request_bytes < 1:
		raise ValueError("max_request_bytes must be positive")
	limiter = configure_tenant_rate_limiter(rate_limiter)

	def app(environ: dict[str, Any], start_response: StartResponse) -> list[bytes]:
		if environ.get("PATH_INFO") != "/v1/insights/generate":
			return _json_response(start_response, HTTPStatus.NOT_FOUND, {"error": "not_found"})
		if environ.get("REQUEST_METHOD") != "POST":
			return _json_response(start_response, HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method_not_allowed"})
		if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
			return _json_response(start_response, HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
								 {"error": "unsupported_media_type"})
		authorization = environ.get("HTTP_AUTHORIZATION", "").split()
		if len(authorization) != 2 or authorization[0].casefold() != "bearer":
			return _unauthorized(start_response)
		try:
			principal = authenticate(authorization[1])
		except _AUTHENTICATION_REJECTION_ERRORS:
			return _unauthorized(start_response)
		if not isinstance(principal, TenantPrincipal):
			return _unauthorized(start_response)
		try:
			decision = check_tenant_rate_limit(limiter, principal.tenant_id)
		except RateLimitUnavailable:
			return _json_response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "rate_limiter_unavailable"},
			)
		if not decision.allowed:
			return _json_response(
				start_response, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"},
				[("Retry-After", str(decision.retry_after_seconds))],
			)
		try:
			content_length = int(environ.get("CONTENT_LENGTH", ""))
		except ValueError:
			return _json_response(start_response, HTTPStatus.LENGTH_REQUIRED,
								 {"error": "content_length_required"})
		if content_length < 0 or content_length > max_request_bytes:
			return _json_response(start_response, HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
								 {"error": "request_too_large"})
		try:
			payload = strict_json_loads(environ["wsgi.input"].read(content_length))
			if (
				not isinstance(payload, dict)
				or not _REQUEST_FIELDS.issubset(payload)
				or set(payload).difference(_REQUEST_FIELDS | _OPTIONAL_REQUEST_FIELDS)
			):
				raise ValueError("Request fields do not match insights contract v1")
			if not isinstance(payload["as_of"], str) or not isinstance(payload["observations"], list):
				raise ValueError("as_of must be a timestamp and observations must be an array")
			observations = []
			for item in payload["observations"]:
				if (not isinstance(item, dict) or not _OBSERVATION_FIELDS.issubset(item)
						or set(item) - _OBSERVATION_FIELDS - _OPTIONAL_OBSERVATION_FIELDS):
					raise ValueError("Observation has missing or unknown fields")
				if not isinstance(item["observed_at"], str):
					raise ValueError("observed_at must be a timestamp")
				topics = item.get("topic_codes", [])
				if not isinstance(topics, list):
					raise ValueError("topic_codes must be an array")
				observations.append(InsightObservation(
					observation_id=item["observation_id"],
					indicator_code=item["indicator_code"],
					value=item["value"],
					observed_at=datetime.fromisoformat(item["observed_at"].replace("Z", "+00:00")),
					origin=ObservationOrigin(item["origin"]),
					evidence_ref=item.get("evidence_ref"),
					topic_codes=tuple(topics),
				))
			request = InsightRequest(
				subject_ref=payload["subject_ref"],
				consent_ref=payload["consent_ref"],
				as_of=datetime.fromisoformat(payload["as_of"].replace("Z", "+00:00")),
				period_days=payload["period_days"],
				observations=tuple(observations),
				contract_version=payload["contract_version"],
				include_journal_analysis=payload.get("include_journal_analysis", False),
				include_habit_analysis=payload.get("include_habit_analysis", False),
			)
		except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
			return _json_response(start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
								 {"error": "invalid_request", "message": str(exc)})
		try:
			report = service.generate(principal, principal.tenant_id, request)
		except PermissionError:
			return _json_response(start_response, HTTPStatus.FORBIDDEN, {"error": "forbidden"})
		except InsightAnalysisUnavailableError:
			return _json_response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "analysis_unavailable"},
			)
		except ValueError as exc:
			return _json_response(start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
								 {"error": "invalid_request", "message": str(exc)})
		except EngineUnavailableError:
			return _json_response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "analysis_unavailable"},
			)
		except Exception as exc:  # noqa: BLE001 - analyzer and backend failures map to a generic WSGI 500.
			_LOGGER.error(
				"Insights service operation failed",
				extra={"error_type": type(exc).__name__},
			)
			return _json_response(start_response, HTTPStatus.INTERNAL_SERVER_ERROR,
								 {"error": "processing_error"})
		return _json_response(start_response, HTTPStatus.OK, _serialize(report))

	return app


def _json_response(start_response: StartResponse, status: HTTPStatus,
				   body: dict[str, Any],
				   extra_headers: list[tuple[str, str]] | None = None) -> list[bytes]:
	encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
	headers = [
		("Content-Type", "application/json; charset=utf-8"),
		("Content-Length", str(len(encoded))),
		("Cache-Control", "no-store"),
		("X-Content-Type-Options", "nosniff"),
		("X-Frame-Options", "DENY"),
		("Referrer-Policy", "no-referrer"),
	]
	if status is HTTPStatus.UNAUTHORIZED:
		headers.append(("WWW-Authenticate", "Bearer"))
	if extra_headers:
		headers.extend(extra_headers)
	start_response(f"{status.value} {status.phrase}", headers)
	return [encoded]


def _unauthorized(start_response: StartResponse) -> list[bytes]:
	return _json_response(start_response, HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})


def _serialize(report: InsightReport) -> dict[str, Any]:
	return {
		"contract_version": report.contract_version,
		"report_id": report.report_id,
		"tenant_id": report.tenant_id,
		"subject_ref": report.subject_ref,
		"period_start": report.period_start.isoformat(),
		"period_end": report.period_end.isoformat(),
		"observed_days": report.observed_days,
		"expected_days": report.expected_days,
		"data_coverage": report.data_coverage,
		"excluded_non_self_report_count": report.excluded_non_self_report_count,
		"methodology_version": report.methodology_version,
		"generated_at": report.generated_at.isoformat(),
		"insights": [{
			"insight_id": insight.insight_id,
			"category": insight.category,
			"observation": insight.observation,
			"evidence_summary": insight.evidence_summary,
			"evidence_refs": list(insight.evidence_refs),
			"period_start": insight.period_start.isoformat(),
			"period_end": insight.period_end.isoformat(),
			"classification": insight.classification.value,
			"confidence": insight.confidence,
			"confidence_basis": insight.confidence_basis,
			"limitations": list(insight.limitations),
			"suggested_next_steps": list(insight.suggested_next_steps),
			"methodology_version": insight.methodology_version,
		} for insight in report.insights],
	}