from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Protocol

from jwt.exceptions import PyJWTError

from ..api import Authenticator, StartResponse
from ..api_security import strict_json_loads
from ..integration import TenantPrincipal
from ..rate_limit import SlidingWindowTenantRateLimiter, TenantRateLimiter
from .contracts import (
	EngineConsentVerifier,
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
	serialize_engine_response,
)

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_ENGINE_ID = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_API_VERSION = "v1"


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
		if self.subject_scoped and self.consent_verifier is None:
			raise ValueError("Subject-scoped engine routes require a consent verifier")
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


def create_engine_wsgi_app(
	operations: Iterable[EngineOperation],
	authenticate: Authenticator,
	*,
	max_request_bytes: int = 1_048_576,
	rate_limiter: TenantRateLimiter | None = None,
) -> Callable[[dict[str, Any], StartResponse], Iterable[bytes]]:
	"""Mount independent engine handlers behind shared auth, consent, and versioning."""
	if isinstance(max_request_bytes, bool) or not isinstance(max_request_bytes, int) or max_request_bytes < 1:
		raise ValueError("max_request_bytes must be a positive integer")
	operation_list = tuple(operations)
	if any(not isinstance(operation, EngineOperation) for operation in operation_list):
		raise TypeError("operations must contain EngineOperation values")
	routes = {operation.path: operation for operation in operation_list}
	if len(routes) == 0:
		raise ValueError("At least one engine operation is required")
	if len(routes) != len(operation_list):
		raise ValueError("Engine operation paths must be unique")
	limiter = rate_limiter or SlidingWindowTenantRateLimiter(max_requests=120)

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
		if not isinstance(principal, TenantPrincipal):
			return _unauthorized(start_response, request_id)
		decision = limiter.check(principal.tenant_id)
		if not decision.allowed:
			return _response(
				start_response, HTTPStatus.TOO_MANY_REQUESTS,
				{"error": "rate_limited", "request_id": request_id}, request_id,
				[("Retry-After", str(decision.retry_after_seconds))],
			)
		try:
			content_length = int(environ.get("CONTENT_LENGTH", ""))
		except ValueError:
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
			return _response(
				start_response, HTTPStatus.FORBIDDEN,
				{"error": "forbidden", "request_id": request_id}, request_id,
			)
		except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
			return _response(
				start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
				{"error": "invalid_request", "message": str(error), "request_id": request_id},
				request_id,
			)
		except RuntimeError:
			return _response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "authorization_unavailable", "request_id": request_id},
				request_id,
			)
		try:
			result = operation.handler(context, payload["data"])
		except PermissionError:
			return _response(
				start_response, HTTPStatus.FORBIDDEN,
				{"error": "forbidden", "request_id": request_id}, request_id,
			)
		except ValueError as error:
			return _response(
				start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
				{"error": "invalid_request", "message": str(error), "request_id": request_id},
				request_id,
			)
		except EngineUnavailableError:
			return _response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "engine_unavailable", "request_id": request_id}, request_id,
			)
		if (
			not isinstance(result, EngineResponse)
			or result.engine_id != operation.engine_id
			or result.request_id != request_id
		):
			return _response(
				start_response, HTTPStatus.INTERNAL_SERVER_ERROR,
				{"error": "invalid_engine_response", "request_id": request_id}, request_id,
			)
		status = (
			HTTPStatus.SERVICE_UNAVAILABLE
			if result.status is EngineResponseStatus.UNAVAILABLE
			else HTTPStatus.OK
		)
		return _response(start_response, status, serialize_engine_response(result), request_id)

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
					}],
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
