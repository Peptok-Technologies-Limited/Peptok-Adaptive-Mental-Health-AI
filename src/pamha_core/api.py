from __future__ import annotations

import json
import logging
from datetime import datetime
from http import HTTPStatus
from typing import Any, Callable

from jwt.exceptions import PyJWTError

from .api_security import strict_json_loads
from .assessment_instruments import AssessmentInstrumentUnavailable
from .integration import (
	AssessmentRequest,
	AssessmentResponse,
	AssessmentService,
	TenantPrincipal,
)
from .rate_limit import (
	RateLimitUnavailable,
	TenantRateLimiter,
	check_tenant_rate_limit,
	configure_tenant_rate_limiter,
)

Authenticator = Callable[[str], TenantPrincipal]
StartResponse = Callable[..., Any]
_REQUEST_FIELDS = {"contract_version", "subject_ref", "observed_at", "capabilities", "signals"}
_OPTIONAL_REQUEST_FIELDS = {"instrument_id", "instrument_version"}
_AUTHENTICATION_REJECTION_ERRORS = (PyJWTError, PermissionError, TypeError, ValueError)
_LOGGER = logging.getLogger(__name__)


def _response(start_response: StartResponse, status: HTTPStatus, body: dict[str, Any],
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
	if extra_headers:
		headers.extend(extra_headers)
	start_response(f"{status.value} {status.phrase}", headers)
	return [encoded]


def _error(start_response: StartResponse, status: HTTPStatus, code: str, message: str,
		   extra_headers: list[tuple[str, str]] | None = None) -> list[bytes]:
	return _response(start_response, status, {"error": code, "message": message}, extra_headers)


def _serialize_response(response: AssessmentResponse) -> dict[str, Any]:
	return {
		"contract_version": response.contract_version,
		"assessment_id": response.assessment_id,
		"subject_ref": response.subject_ref,
		"generated_at": response.generated_at.isoformat(),
		"outputs": [{
			"capability": output.capability,
			"value": output.value,
			"explanations": list(output.explanations),
			"confidence": output.confidence,
			"safety_flags": list(output.safety_flags),
		} for output in response.outputs],
	}


def create_wsgi_app(service: AssessmentService, authenticate: Authenticator,
					max_request_bytes: int = 1_048_576,
					rate_limiter: TenantRateLimiter | None = None) -> Callable[..., list[bytes]]:
	"""Create a REST adapter; authenticate must verify credentials and return a trusted principal."""
	if max_request_bytes < 1:
		raise ValueError("max_request_bytes must be positive")
	limiter = configure_tenant_rate_limiter(rate_limiter)

	def app(environ: dict[str, Any], start_response: StartResponse) -> list[bytes]:
		if environ.get("PATH_INFO") != "/v1/assessments":
			return _error(start_response, HTTPStatus.NOT_FOUND, "not_found", "Resource not found")
		if environ.get("REQUEST_METHOD") != "POST":
			return _error(start_response, HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed", "Use POST")
		if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
			return _error(start_response, HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "unsupported_media_type",
					  "Content-Type must be application/json")
		authorization = environ.get("HTTP_AUTHORIZATION", "").split()
		if len(authorization) != 2 or authorization[0].casefold() != "bearer":
			return _error(start_response, HTTPStatus.UNAUTHORIZED, "unauthorized",
					  "Valid bearer credentials are required", [("WWW-Authenticate", "Bearer")])
		try:
			principal = authenticate(authorization[1])
		except _AUTHENTICATION_REJECTION_ERRORS:
			return _error(start_response, HTTPStatus.UNAUTHORIZED, "unauthorized",
					  "Valid bearer credentials are required", [("WWW-Authenticate", "Bearer")])
		if not isinstance(principal, TenantPrincipal):
			return _error(start_response, HTTPStatus.UNAUTHORIZED, "unauthorized",
					  "Valid bearer credentials are required", [("WWW-Authenticate", "Bearer")])
		try:
			decision = check_tenant_rate_limit(limiter, principal.tenant_id)
		except RateLimitUnavailable:
			return _error(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				"rate_limiter_unavailable", "Request limit cannot be verified",
			)
		if not decision.allowed:
			return _error(start_response, HTTPStatus.TOO_MANY_REQUESTS, "rate_limited",
					  "Request limit exceeded", [("Retry-After", str(decision.retry_after_seconds))])
		try:
			content_length = int(environ.get("CONTENT_LENGTH", ""))
		except ValueError:
			return _error(start_response, HTTPStatus.LENGTH_REQUIRED, "content_length_required",
					  "A valid Content-Length is required")
		if content_length < 0 or content_length > max_request_bytes:
			return _error(start_response, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request_too_large",
					  "Request exceeds the configured size limit")
		try:
			payload = strict_json_loads(environ["wsgi.input"].read(content_length))
			if (
				not isinstance(payload, dict)
				or not _REQUEST_FIELDS.issubset(payload)
				or set(payload).difference(_REQUEST_FIELDS | _OPTIONAL_REQUEST_FIELDS)
			):
				raise ValueError("Request fields do not match assessment contract v1")
			observed_at = payload["observed_at"]
			if not isinstance(observed_at, str):
				raise ValueError("observed_at must be an ISO 8601 timestamp")
			if not isinstance(payload["capabilities"], list):
				raise ValueError("capabilities must be an array")
			request = AssessmentRequest(
				subject_ref=payload["subject_ref"],
				observed_at=datetime.fromisoformat(observed_at.replace("Z", "+00:00")),
				signals=payload["signals"],
				capabilities=tuple(payload["capabilities"]),
				contract_version=payload["contract_version"],
				instrument_id=payload.get("instrument_id"),
				instrument_version=payload.get("instrument_version"),
			)
		except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
			return _error(start_response, HTTPStatus.UNPROCESSABLE_ENTITY, "invalid_request", str(exc))
		try:
			result = service.assess(principal, principal.tenant_id, request)
		except AssessmentInstrumentUnavailable:
			return _error(
				start_response,
				HTTPStatus.SERVICE_UNAVAILABLE,
				"instrument_unavailable",
				"Approved assessment instrument configuration is unavailable",
			)
		except PermissionError:
			return _error(start_response, HTTPStatus.FORBIDDEN, "forbidden", "Request is not authorized")
		except ValueError as exc:
			return _error(start_response, HTTPStatus.UNPROCESSABLE_ENTITY, "invalid_request", str(exc))
		except Exception as exc:  # noqa: BLE001 - processor and backend failures map to a generic WSGI 500.
			_LOGGER.error(
				"Assessment service operation failed",
				extra={"error_type": type(exc).__name__},
			)
			return _error(start_response, HTTPStatus.INTERNAL_SERVER_ERROR, "processing_error",
					  "Assessment could not be completed")
		return _response(start_response, HTTPStatus.OK, _serialize_response(result))

	return app