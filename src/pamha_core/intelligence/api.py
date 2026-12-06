from __future__ import annotations

import json
import logging
import os
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http import HTTPStatus
from typing import Any, Protocol

from jsonschema import Draft202012Validator, ValidationError
from jwt.exceptions import PyJWTError

from ..api import Authenticator, StartResponse
from ..api_security import strict_json_loads
from ..idempotency import (
	IdempotencyConflictError,
	IdempotencyInProgressError,
	IdempotencyStore,
)
from ..inference.observability import CircuitOpenError
from ..integration import TenantPrincipal
from ..platform_runtime import PlatformSettings
from ..rate_limit import SlidingWindowTenantRateLimiter, TenantRateLimiter
from ..security_audit import (
	AuditUnavailableError,
	LoggingSecurityAuditSink,
	SecurityAuditEvent,
	SecurityAuditSink,
)
from .contracts import (
	EngineConsentVerifier,
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
	serialize_engine_response,
)
from .orchestration import (
	IntelligenceRequestOrchestrator,
	OperationPolicy,
	OperationTimeoutError,
)

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_ENGINE_ID = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_API_VERSION = "v1"
_LOGGER = logging.getLogger("pamha.intelligence.api")


class EngineHandler(Protocol):
	def __call__(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse: ...


@dataclass(frozen=True)
class EngineOperation:
	"""An authenticated, purpose-bound route owned by one intelligence service."""

	path: str
	engine_id: str
	required_scope: str
	purpose: str
	handler: EngineHandler
	subject_scoped: bool = True
	consent_verifier: EngineConsentVerifier | None = None
	request_data_schema: Mapping[str, Any] | None = None
	execution_policy: OperationPolicy = field(default_factory=OperationPolicy)
	idempotency_enabled: bool = False
	idempotency_ttl_seconds: int = 86_400

	def __post_init__(self) -> None:
		if not isinstance(self.path, str) or not self.path.startswith("/v1/"):
			raise ValueError("Engine routes must use the versioned /v1/ path")
		if not isinstance(self.engine_id, str) or not _ENGINE_ID.fullmatch(self.engine_id):
			raise ValueError("engine_id must be a stable snake_case identifier")
		if (
			not isinstance(self.required_scope, str) or not self.required_scope.strip()
			or not isinstance(self.purpose, str) or not self.purpose.strip()
		):
			raise ValueError("required_scope and purpose are required")
		if not callable(self.handler):
			raise TypeError("handler must be callable")
		if not isinstance(self.subject_scoped, bool):
			raise TypeError("subject_scoped must be a boolean")
		if not isinstance(self.execution_policy, OperationPolicy):
			raise TypeError("execution_policy must be an OperationPolicy")
		if not isinstance(self.idempotency_enabled, bool):
			raise TypeError("idempotency_enabled must be a boolean")
		if (
			isinstance(self.idempotency_ttl_seconds, bool)
			or not isinstance(self.idempotency_ttl_seconds, int)
			or not 1 <= self.idempotency_ttl_seconds <= 604_800
		):
			raise ValueError("idempotency_ttl_seconds must be between 1 and 604800")
		if self.execution_policy.max_retries and not self.idempotency_enabled:
			raise ValueError("Retryable engine operations must enable idempotency")
		if self.subject_scoped and self.consent_verifier is None:
			raise ValueError("Subject-scoped engine routes require a consent verifier")
		if (
			os.environ.get("PAMHA_ENVIRONMENT") in {"staging", "production"}
			and self.subject_scoped
			and getattr(self.consent_verifier, "host_authoritative", False) is not True
		):
			raise ValueError(
				"Hosted subject routes require an authoritative host consent verifier",
			)
		if self.consent_verifier is not None and not callable(
			getattr(self.consent_verifier, "is_authorized", None)
		):
			raise TypeError("consent_verifier must implement is_authorized")
		if self.request_data_schema is not None:
			if not isinstance(self.request_data_schema, Mapping):
				raise TypeError("request_data_schema must be a mapping")
			if self.request_data_schema.get("type") != "object":
				raise ValueError("request_data_schema must describe an object")
			try:
				json.dumps(dict(self.request_data_schema), allow_nan=False)
			except (TypeError, ValueError) as error:
				raise ValueError("request_data_schema must be JSON serializable") from error


class EngineUnavailableError(RuntimeError):
	"""A configured engine/provider cannot safely serve this request."""


class _InvalidOperationData(ValueError):
	"""Request data failed the operation's declared JSON schema."""


class _InvalidEngineResponse(RuntimeError):
	"""An operation violated its declared response contract."""


def create_engine_wsgi_app(
	operations: Iterable[EngineOperation],
	authenticate: Authenticator,
	*,
	max_request_bytes: int | None = None,
	rate_limiter: TenantRateLimiter | None = None,
	idempotency_store: IdempotencyStore | None = None,
	orchestrator: IntelligenceRequestOrchestrator | None = None,
	audit_sink: SecurityAuditSink | None = None,
) -> Callable[[dict[str, Any], StartResponse], Iterable[bytes]]:
	"""Mount independent engine handlers behind shared auth, consent, and versioning."""
	if max_request_bytes is None:
		max_request_bytes = PlatformSettings.from_environment().max_request_bytes
	if isinstance(max_request_bytes, bool) or not isinstance(max_request_bytes, int) or max_request_bytes < 1:
		raise ValueError("max_request_bytes must be a positive integer")
	if not callable(authenticate):
		raise TypeError("authenticate must be callable")
	if rate_limiter is not None and not callable(getattr(rate_limiter, "check", None)):
		raise TypeError("rate_limiter must implement check(tenant_id)")
	if orchestrator is not None and not isinstance(
		orchestrator, IntelligenceRequestOrchestrator,
	):
		raise TypeError("orchestrator must be an IntelligenceRequestOrchestrator")
	if audit_sink is not None and not callable(getattr(audit_sink, "record", None)):
		raise TypeError("audit_sink must implement record(event)")
	if (
		os.environ.get("PAMHA_ENVIRONMENT") == "production"
		and getattr(audit_sink, "durable", False) is not True
	):
		raise ValueError("Production intelligence APIs require a durable audit sink")
	operation_list = tuple(operations)
	if any(not isinstance(operation, EngineOperation) for operation in operation_list):
		raise TypeError("operations must contain EngineOperation values")
	routes = {operation.path: operation for operation in operation_list}
	if len(routes) == 0:
		raise ValueError("At least one engine operation is required")
	if len(routes) != len(operation_list):
		raise ValueError("Engine operation paths must be unique")
	if any(operation.idempotency_enabled for operation in operation_list):
		if idempotency_store is None or not callable(
			getattr(idempotency_store, "execute", None)
		):
			raise ValueError("Idempotent operations require a configured IdempotencyStore")
	if idempotency_store is not None and not callable(
		getattr(idempotency_store, "execute", None)
	):
		raise TypeError("idempotency_store must implement execute()")
	execution_orchestrator = (
		IntelligenceRequestOrchestrator() if orchestrator is None else orchestrator
	)
	validators: dict[str, Draft202012Validator] = {}
	for operation in operation_list:
		schema = dict(operation.request_data_schema or {"type": "object"})
		Draft202012Validator.check_schema(schema)
		validators[operation.path] = Draft202012Validator(schema)
	response_validator = Draft202012Validator(
		_openapi_document(operation_list)["components"]["schemas"]["EngineResponse"]
	)
	limiter = rate_limiter or SlidingWindowTenantRateLimiter(max_requests=120)
	security_audit = audit_sink if audit_sink is not None else LoggingSecurityAuditSink()

	def record_audit(
		principal: TenantPrincipal,
		operation: EngineOperation,
		request_id: str,
		action: str,
		decision: str,
		subject_ref: str | None = None,
	) -> None:
		try:
			security_audit.record(SecurityAuditEvent(
				event_id=str(uuid.uuid4()),
				request_id=request_id,
				tenant_id=principal.tenant_id,
				actor_ref=principal.subject,
				engine_id=operation.engine_id,
				purpose=operation.purpose,
				action=action,
				decision=decision,
				occurred_at=datetime.now(timezone.utc),
				subject_ref=subject_ref,
			))
		except Exception as error:  # noqa: BLE001 - audit storage failures return an explicit unavailable response.
			raise AuditUnavailableError("Security audit record could not be written") from error

	def app(environ: dict[str, Any], start_response: StartResponse) -> Iterable[bytes]:
		path = environ.get("PATH_INFO", "")
		method = environ.get("REQUEST_METHOD", "")
		request_id = _request_id(environ.get("HTTP_X_CORRELATION_ID"))
		if path == "/v1/engine-openapi.json":
			if method != "GET":
				return _response(
					start_response, HTTPStatus.METHOD_NOT_ALLOWED,
					{"error": "method_not_allowed", "request_id": request_id}, request_id,
				)
			return _response(
				start_response, HTTPStatus.OK, _openapi_document(operation_list), request_id,
			)
		operation = routes.get(path)
		if operation is None:
			return _response(
				start_response, HTTPStatus.NOT_FOUND,
				{"error": "not_found", "request_id": request_id}, request_id,
			)
		if method != "POST":
			return _response(
				start_response, HTTPStatus.METHOD_NOT_ALLOWED,
				{"error": "method_not_allowed", "request_id": request_id}, request_id,
			)
		if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
			return _response(
				start_response, HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
				{"error": "unsupported_media_type", "request_id": request_id}, request_id,
			)
		authorization = environ.get("HTTP_AUTHORIZATION", "").split()
		if len(authorization) != 2 or authorization[0].casefold() != "bearer":
			return _unauthorized(start_response, request_id)
		try:
			principal = authenticate(authorization[1])
		except (PyJWTError, PermissionError, TypeError, ValueError):
			return _unauthorized(start_response, request_id)
		except Exception as error:  # noqa: BLE001 - unexpected auth dependency failures return 503, not 401.
			_LOGGER.error(
				"Intelligence authentication dependency failed",
				extra={
					"event": "authentication_dependency_failed",
					"component": "authentication",
					"request_id": request_id,
					"error_type": type(error).__name__,
				},
			)
			return _response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "authentication_unavailable", "request_id": request_id},
				request_id,
			)
		if not isinstance(principal, TenantPrincipal):
			return _unauthorized(start_response, request_id)
		try:
			decision = limiter.check(principal.tenant_id)
		except Exception as error:  # noqa: BLE001 - rate-limiter dependency failures return 503.
			_LOGGER.error(
				"Intelligence rate limiter dependency failed",
				extra={
					"event": "rate_limiter_failed",
					"component": "rate_limiter",
					"request_id": request_id,
					"error_type": type(error).__name__,
				},
			)
			return _response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "rate_limiter_unavailable", "request_id": request_id},
				request_id,
			)
		if not decision.allowed:
			return _response(
				start_response, HTTPStatus.TOO_MANY_REQUESTS,
				{"error": "rate_limited", "request_id": request_id}, request_id,
				[("Retry-After", str(decision.retry_after_seconds))],
			)
		try:
			content_length = int(environ.get("CONTENT_LENGTH", ""))
		except (TypeError, ValueError):
			return _response(
				start_response, HTTPStatus.LENGTH_REQUIRED,
				{"error": "content_length_required", "request_id": request_id}, request_id,
			)
		if content_length < 0 or content_length > max_request_bytes:
			return _response(
				start_response, HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
				{"error": "request_too_large", "request_id": request_id}, request_id,
			)
		try:
			payload = strict_json_loads(environ["wsgi.input"].read(content_length))
			if not isinstance(payload, dict):
				raise TypeError("Request body must be an object")
			expected_fields = {"contract_version", "data"}
			if operation.subject_scoped:
				expected_fields.update({"subject_ref", "consent_ref"})
			if set(payload) != expected_fields:
				raise ValueError("Request fields do not match the engine contract")
			if payload["contract_version"] != _API_VERSION:
				raise ValueError("Unsupported engine contract version")
			if not isinstance(payload["data"], dict):
				raise TypeError("data must be an object")
			try:
				validators[path].validate(payload["data"])
			except ValidationError as error:
				raise _InvalidOperationData from error
			if _contains_tenant_identity(payload["data"]):
				raise ValueError("tenant identity is derived from the authenticated principal")
			context = EngineRequestContext(
				principal=principal,
				request_id=request_id,
				purpose=operation.purpose,
				subject_ref=payload.get("subject_ref"),
				consent_ref=payload.get("consent_ref"),
			)
			authorize_engine_context(
				context, operation.required_scope, operation.consent_verifier,
			)
		except PermissionError:
			try:
				record_audit(
					principal, operation, request_id, "authorization", "denied",
					context.subject_ref,
				)
			except AuditUnavailableError:
				return _response(
					start_response, HTTPStatus.SERVICE_UNAVAILABLE,
					{"error": "audit_unavailable", "request_id": request_id}, request_id,
				)
			return _response(
				start_response, HTTPStatus.FORBIDDEN,
				{"error": "forbidden", "request_id": request_id}, request_id,
			)
		except _InvalidOperationData:
			return _response(
				start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
				{
					"error": "invalid_operation_data",
					"message": "data does not match the operation schema",
					"request_id": request_id,
				},
				request_id,
			)
		except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
			return _response(
				start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
				{"error": "invalid_request", "message": str(error), "request_id": request_id},
				request_id,
			)
		except RuntimeError:
			try:
				record_audit(
					principal, operation, request_id,
					"authorization", "unavailable",
					context.subject_ref,
				)
			except AuditUnavailableError:
				return _response(
					start_response, HTTPStatus.SERVICE_UNAVAILABLE,
					{"error": "audit_unavailable", "request_id": request_id}, request_id,
				)
			return _response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "authorization_unavailable", "request_id": request_id},
				request_id,
			)
		try:
			record_audit(
				principal, operation, request_id, "authorization", "allowed",
				context.subject_ref,
			)
		except AuditUnavailableError:
			return _response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "audit_unavailable", "request_id": request_id}, request_id,
			)

		idempotency_key = environ.get("HTTP_IDEMPOTENCY_KEY")
		if operation.idempotency_enabled and not idempotency_key:
			return _response(
				start_response, HTTPStatus.BAD_REQUEST,
				{"error": "idempotency_key_required", "request_id": request_id}, request_id,
			)
		if idempotency_key and not operation.idempotency_enabled:
			return _response(
				start_response, HTTPStatus.BAD_REQUEST,
				{"error": "idempotency_not_supported", "request_id": request_id},
				request_id,
			)
		if idempotency_key and (
			not isinstance(idempotency_key, str)
			or not re.fullmatch(r"[A-Za-z0-9._:-]{8,200}", idempotency_key)
		):
			return _response(
				start_response, HTTPStatus.BAD_REQUEST,
				{"error": "invalid_idempotency_key", "request_id": request_id}, request_id,
			)

		def execute_operation() -> dict[str, Any]:
			record_audit(
				principal, operation, request_id, "processing", "started",
				context.subject_ref,
			)
			result = execution_orchestrator.execute(
				operation,
				context,
				lambda execution_context: operation.handler(
					execution_context, payload["data"],
				),
				idempotency_key=idempotency_key,
			)
			if (
				result.engine_id != operation.engine_id
				or result.request_id != request_id
			):
				raise _InvalidEngineResponse
			response = serialize_engine_response(result)
			if not response_validator.is_valid(response):
				raise _InvalidEngineResponse
			record_audit(
				principal, operation, request_id, "processing", "completed",
				context.subject_ref,
			)
			return response

		try:
			if operation.idempotency_enabled:
				response_body = idempotency_store.execute(
					f"{context.tenant_id}:{operation.path}",
					idempotency_key,
					payload,
					execute_operation,
					ttl_seconds=operation.idempotency_ttl_seconds,
				)
				response_body["request_id"] = request_id
			else:
				response_body = execute_operation()
			if not response_validator.is_valid(response_body):
				raise _InvalidEngineResponse
		except AuditUnavailableError:
			return _response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "audit_unavailable", "request_id": request_id}, request_id,
			)
		except PermissionError:
			try:
				record_audit(
					principal, operation, request_id, "processing", "denied",
					context.subject_ref,
				)
			except AuditUnavailableError:
				return _response(
					start_response, HTTPStatus.SERVICE_UNAVAILABLE,
					{"error": "audit_unavailable", "request_id": request_id}, request_id,
				)
			return _response(
				start_response, HTTPStatus.FORBIDDEN,
				{"error": "forbidden", "request_id": request_id}, request_id,
			)
		except ValueError:
			try:
				record_audit(
					principal, operation, request_id, "processing", "invalid",
					context.subject_ref,
				)
			except AuditUnavailableError:
				return _response(
					start_response, HTTPStatus.SERVICE_UNAVAILABLE,
					{"error": "audit_unavailable", "request_id": request_id}, request_id,
				)
			return _response(
				start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
				{"error": "invalid_request", "request_id": request_id}, request_id,
			)
		except (EngineUnavailableError, CircuitOpenError):
			try:
				record_audit(
					principal, operation, request_id, "processing", "unavailable",
					context.subject_ref,
				)
			except AuditUnavailableError:
				return _response(
					start_response, HTTPStatus.SERVICE_UNAVAILABLE,
					{"error": "audit_unavailable", "request_id": request_id}, request_id,
				)
			return _response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "engine_unavailable", "request_id": request_id}, request_id,
			)
		except (OperationTimeoutError, TimeoutError):
			try:
				record_audit(
					principal, operation, request_id, "processing", "timeout",
					context.subject_ref,
				)
			except AuditUnavailableError:
				return _response(
					start_response, HTTPStatus.SERVICE_UNAVAILABLE,
					{"error": "audit_unavailable", "request_id": request_id}, request_id,
				)
			return _response(
				start_response, HTTPStatus.GATEWAY_TIMEOUT,
				{"error": "operation_timeout", "request_id": request_id}, request_id,
			)
		except (IdempotencyConflictError, IdempotencyInProgressError):
			try:
				record_audit(
					principal, operation, request_id, "processing", "conflict",
					context.subject_ref,
				)
			except AuditUnavailableError:
				return _response(
					start_response, HTTPStatus.SERVICE_UNAVAILABLE,
					{"error": "audit_unavailable", "request_id": request_id}, request_id,
				)
			return _response(
				start_response, HTTPStatus.CONFLICT,
				{"error": "idempotency_conflict", "request_id": request_id}, request_id,
			)
		except _InvalidEngineResponse:
			try:
				record_audit(
					principal, operation, request_id, "processing", "invalid_response",
					context.subject_ref,
				)
			except AuditUnavailableError:
				return _response(
					start_response, HTTPStatus.SERVICE_UNAVAILABLE,
					{"error": "audit_unavailable", "request_id": request_id}, request_id,
				)
			return _response(
				start_response, HTTPStatus.INTERNAL_SERVER_ERROR,
				{"error": "invalid_engine_response", "request_id": request_id}, request_id,
			)
		except Exception as error:  # noqa: BLE001 - engine failures are audited and mapped to a generic error.
			try:
				record_audit(
					principal, operation, request_id, "processing", "failed",
					context.subject_ref,
				)
			except AuditUnavailableError:
				return _response(
					start_response, HTTPStatus.SERVICE_UNAVAILABLE,
					{"error": "audit_unavailable", "request_id": request_id}, request_id,
				)
			_LOGGER.error(
				"Intelligence API operation failed",
				extra={"request_id": request_id, "engine_id": operation.engine_id,
					   "error_type": type(error).__name__},
			)
			return _response(
				start_response, HTTPStatus.INTERNAL_SERVER_ERROR,
				{"error": "internal_error", "request_id": request_id}, request_id,
			)
		status = (
			HTTPStatus.SERVICE_UNAVAILABLE
			if response_body.get("status") == EngineResponseStatus.UNAVAILABLE.value
			else HTTPStatus.OK
		)
		return _response(start_response, status, response_body, request_id)

	return app


