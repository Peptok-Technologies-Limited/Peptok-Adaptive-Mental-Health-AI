from __future__ import annotations

import json
import logging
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
from .contracts import (
	ProfessionalClaim,
	VerificationDimension,
	VerificationRequest,
	VerificationResponse,
)
from .service import ProfessionalVerificationService

_REQUEST_FIELDS = {"contract_version", "subject_ref", "jurisdiction", "category_code", "claims"}
_CLAIM_FIELDS = {"dimension", "claim_ref", "issuer"}
_CLAIM_OPTIONAL_FIELDS = {"evidence_refs"}
_LOGGER = logging.getLogger(__name__)


def _json_response(start_response: StartResponse, status: HTTPStatus,
				   body: dict[str, Any], headers: list[tuple[str, str]] | None = None) -> list[bytes]:
	encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
	response_headers = [
		("Content-Type", "application/json; charset=utf-8"),
		("Content-Length", str(len(encoded))),
		("Cache-Control", "no-store"),
		("X-Content-Type-Options", "nosniff"),
		("X-Frame-Options", "DENY"),
		("Referrer-Policy", "no-referrer"),
	]
	if headers:
		response_headers.extend(headers)
	start_response(f"{status.value} {status.phrase}", response_headers)
	return [encoded]


def create_wsgi_app(service: ProfessionalVerificationService, authenticate: Authenticator,
					max_request_bytes: int = 65_536,
					rate_limiter: TenantRateLimiter | None = None) -> Callable[..., list[bytes]]:
	"""Create verify/monitor routes; authenticate must return a trusted tenant principal."""
	if max_request_bytes < 1:
		raise ValueError("max_request_bytes must be positive")
	limiter = configure_tenant_rate_limiter(rate_limiter)

	def app(environ: dict[str, Any], start_response: StartResponse) -> list[bytes]:
		path = environ.get("PATH_INFO")
		if path not in ("/v1/verifications", "/v1/verifications/monitor"):
			return _json_response(start_response, HTTPStatus.NOT_FOUND,
								 {"error": "not_found", "message": "Resource not found"})
		if environ.get("REQUEST_METHOD") != "POST":
			return _json_response(start_response, HTTPStatus.METHOD_NOT_ALLOWED,
								 {"error": "method_not_allowed", "message": "Use POST"})
		if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
			return _json_response(start_response, HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
								 {"error": "unsupported_media_type", "message": "Content-Type must be application/json"})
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
				{"error": "rate_limiter_unavailable", "message": "Request limit cannot be verified"},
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
								 {"error": "content_length_required", "message": "A valid Content-Length is required"})
		if content_length < 0 or content_length > max_request_bytes:
			return _json_response(start_response, HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
								 {"error": "request_too_large", "message": "Request exceeds the configured size limit"})
		try:
			payload = strict_json_loads(environ["wsgi.input"].read(content_length))
			if not isinstance(payload, dict) or set(payload) != _REQUEST_FIELDS:
				raise ValueError("Request fields do not match verification contract v1")
			if not isinstance(payload["claims"], list) or not payload["claims"]:
				raise ValueError("claims must be a non-empty array")
			claims = []
			for item in payload["claims"]:
				if (not isinstance(item, dict) or not _CLAIM_FIELDS.issubset(item)
						or set(item) - _CLAIM_FIELDS - _CLAIM_OPTIONAL_FIELDS):
					raise ValueError("Each claim must contain dimension, claim_ref, and issuer with optional evidence_refs")
				evidence_refs = item.get("evidence_refs", [])
				if not isinstance(evidence_refs, list):
					raise ValueError("evidence_refs must be an array of opaque references")
				claims.append(ProfessionalClaim(
					dimension=VerificationDimension(item["dimension"]),
					claim_ref=item["claim_ref"],
					issuer=item["issuer"],
					evidence_refs=tuple(evidence_refs),
				))
			request = VerificationRequest(
				subject_ref=payload["subject_ref"],
				jurisdiction=payload["jurisdiction"],
				category_code=payload["category_code"],
				claims=tuple(claims),
				contract_version=payload["contract_version"],
			)
		except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
			return _json_response(start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
								 {"error": "invalid_request", "message": str(exc)})
		try:
			if path.endswith("/monitor"):
				response = service.monitor(principal, principal.tenant_id, request)
			else:
				response = service.verify(principal, principal.tenant_id, request)
		except PermissionError:
			return _json_response(start_response, HTTPStatus.FORBIDDEN,
								 {"error": "forbidden", "message": "Request is not authorized"})
		except ValueError as exc:
			return _json_response(start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
								 {"error": "invalid_request", "message": str(exc)})
		except Exception as exc:  # noqa: BLE001 - provider and repository failures map to a generic WSGI 500.
			_LOGGER.error(
				"Verification service operation failed",
				extra={"error_type": type(exc).__name__},
			)
			return _json_response(start_response, HTTPStatus.INTERNAL_SERVER_ERROR,
								 {"error": "processing_error", "message": "Verification could not be completed"})
		return _json_response(start_response, HTTPStatus.OK, _serialize(response))

	return app


def _unauthorized(start_response: StartResponse) -> list[bytes]:
	return _json_response(start_response, HTTPStatus.UNAUTHORIZED,
						  {"error": "unauthorized", "message": "Valid bearer credentials are required"},
						  [("WWW-Authenticate", "Bearer")])


def _serialize(response: VerificationResponse) -> dict[str, Any]:
	category = response.professional_category
	return {
		"contract_version": response.contract_version,
		"request_id": response.request_id,
		"subject_ref": response.subject_ref,
		"checked_at": response.checked_at.isoformat(),
		"monitoring": response.monitoring,
		"overall_decision": response.overall_decision.value,
		"professional_category": {
			"code": category.code,
			"name": category.name,
			"jurisdiction": category.jurisdiction,
			"regulated": category.regulated,
			"regulator_id": category.regulator_id,
			"regulator_name": category.regulator_name,
			"registration_required": category.registration_required,
			"practising_licence_required": category.practising_licence_required,
			"required_dimensions": sorted(dimension.value for dimension in category.required_dimensions),
		} if category is not None else None,
		"results": [{
			"claim_ref": result.claim_ref,
			"dimension": result.dimension.value,
			"status": result.status.value,
			"provider_id": result.provider_id,
			"checked_at": result.checked_at.isoformat(),
			"reason_codes": list(result.reason_codes),
			"explanation": result.explanation,
			"expires_at": result.expires_at.isoformat() if result.expires_at else None,
			"evidence_refs": list(result.evidence_refs),
			"risk_codes": list(result.risk_codes),
			"human_review_required": result.human_review_required,
			"provider_status": result.provider_status.value if result.provider_status else None,
		} for result in response.results],
	}