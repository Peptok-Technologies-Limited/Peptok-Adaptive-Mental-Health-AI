from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from http import HTTPStatus
from typing import Any, Callable

from ..api import _AUTHENTICATION_REJECTION_ERRORS, Authenticator, StartResponse
from ..api_security import strict_json_loads
from ..integration import TenantPrincipal
from ..rate_limit import (
	RateLimitUnavailable,
	TenantRateLimiter,
	check_tenant_rate_limit,
	configure_tenant_rate_limiter,
)
from .contracts import PSEUDONYM_PATTERN, EmployerInsightObservation
from .service import EmployerInsightsService, EmployerInsightsUnavailableError

_OBSERVATION_FIELDS = {
	"observation_id",
	"subject_id",
	"consentPurpose",
	"source",
	"consent_ref",
	"observed_at",
	"indicator_code",
	"value",
	"context",
}
_CONTEXT_FIELDS = {"age_band", "organizational_unit"}
_LOGGER = logging.getLogger(__name__)


def create_wsgi_app(
	service: EmployerInsightsService,
	authenticate: Authenticator,
	*,
	max_request_bytes: int = 65_536,
	rate_limiter: TenantRateLimiter | None = None,
) -> Callable[..., list[bytes]]:
	if not isinstance(service, EmployerInsightsService):
		raise TypeError("service must be an EmployerInsightsService")
	if max_request_bytes < 1:
		raise ValueError("max_request_bytes must be positive")
	limiter = configure_tenant_rate_limiter(rate_limiter)

	def app(environ: dict[str, Any], start_response: StartResponse) -> list[bytes]:
		path = environ.get("PATH_INFO", "")
		method = environ.get("REQUEST_METHOD", "")
		if path not in {
			"/v1/enterprise-insights",
			"/v1/enterprise-insights/observations",
			"/v1/enterprise-insights/subjects/delete",
		}:
			return _json_response(start_response, HTTPStatus.NOT_FOUND, {"error": "not_found"})
		if path == "/v1/enterprise-insights" and method != "GET":
			return _json_response(start_response, HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method_not_allowed"})
		if path != "/v1/enterprise-insights" and method != "POST":
			return _json_response(start_response, HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method_not_allowed"})
		if environ.get("QUERY_STRING", ""):
			return _json_response(start_response, HTTPStatus.BAD_REQUEST, {"error": "query_parameters_not_supported"})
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

		request_id = environ.get("pamha.request_id", "employer-insights-request")
		try:
			if path == "/v1/enterprise-insights":
				report = service.report(principal, request_id)
				return _json_response(start_response, HTTPStatus.OK, _serialize_report(report))
			payload = _read_payload(environ, max_request_bytes)
			if path == "/v1/enterprise-insights/observations":
				observation = _observation_from_payload(payload)
				service.ingest(principal, observation, request_id)
				return _json_response(start_response, HTTPStatus.ACCEPTED, {"status": "accepted"})
			if set(payload) != {"subject_id"}:
				raise ValueError("Deletion request contains missing or unapproved fields")
			subject_id = payload["subject_id"]
			if not isinstance(subject_id, str) or not PSEUDONYM_PATTERN.fullmatch(subject_id):
				raise ValueError("subject_id must be a tenant-keyed HMAC-SHA-256 pseudonym")
			service.delete_subject(principal, subject_id, request_id)
			return _json_response(start_response, HTTPStatus.OK, {"status": "deleted"})
		except PermissionError:
			return _json_response(start_response, HTTPStatus.FORBIDDEN, {"error": "forbidden"})
		except EmployerInsightsUnavailableError:
			return _json_response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "employer_insights_unavailable"},
			)
		except ValueError:
			return _json_response(
				start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
				{"error": "invalid_request"},
			)
		except Exception as error:  # noqa: BLE001 - WSGI boundary returns no internal details.
			_LOGGER.error(
				"Employer insights operation failed",
				extra={"error_type": type(error).__name__},
			)
			return _json_response(
				start_response, HTTPStatus.INTERNAL_SERVER_ERROR,
				{"error": "processing_error"},
			)

	return app


def _read_payload(environ: dict[str, Any], max_request_bytes: int) -> dict[str, Any]:
	if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
		raise ValueError("Content-Type must be application/json")
	try:
		content_length = int(environ.get("CONTENT_LENGTH", ""))
	except (TypeError, ValueError) as error:
		raise ValueError("Content-Length is required") from error
	if content_length < 0 or content_length > max_request_bytes:
		raise ValueError("Request body exceeds the configured limit")
	payload = strict_json_loads(environ["wsgi.input"].read(content_length))
	if not isinstance(payload, dict):
		raise ValueError("Request body must be an object")
	return payload


def _observation_from_payload(payload: dict[str, Any]) -> EmployerInsightObservation:
	if set(payload) != _OBSERVATION_FIELDS:
		raise ValueError("Observation contains missing or unapproved fields")
	if payload["consentPurpose"] != "employer_insights" or payload["source"] != "self_report":
		raise ValueError("Observation purpose or source is not approved")
	context = payload["context"]
	if not isinstance(context, dict) or set(context) != _CONTEXT_FIELDS:
		raise ValueError("Observation context contains missing or unapproved fields")
	observed_at = payload["observed_at"]
	if not isinstance(observed_at, str):
		raise ValueError("observed_at must be a UTC timestamp")
	try:
		parsed_time = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
	except ValueError as error:
		raise ValueError("observed_at must be a UTC timestamp") from error
	if parsed_time.tzinfo is None or parsed_time.utcoffset() != timezone.utc.utcoffset(parsed_time):
		raise ValueError("observed_at must be a UTC timestamp")
	return EmployerInsightObservation(
		observation_id=payload["observation_id"],
		subject_id=payload["subject_id"],
		consent_ref=payload["consent_ref"],
		observed_at=parsed_time.astimezone(timezone.utc),
		indicator_code=payload["indicator_code"],
		value=payload["value"],
		age_band=context["age_band"],
		organizational_unit=context["organizational_unit"],
	)


def _serialize_report(report) -> dict[str, Any]:
	return {
		"contract_version": "v1",
		"period_start": report.period_start.isoformat(),
		"period_end": report.period_end.isoformat(),
		"methodology_status": report.methodology_status,
		"insights": [{
			"insight_id": insight.insight_id,
			"category": insight.category,
			"state": insight.state.value,
			"conclusion": insight.conclusion,
			"visualisation": {
				"type": insight.visualisation.type,
				"title": insight.visualisation.title,
				"items": [{
					"label": item.label,
					"state": item.state.value,
					"description": item.description,
				} for item in insight.visualisation.items],
			},
		} for insight in report.insights],
	}


def _json_response(
	start_response: StartResponse,
	status: HTTPStatus,
	body: dict[str, Any],
	extra_headers: list[tuple[str, str]] | None = None,
) -> list[bytes]:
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