def _openapi_document(operations: tuple[EngineOperation, ...]) -> dict[str, Any]:
	return {
		"openapi": "3.1.0",
		"info": {
			"title": "PAMHA Intelligence Engine APIs",
			"version": "1.0.0",
			"description": (
				"Authenticated versioned service boundaries for PAMHA's ten backend "
				"intelligence engines. Clinical or risk provider availability is not implied."
			),
		},
		"paths": {
			operation.path: {
				"post": {
					"operationId": f"{operation.engine_id}_{operation.path.rsplit('/', 1)[-1]}",
					"summary": f"Invoke the {operation.engine_id} service",
					"security": [{"bearerAuth": []}],
					"parameters": [{
						"name": "X-Correlation-ID",
						"in": "header",
						"required": False,
						"schema": {"type": "string", "maxLength": 128},
					}] + ([{
						"name": "Idempotency-Key",
						"in": "header",
						"required": True,
						"schema": {"type": "string", "minLength": 8, "maxLength": 200},
					}] if operation.idempotency_enabled else []),
					"requestBody": {
						"required": True,
						"content": {
							"application/json": {
								"schema": _operation_request_schema(operation),
							},
						},
					},
					"responses": {
						"200": {
							"description": "Engine response envelope",
							"content": {
								"application/json": {
									"schema": {"$ref": "#/components/schemas/EngineResponse"},
								},
							},
						},
						"401": {
							"description": "Bearer authentication failed",
							"content": {"application/json": {"schema": {"$ref": "#/components/schemas/ApiError"}}},
						},
						"403": {
							"description": "Scope or consent denied",
							"content": {"application/json": {"schema": {"$ref": "#/components/schemas/ApiError"}}},
						},
						"405": {"description": "Only POST is supported"},
						"413": {"description": "Request exceeds the configured size limit"},
						"422": {
							"description": "Invalid request",
							"content": {"application/json": {"schema": {"$ref": "#/components/schemas/ApiError"}}},
						},
						"429": {"description": "Tenant rate limit exceeded"},
						"409": {"description": "Idempotency key conflict or duplicate in progress"},
						"504": {"description": "Operation exceeded its cooperative deadline"},
						"503": {
							"description": "Engine or required provider unavailable",
							"content": {
								"application/json": {
									"schema": {
										"oneOf": [
											{"$ref": "#/components/schemas/EngineResponse"},
											{"$ref": "#/components/schemas/ApiError"},
										],
									},
								},
							},
						},
					},
					"x-required-scope": operation.required_scope,
					"x-consent-purpose": operation.purpose,
				},
			}
			for operation in operations
		},
		"components": {
			"securitySchemes": {
				"bearerAuth": {"type": "http", "scheme": "bearer"},
			},
			"schemas": {
				"EngineRequest": {
					"type": "object",
					"required": ["contract_version", "data"],
					"properties": {
						"contract_version": {"type": "string", "const": "v1"},
						"data": {"type": "object"},
					},
					"additionalProperties": False,
				},
				"SubjectEngineRequest": {
					"type": "object",
					"required": ["contract_version", "subject_ref", "consent_ref", "data"],
					"properties": {
						"contract_version": {"type": "string", "const": "v1"},
						"subject_ref": {"type": "string"},
						"consent_ref": {"type": "string"},
						"data": {"type": "object"},
					},
					"additionalProperties": False,
				},
				"EngineResponse": {
					"type": "object",
					"required": [
						"contract_version", "engine_id", "request_id", "status",
						"result", "evidence_refs", "uncertainty", "limitations",
					],
					"properties": {
						"contract_version": {"type": "string", "const": "v1"},
						"engine_id": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,63}$"},
						"request_id": {"type": "string"},
						"status": {
							"type": "string",
							"enum": ["completed", "insufficient_evidence", "withheld", "unavailable"],
						},
						"result": {"type": "object"},
						"evidence_refs": {"type": "array", "items": {"type": "string"}},
						"uncertainty": {"type": ["string", "null"]},
						"limitations": {"type": "array", "items": {"type": "string"}},
					},
					"additionalProperties": False,
				},
				"ApiError": {
					"type": "object",
					"required": ["error", "request_id"],
					"properties": {
						"error": {"type": "string"},
						"message": {"type": "string"},
						"request_id": {"type": "string"},
					},
					"additionalProperties": False,
				},
			},
		},
	}


