"""Authenticated WSGI boundary for PAMHA-Memory.

PAMHA-Memory owns its product contract and routes; the underlying longitudinal
State Model is only a persistence and analysis implementation detail.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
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
from ..state import (
	DATA_PURPOSE_LONGITUDINAL_STATE,
	EvidenceClass,
	LongitudinalAnalyzer,
	LongitudinalStateModel,
	RetractionReason,
	StateObservation,
	StateRetraction,
)

_LOGGER = logging.getLogger("pamha.memory")
class MemoryService:
	"""Expose consent-controlled state through the PAMHA-Memory product contract."""

	def __init__(
		self,
		state_model: LongitudinalStateModel,
		*,
		analyzer: LongitudinalAnalyzer | None = None,
	):
		if not isinstance(state_model, LongitudinalStateModel):
			raise TypeError("state_model must be a LongitudinalStateModel")
		if analyzer is not None and not callable(getattr(analyzer, "analyze", None)):
			raise TypeError("analyzer must implement analyze")
		self.state_model = state_model
		self.analyzer = analyzer or LongitudinalAnalyzer()

	def record(
		self,
		principal: TenantPrincipal,
		tenant_id: str,
		subject_ref: str,
		consent_ref: str,
		data: dict[str, Any],
	) -> dict[str, Any]:
		allowed = {
			"observation_id", "key", "value_code", "evidence_class",
			"source_ref", "observed_at", "recorded_at", "methodology_version",
			"confidence", "confidence_method",
		}
		required = {
			"observation_id", "key", "value_code", "evidence_class",
			"source_ref", "observed_at", "recorded_at", "methodology_version",
		}
		if set(data) - allowed or not required.issubset(data):
			raise ValueError("Memory observation fields do not match contract v1")
		observation = StateObservation(
			observation_id=data["observation_id"],
			tenant_id=tenant_id,
			subject_ref=subject_ref,
			key=data["key"],
			value_code=data["value_code"],
			evidence_class=EvidenceClass(data["evidence_class"]),
			source_ref=data["source_ref"],
			observed_at=_timestamp(data["observed_at"], "observed_at"),
			recorded_at=_timestamp(data["recorded_at"], "recorded_at"),
			consent_ref=consent_ref,
			methodology_version=data["methodology_version"],
			confidence=data.get("confidence"),
			confidence_method=data.get("confidence_method"),
		)
		self.state_model.record(principal, observation)
		return {
			"contract_version": "v1",
			"status": "recorded",
			"observation_id": observation.observation_id,
		}

	def record_batch(
		self,
		principal: TenantPrincipal,
		tenant_id: str,
		subject_ref: str,
		consent_ref: str,
		data: dict[str, Any],
	) -> dict[str, Any]:
		if set(data) != {"observations"}:
			raise ValueError("Memory batch fields do not match contract v1")
		records = data["observations"]
		if not isinstance(records, list) or not 1 <= len(records) <= 100:
			raise ValueError("A batch must contain between 1 and 100 observations")
		required = {
			"observation_id", "key", "value_code", "evidence_class",
			"source_ref", "observed_at", "recorded_at", "methodology_version",
		}
		allowed = required | {"confidence", "confidence_method"}
		observations = []
		for item in records:
			if not isinstance(item, dict) or set(item) - allowed or not required.issubset(item):
				raise ValueError("Memory batch observation fields do not match contract v1")
			observations.append(StateObservation(
				observation_id=item["observation_id"],
				tenant_id=tenant_id,
				subject_ref=subject_ref,
				key=item["key"],
				value_code=item["value_code"],
				evidence_class=EvidenceClass(item["evidence_class"]),
				source_ref=item["source_ref"],
				observed_at=_timestamp(item["observed_at"], "observed_at"),
				recorded_at=_timestamp(item["recorded_at"], "recorded_at"),
				consent_ref=consent_ref,
				methodology_version=item["methodology_version"],
				confidence=item.get("confidence"),
				confidence_method=item.get("confidence_method"),
			))
		observation_tuple = tuple(observations)
		recorded = self.state_model.record_many(principal, observation_tuple)
		return {
			"contract_version": "v1",
			"status": "recorded",
			"recorded": recorded,
			"observation_ids": [item.observation_id for item in observation_tuple],
		}

	def snapshot(
		self,
		principal: TenantPrincipal,
		tenant_id: str,
		subject_ref: str,
		consent_ref: str,
		data: dict[str, Any],
	) -> dict[str, Any]:
		if set(data) - {"as_of", "since", "limit"}:
			raise ValueError("Memory snapshot fields do not match contract v1")
		snapshot = self.state_model.snapshot(
			principal,
			tenant_id,
			subject_ref,
			consent_ref,
			as_of=_timestamp(data["as_of"], "as_of") if data.get("as_of") else None,
			since=_timestamp(data["since"], "since") if data.get("since") else None,
			limit=data.get("limit", 1000),
		)
		return {
			"contract_version": "v1",
			"memory_id": f"memory-snapshot:{snapshot.as_of.timestamp():.0f}:{subject_ref}",
			"tenant_id": snapshot.tenant_id,
			"subject_ref": snapshot.subject_ref,
			"as_of": snapshot.as_of.isoformat(),
			"history": [_serialize_observation(item) for item in snapshot.history],
			"current": [_serialize_observation(item) for item in snapshot.current],
			"retracted_observation_ids": list(snapshot.retracted_observation_ids),
			"truncated": snapshot.truncated,
			"confidence_semantics": snapshot.confidence_semantics,
		}

	def retract(
		self,
		principal: TenantPrincipal,
		tenant_id: str,
		subject_ref: str,
		consent_ref: str,
		data: dict[str, Any],
	) -> dict[str, Any]:
		if set(data) != {"event_id", "observation_id", "reason", "retracted_at"}:
			raise ValueError("Memory retraction fields do not match contract v1")
		event = StateRetraction(
			event_id=data["event_id"],
			tenant_id=tenant_id,
			subject_ref=subject_ref,
			observation_id=data["observation_id"],
			consent_ref=consent_ref,
			reason=RetractionReason(data["reason"]),
			retracted_at=_timestamp(data["retracted_at"], "retracted_at"),
		)
		self.state_model.retract(principal, event)
		return {
			"contract_version": "v1",
			"status": "retracted",
			"observation_id": event.observation_id,
		}

	def analyze(
		self,
		principal: TenantPrincipal,
		tenant_id: str,
		subject_ref: str,
		consent_ref: str,
		data: dict[str, Any],
	) -> dict[str, Any]:
		if set(data) - {"as_of", "window_days", "timezone"}:
			raise ValueError("Memory analysis fields do not match contract v1")
		as_of = (
			_timestamp(data["as_of"], "as_of")
			if data.get("as_of")
			else datetime.now(timezone.utc)
		)
		window_days = data.get("window_days", 30)
		if isinstance(window_days, bool) or not isinstance(window_days, int) or not 1 <= window_days <= 365:
			raise ValueError("window_days must be between 1 and 365")
		snapshot = self.state_model.snapshot(
			principal,
			tenant_id,
			subject_ref,
			consent_ref,
			as_of=as_of,
			since=as_of - timedelta(days=window_days),
			limit=5000,
		)
		report = self.analyzer.analyze(
			snapshot.history,
			as_of=snapshot.as_of,
			window_days=window_days,
			timezone_name=data.get("timezone", "UTC"),
		)
		result = report.as_dict()
		result["contract_version"] = "v1"
		result["truncated"] = snapshot.truncated or report.truncated
		return result

	def revoke_consent(
		self,
		principal: TenantPrincipal,
		tenant_id: str,
		subject_ref: str,
		consent_ref: str,
	) -> dict[str, Any]:
		deleted = self.state_model.revoke_consent(
			principal, tenant_id, subject_ref, consent_ref,
		)
		return {
			"contract_version": "v1",
			"status": "consent_revoked",
			"deleted_records": deleted,
		}

	def delete_subject(
		self,
		principal: TenantPrincipal,
		tenant_id: str,
		subject_ref: str,
	) -> dict[str, Any]:
		deleted = self.state_model.delete_subject(
			principal, tenant_id, subject_ref,
		)
		return {
			"contract_version": "v1",
			"status": "complete",
			"deleted_records": deleted,
		}


def create_wsgi_app(
	service: MemoryService,
	authenticate: Authenticator,
	max_request_bytes: int = 262_144,
	rate_limiter: TenantRateLimiter | None = None,
) -> Callable[..., list[bytes]]:
	if not isinstance(service, MemoryService):
		raise TypeError("service must be a MemoryService")
	if isinstance(max_request_bytes, bool) or not isinstance(max_request_bytes, int) or max_request_bytes < 1:
		raise ValueError("max_request_bytes must be positive")
	limiter = configure_tenant_rate_limiter(rate_limiter)

	def app(environ: dict[str, Any], start_response: StartResponse) -> list[bytes]:
		path = environ.get("PATH_INFO", "")
		method = environ.get("REQUEST_METHOD", "")
		if path == "/v1/memory/health":
			if method != "GET":
				return _response(start_response, HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method_not_allowed"})
			return _response(start_response, HTTPStatus.OK, {"status": "ok", "service": "pamha-memory"})
		if not path.startswith("/v1/memory/"):
			return _response(start_response, HTTPStatus.NOT_FOUND, {"error": "not_found"})
		if method != "POST":
			return _response(start_response, HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method_not_allowed"})
		principal = _authenticate(environ, authenticate)
		if principal is None:
			return _response(
				start_response, HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"},
				[("WWW-Authenticate", "Bearer")],
			)
		try:
			decision = check_tenant_rate_limit(limiter, principal.tenant_id)
		except RateLimitUnavailable:
			return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
				"error": "rate_limiter_unavailable",
			})
		if not decision.allowed:
			return _response(
				start_response, HTTPStatus.TOO_MANY_REQUESTS,
				{"error": "rate_limited"},
				[("Retry-After", str(decision.retry_after_seconds))],
			)
		try:
			payload = _read_json(environ, max_request_bytes)
			required = {"subject_ref", "consent_ref"}
			if path in {
				"/v1/memory/subjects/delete",
			}:
				required = {"subject_ref"}
			elif path not in {
				"/v1/memory/observations",
				"/v1/memory/observations/batch",
				"/v1/memory/snapshots",
				"/v1/memory/retractions",
				"/v1/memory/analysis",
				"/v1/memory/consents/revoke",
			}:
				return _response(start_response, HTTPStatus.NOT_FOUND, {"error": "not_found"})
			if not required.issubset(payload):
				raise ValueError("Memory request requires subject_ref and consent reference where applicable")
			subject_ref = payload["subject_ref"]
			consent_ref = payload.get("consent_ref")
			data = {
				key: value for key, value in payload.items()
				if key not in {"subject_ref", "consent_ref"}
			}
			if path == "/v1/memory/observations":
				result = service.record(
					principal, principal.tenant_id, subject_ref, consent_ref, data,
				)
			elif path == "/v1/memory/observations/batch":
				result = service.record_batch(
					principal, principal.tenant_id, subject_ref, consent_ref, data,
				)
			elif path == "/v1/memory/snapshots":
				result = service.snapshot(
					principal, principal.tenant_id, subject_ref, consent_ref, data,
				)
			elif path == "/v1/memory/retractions":
				result = service.retract(
					principal, principal.tenant_id, subject_ref, consent_ref, data,
				)
			elif path == "/v1/memory/analysis":
				result = service.analyze(
					principal, principal.tenant_id, subject_ref, consent_ref, data,
				)
			elif path == "/v1/memory/consents/revoke":
				result = service.revoke_consent(
					principal, principal.tenant_id, subject_ref, consent_ref,
				)
			else:
				result = service.delete_subject(
					principal, principal.tenant_id, subject_ref,
				)
			return _response(start_response, HTTPStatus.OK, result)
		except PermissionError:
			return _response(start_response, HTTPStatus.FORBIDDEN, {"error": "forbidden"})
		except ValueError as exc:
			return _response(
				start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
				{"error": "invalid_request", "message": str(exc)},
			)
		except Exception as exc:
			_LOGGER.exception("PAMHA-Memory operation failed error_type=%s", type(exc).__name__)
			return _response(start_response, HTTPStatus.INTERNAL_SERVER_ERROR, {
				"error": "processing_error",
			})

	return app


def _authenticate(environ: dict[str, Any], authenticate: Authenticator) -> TenantPrincipal | None:
	authorization = environ.get("HTTP_AUTHORIZATION", "").split()
	if len(authorization) != 2 or authorization[0].casefold() != "bearer":
		return None
	try:
		principal = authenticate(authorization[1])
	except _AUTHENTICATION_REJECTION_ERRORS:
		return None
	return principal if isinstance(principal, TenantPrincipal) else None


def _read_json(environ: dict[str, Any], maximum: int) -> dict[str, Any]:
	try:
		length = int(environ.get("CONTENT_LENGTH", ""))
	except (TypeError, ValueError) as exc:
		raise ValueError("A valid Content-Length is required") from exc
	if length < 0 or length > maximum:
		raise ValueError("Request exceeds the configured size limit")
	try:
		payload = strict_json_loads(environ["wsgi.input"].read(length))
	except (TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
		raise ValueError("Request body must be valid JSON") from exc
	if not isinstance(payload, dict):
		raise ValueError("Request body must be a JSON object")
	return payload


def _timestamp(value: Any, name: str) -> datetime:
	if not isinstance(value, str):
		raise ValueError(f"{name} must be an ISO 8601 timestamp")
	try:
		result = datetime.fromisoformat(value.replace("Z", "+00:00"))
	except ValueError as exc:
		raise ValueError(f"{name} must be an ISO 8601 timestamp") from exc
	if result.tzinfo is None or result.utcoffset() is None:
		raise ValueError(f"{name} must be timezone-aware")
	return result.astimezone(timezone.utc)


def _serialize_observation(observation: Any) -> dict[str, Any]:
	return {
		"observation_id": observation.observation_id,
		"key": observation.key,
		"value_code": observation.value_code,
		"evidence_class": observation.evidence_class.value,
		"source_ref": observation.source_ref,
		"observed_at": observation.observed_at.isoformat(),
		"recorded_at": observation.recorded_at.isoformat(),
		"methodology_version": observation.methodology_version,
		"confidence": observation.confidence,
		"confidence_method": observation.confidence_method,
	}


def _response(
	start_response: StartResponse,
	status: HTTPStatus,
	body: dict[str, Any],
	headers: list[tuple[str, str]] | None = None,
) -> list[bytes]:
	encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
	response_headers = [
		("Content-Type", "application/json; charset=utf-8"),
		("Content-Length", str(len(encoded))),
		("Cache-Control", "no-store"),
	]
	if headers:
		response_headers.extend(headers)
	start_response(f"{status.value} {status.phrase}", response_headers)
	return [encoded]
