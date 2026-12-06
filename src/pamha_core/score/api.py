from __future__ import annotations

import json
import logging
from datetime import datetime
from http import HTTPStatus
from typing import Any, Callable

from ..api import _AUTHENTICATION_REJECTION_ERRORS, Authenticator, StartResponse
from ..api_security import strict_json_loads
from ..consent import ConsentVerificationUnavailable
from ..integration import TenantPrincipal
from ..rate_limit import (
	RateLimitUnavailable,
	TenantRateLimiter,
	check_tenant_rate_limit,
	configure_tenant_rate_limiter,
)
from .contracts import (
	ObservationOrigin,
	WellbeingObservation,
	WellbeingScoreRequest,
	WellbeingScoreResult,
)
from .service import WellbeingScoreService

_SCORE_FIELDS = {"contract_version", "subject_ref", "consent_ref", "as_of", "period_days", "observations"}
_OBSERVATION_FIELDS = {"observation_id", "indicator_code", "value", "observed_at", "origin"}
_OBSERVATION_OPTIONAL_FIELDS = {"evidence_ref"}
_LOGGER = logging.getLogger(__name__)


def create_wsgi_app(service: WellbeingScoreService, authenticate: Authenticator,
					max_request_bytes: int = 262_144,
					rate_limiter: TenantRateLimiter | None = None) -> Callable[..., list[bytes]]:
	if max_request_bytes < 1:
		raise ValueError("max_request_bytes must be positive")
	limiter = configure_tenant_rate_limiter(rate_limiter)

	def app(environ: dict[str, Any], start_response: StartResponse) -> list[bytes]:
		path = environ.get("PATH_INFO")
		if path not in ("/v1/scores/calculate", "/v1/scores/history", "/v1/scores/history/delete"):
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
			if not isinstance(payload, dict):
				raise ValueError("Request must be a JSON object")
			if path == "/v1/scores/calculate":
				if set(payload) != _SCORE_FIELDS or not isinstance(payload["observations"], list):
					raise ValueError("Request fields do not match score contract v1")
				observations = []
				for item in payload["observations"]:
					if (not isinstance(item, dict) or not _OBSERVATION_FIELDS.issubset(item)
							or set(item) - _OBSERVATION_FIELDS - _OBSERVATION_OPTIONAL_FIELDS):
						raise ValueError("Observation has missing or unknown fields")
					if not isinstance(item["observed_at"], str):
						raise ValueError("observed_at must be an ISO 8601 timestamp")
					observations.append(WellbeingObservation(
						observation_id=item["observation_id"],
						indicator_code=item["indicator_code"],
						value=item["value"],
						observed_at=datetime.fromisoformat(item["observed_at"].replace("Z", "+00:00")),
						origin=ObservationOrigin(item["origin"]),
						evidence_ref=item.get("evidence_ref"),
					))
				if not isinstance(payload["as_of"], str):
					raise ValueError("as_of must be an ISO 8601 timestamp")
				request = WellbeingScoreRequest(
					subject_ref=payload["subject_ref"],
					consent_ref=payload["consent_ref"],
					as_of=datetime.fromisoformat(payload["as_of"].replace("Z", "+00:00")),
					period_days=payload["period_days"],
					observations=tuple(observations),
					contract_version=payload["contract_version"],
				)
			elif path == "/v1/scores/history":
				if not set(payload).issubset({"subject_ref", "consent_ref", "limit"}) or not {
					"subject_ref", "consent_ref"
				}.issubset(payload):
					raise ValueError("History request requires subject_ref and consent_ref")
				if not isinstance(payload["subject_ref"], str) or not isinstance(payload["consent_ref"], str):
					raise ValueError("subject_ref and consent_ref must be strings")
			else:
				if set(payload) != {"subject_ref"} or not isinstance(payload["subject_ref"], str):
					raise ValueError("Delete request requires subject_ref only")
		except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
			return _json_response(start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
								 {"error": "invalid_request", "message": str(exc)})
		try:
			if path == "/v1/scores/calculate":
				result = service.calculate(principal, principal.tenant_id, request)
				return _json_response(start_response, HTTPStatus.OK, _serialize(result))
			if path == "/v1/scores/history":
				results = service.history(principal, principal.tenant_id, payload["subject_ref"],
									  payload["consent_ref"], payload.get("limit", 100))
				return _json_response(start_response, HTTPStatus.OK, {"scores": [_serialize(item) for item in results]})
			deleted = service.delete_subject(principal, principal.tenant_id, payload["subject_ref"])
			return _json_response(start_response, HTTPStatus.OK, {"deleted_scores": deleted})
		except ConsentVerificationUnavailable:
			return _json_response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "authorization_unavailable"},
			)
		except PermissionError:
			return _json_response(start_response, HTTPStatus.FORBIDDEN, {"error": "forbidden"})
		except ValueError as exc:
			return _json_response(start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
								 {"error": "invalid_request", "message": str(exc)})
		except Exception as exc:  # noqa: BLE001 - scoring and repository failures map to a generic WSGI 500.
			_LOGGER.error(
				"Score service operation failed",
				extra={"error_type": type(exc).__name__},
			)
			return _json_response(start_response, HTTPStatus.INTERNAL_SERVER_ERROR,
								 {"error": "processing_error"})
		return _json_response(start_response, HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "processing_error"})

	return app


def _json_response(start_response: StartResponse, status: HTTPStatus,
				   body: dict[str, Any]) -> list[bytes]:
		encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
		start_response(f"{status.value} {status.phrase}", [
			("Content-Type", "application/json; charset=utf-8"),
			("Content-Length", str(len(encoded))),
			("Cache-Control", "no-store"),
			("X-Content-Type-Options", "nosniff"),
			("X-Frame-Options", "DENY"),
			("Referrer-Policy", "no-referrer"),
			*( [("WWW-Authenticate", "Bearer")] if status is HTTPStatus.UNAUTHORIZED else [] ),
		])
		return [encoded]


def _unauthorized(start_response: StartResponse) -> list[bytes]:
	return _json_response(start_response, HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})


def _serialize(result: WellbeingScoreResult) -> dict[str, Any]:
	return {
		"contract_version": result.contract_version,
		"score_id": result.score_id,
		"tenant_id": result.tenant_id,
		"subject_ref": result.subject_ref,
		"consent_ref": result.consent_ref,
		"status": result.status.value,
		"overall_score": result.overall_score,
		"dimensions": [{
			"dimension": item.dimension,
			"score": item.score,
			"observed_indicators": item.observed_indicators,
			"expected_indicators": item.expected_indicators,
			"coverage": item.coverage,
		} for item in result.dimensions],
		"period_start": result.period_start.isoformat(),
		"period_end": result.period_end.isoformat(),
		"period_days": result.period_days,
		"observed_indicators": result.observed_indicators,
		"expected_indicators": result.expected_indicators,
		"observation_days": result.observation_days,
		"data_coverage": result.data_coverage,
		"temporal_coverage": result.temporal_coverage,
		"coverage_confidence": result.coverage_confidence,
		"excluded_non_self_report_count": result.excluded_non_self_report_count,
		"methodology_version": result.methodology_version,
		"calculated_at": result.calculated_at.isoformat(),
		"previous_score_id": result.previous_score_id,
		"previous_overall_score": result.previous_overall_score,
		"overall_change": result.overall_change,
		"clinical_validation_status": result.clinical_validation_status,
		"limitations": list(result.limitations),
	}