def _operation_request_schema(operation: EngineOperation) -> dict[str, Any]:
	properties: dict[str, Any] = {
		"contract_version": {"type": "string", "const": "v1"},
		"data": dict(operation.request_data_schema or {"type": "object"}),
	}
	required = ["contract_version", "data"]
	if operation.subject_scoped:
		properties.update({
			"subject_ref": {"type": "string", "minLength": 1, "maxLength": 160},
			"consent_ref": {"type": "string", "minLength": 1, "maxLength": 160},
		})
		required.extend(("subject_ref", "consent_ref"))
	return {
		"type": "object",
		"required": required,
		"properties": properties,
		"additionalProperties": False,
	}


def _request_id(value: object) -> str:
	return value if isinstance(value, str) and _REQUEST_ID.fullmatch(value) else uuid.uuid4().hex


def _contains_tenant_identity(value: Any) -> bool:
	if isinstance(value, Mapping):
		return any(
			key == "tenant_id" or _contains_tenant_identity(item)
			for key, item in value.items()
		)
	if isinstance(value, list):
		return any(_contains_tenant_identity(item) for item in value)
	return False


def _unauthorized(start_response: StartResponse, request_id: str) -> list[bytes]:
	return _response(
		start_response, HTTPStatus.UNAUTHORIZED,
		{"error": "unauthorized", "request_id": request_id}, request_id,
		[("WWW-Authenticate", "Bearer")],
	)


def _response(
	start_response: StartResponse,
	status: HTTPStatus,
	body: dict[str, Any],
	request_id: str,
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
		("X-Correlation-ID", request_id),
		("X-PAMHA-API-Version", _API_VERSION),
	]
	if extra_headers:
		headers.extend(extra_headers)
	start_response(f"{status.value} {status.phrase}", headers)
	return [encoded]


__all__ = [
	"EngineHandler",
	"EngineOperation",
	"EngineUnavailableError",
	"create_engine_wsgi_app",
]
