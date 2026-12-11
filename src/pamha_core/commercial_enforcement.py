from __future__ import annotations

import io
import json
import logging
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from http import HTTPStatus
from typing import Any

from jwt.exceptions import PyJWTError

from .api import Authenticator, StartResponse
from .api_security import strict_json_loads
from .commercial import (
	CommercialError,
	authorize_plan_use,
	pseudonymous_subject_digest,
	required_credits,
	SubscriptionStatus,
)
from .commercial_store import PostgresCommercialStore
from .integration import TenantPrincipal
from .platform_api import WSGIApplication

_LOGGER = logging.getLogger("pamha.commercial.enforcement")
_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9._:-]{1,200}$")
_BYPASS_PREFIXES = (
	"/v1/commercial",
	"/v1/admin/commercial",
)


@dataclass(frozen=True)
class CommercialRoutePolicy:
	path_prefix: str
	entitlement: str
	operation: str
	generation: bool = False
	longitudinal: bool = False
	safety_critical: bool = False
	input_token_estimator: Callable[[Mapping[str, Any]], int] | None = None
	output_token_ceiling: Callable[[Mapping[str, Any]], int] | None = None
	subject_ref: Callable[[Mapping[str, Any]], str | None] | None = None
	data_classification: str = "personal"

	def __post_init__(self) -> None:
		if not self.path_prefix.startswith("/v1/"):
			raise ValueError("Commercial route policies must use versioned paths")
		if not self.entitlement or not self.operation:
			raise ValueError("Commercial route policies require endpoint and operation identifiers")
		if self.longitudinal and not callable(self.subject_ref):
			raise ValueError("Longitudinal routes require a tenant-pseudonymous subject extractor")
		if self.generation and (
			not callable(self.input_token_estimator)
			or not callable(self.output_token_ceiling)
		):
			raise ValueError(
				"Generation routes require tokenizer-backed input and output estimators",
			)


class CommercialEnforcementMiddleware:
	"""Authenticate and meter routed PAMHA calls without altering service contracts."""

	def __init__(
		self,
		application: WSGIApplication,
		store: PostgresCommercialStore,
		authenticate: Authenticator,
		policies: Iterable[CommercialRoutePolicy],
		*,
		environment: str,
		tenant_secret: Callable[[str], bytes] | None = None,
		max_request_bytes: int = 1_048_576,
		max_response_bytes: int = 8_388_608,
	):
		if not callable(application):
			raise TypeError("application must be a WSGI application")
		if not isinstance(store, PostgresCommercialStore):
			raise TypeError("store must be a PostgresCommercialStore")
		if not callable(authenticate):
			raise TypeError("authenticate must be callable")
		policy_list = tuple(policies)
		if not policy_list or any(not isinstance(item, CommercialRoutePolicy) for item in policy_list):
			raise ValueError("At least one valid commercial route policy is required")
		prefixes = [item.path_prefix for item in policy_list]
		if len(prefixes) != len(set(prefixes)):
			raise ValueError("Commercial route policy prefixes must be unique")
		if any(item.longitudinal for item in policy_list) and not callable(tenant_secret):
			raise ValueError("Longitudinal usage requires a tenant-bound pseudonym secret provider")
		if environment not in {"testing", "staging", "production"}:
			raise ValueError("environment must be testing, staging, or production")
		if max_request_bytes < 1 or max_response_bytes < 1:
			raise ValueError("request and response limits must be positive")
		self.application = application
		self.store = store
		self.authenticate = authenticate
		self.policies = tuple(sorted(policy_list, key=lambda item: len(item.path_prefix), reverse=True))
		self.environment = environment
		self.tenant_secret = tenant_secret
		self.max_request_bytes = max_request_bytes
		self.max_response_bytes = max_response_bytes

	def __call__(
		self,
		environ: dict[str, Any],
		start_response: StartResponse,
	) -> Iterable[bytes]:
		path = environ.get("PATH_INFO", "")
		method = environ.get("REQUEST_METHOD", "GET").upper()
		if (
			not path.startswith("/v1/")
			or path.startswith(_BYPASS_PREFIXES)
			or path in {"/v1/capabilities", "/v1/engine-openapi.json"}
			or (
				path == "/v1/engines"
				or (
					path.startswith("/v1/engines/")
					and len(path.removeprefix("/v1/engines/").split("/")) == 1
				)
			) and method == "GET"
		):
			return self.application(environ, start_response)
		policy = next(
			(item for item in self.policies
				if path == item.path_prefix or path.startswith(item.path_prefix + "/")),
			None,
		)
		if policy is None:
			return _error(
				start_response, HTTPStatus.FORBIDDEN, "commercial_endpoint_unconfigured",
				"This API endpoint has no approved commercial policy",
			)
		if policy.safety_critical:
			return self.application(environ, start_response)

		principal, auth_error = self._authenticate(environ, start_response)
		if auth_error is not None:
			return auth_error
		assert principal is not None
		try:
			request_data = self._read_request(environ)
			settings = self.store.metering_settings(principal.tenant_id)
			authorize_plan_use(
				settings["plan"],
				subscription_status=SubscriptionStatus(settings["status"]),
				environment=self.environment,
				data_classification=policy.data_classification,
			)
			input_tokens = 0
			output_ceiling = 0
			if policy.generation:
				if policy.input_token_estimator is None or policy.output_token_ceiling is None:
					raise RuntimeError("Generation token estimators are not configured")
				input_tokens = policy.input_token_estimator(request_data)
				output_ceiling = policy.output_token_ceiling(request_data)
			if settings["plan"].plan_id == "developer":
				required_data_scope = {
					"synthetic": "data:synthetic",
					"deidentified": "data:deidentified",
				}.get(policy.data_classification)
				if required_data_scope is None or required_data_scope not in principal.scopes:
					raise CommercialError(
						"Developer access requires a trusted synthetic or de-identified data scope",
					)
			longitudinal_subject = None
			subject_digest = None
			if policy.longitudinal:
				if policy.subject_ref is None or self.tenant_secret is None:
					raise CommercialError("Longitudinal subject metering is not configured")
				subject = policy.subject_ref(request_data)
				if not isinstance(subject, str) or not subject:
					raise CommercialError("A tenant-pseudonymous subject identifier is required")
				secret = self.tenant_secret(principal.tenant_id)
				subject_digest = pseudonymous_subject_digest(secret, subject)
				longitudinal_subject = (subject, secret)
			reserved = required_credits(
				policy.operation,
				input_tokens=input_tokens,
				output_tokens=output_ceiling,
				weights=settings["operation_weights"],
				input_pic_per_1000=settings["input_pic_per_1000"],
				output_pic_per_1000=settings["output_pic_per_1000"],
			)
			idempotency_key = self._idempotency_key(environ, path)
			reservation = self.store.reserve_credits(
				principal.tenant_id,
				idempotency_key,
				policy.operation,
				reserved,
				policy.entitlement,
				subject_digest=subject_digest,
			)
		except CommercialError as error:
			return _error(
				start_response, HTTPStatus.PAYMENT_REQUIRED,
				"commercial_authorization_required", str(error),
			)
		except (KeyError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
			return _error(
				start_response, HTTPStatus.UNPROCESSABLE_ENTITY,
				"commercial_request_invalid", str(error),
			)
		except Exception as error:  # noqa: BLE001 - commercial checks must fail closed.
			_LOGGER.error(
				"Commercial reservation failed",
				extra={"error_type": type(error).__name__, "tenant_id": principal.tenant_id},
			)
			return _error(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				"commercial_check_unavailable", "Commercial authorization could not be verified",
			)
		if reservation.status != "reserved":
			return _error(
				start_response, HTTPStatus.CONFLICT, "idempotent_request_replayed",
				"This request has already been processed",
			)

		response_state: dict[str, Any] = {}

		def capture_start_response(status: str, headers: list[tuple[str, str]], exc_info=None):
			response_state["status"] = status
			response_state["headers"] = headers
			return lambda _data: None

		try:
			chunks = self.application(environ, capture_start_response)
			body: list[bytes] = []
			size = 0
			for chunk in chunks:
				size += len(chunk)
				if size > self.max_response_bytes:
					raise CommercialError("Response exceeds the configured commercial metering limit")
				body.append(chunk)
		except CommercialError as error:
			self.store.release_credits(principal.tenant_id, reservation.event_id)
			return _error(
				start_response, HTTPStatus.BAD_GATEWAY,
				"commercial_response_unmeterable", str(error),
			)
		except Exception:
			self.store.release_credits(principal.tenant_id, reservation.event_id)
			raise

		try:
			status_code = int(str(response_state.get("status", "500")).split(" ", 1)[0])
			if 200 <= status_code < 300:
				actual_input, actual_output = self._response_tokens(
					body, input_tokens, output_ceiling, policy.generation,
				)
				actual_credits = required_credits(
					policy.operation,
					input_tokens=actual_input,
					output_tokens=actual_output,
					weights=settings["operation_weights"],
					input_pic_per_1000=settings["input_pic_per_1000"],
					output_pic_per_1000=settings["output_pic_per_1000"],
				)
				if actual_credits > reservation.reserved_credits:
					raise CommercialError("Actual token usage exceeded its atomic reservation")
				self.store.complete_usage(
					principal.tenant_id, reservation.event_id, actual_credits,
					actual_input, actual_output,
					longitudinal_subject=longitudinal_subject,
				)
			else:
				self.store.release_credits(principal.tenant_id, reservation.event_id)
		except Exception as error:  # noqa: BLE001 - failed settlement must not return success.
			_LOGGER.error(
				"Commercial usage settlement failed",
				extra={"error_type": type(error).__name__, "tenant_id": principal.tenant_id},
			)
			return _error(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				"commercial_settlement_unavailable",
				"Usage settlement could not be verified",
			)

		status = response_state.get("status", "500 Internal Server Error")
		headers = response_state.get("headers", [])
		start_response(status, headers)
		return body

	def _authenticate(
		self,
		environ: dict[str, Any],
		start_response: StartResponse,
	) -> tuple[TenantPrincipal | None, list[bytes] | None]:
		authorization = environ.get("HTTP_AUTHORIZATION", "").split()
		if len(authorization) != 2 or authorization[0].casefold() != "bearer":
			return None, _error(
				start_response, HTTPStatus.UNAUTHORIZED, "unauthorized",
				"Valid bearer credentials are required",
			)
		try:
			principal = self.authenticate(authorization[1])
		except (PyJWTError, PermissionError, TypeError, ValueError):
			principal = None
		if not isinstance(principal, TenantPrincipal):
			return None, _error(
				start_response, HTTPStatus.UNAUTHORIZED, "unauthorized",
				"Valid bearer credentials are required",
			)
		return principal, None

	def _read_request(self, environ: dict[str, Any]) -> Mapping[str, Any]:
		try:
			length = int(environ.get("CONTENT_LENGTH", "0"))
		except (TypeError, ValueError) as error:
			raise ValueError("A valid Content-Length is required") from error
		if length < 0 or length > self.max_request_bytes:
			raise ValueError("Request exceeds the configured commercial metering limit")
		raw = environ["wsgi.input"].read(length)
		if len(raw) != length:
			raise ValueError("Request body is incomplete")
		environ["wsgi.input"] = io.BytesIO(raw)
		if not raw:
			return {}
		value = strict_json_loads(raw)
		if not isinstance(value, dict):
			raise ValueError("Metered API request bodies must be JSON objects")
		return value

	@staticmethod
	def _idempotency_key(environ: Mapping[str, Any], path: str) -> str:
		method = environ.get("REQUEST_METHOD", "GET").upper()
		if method in {"POST", "PUT", "PATCH"}:
			key = environ.get("HTTP_IDEMPOTENCY_KEY")
			if not isinstance(key, str) or not _IDEMPOTENCY_KEY.fullmatch(key):
				raise ValueError("Billable writes require a valid Idempotency-Key header")
			return f"{path}:{key}"
		request_id = environ.get("HTTP_X_CORRELATION_ID")
		if isinstance(request_id, str) and _IDEMPOTENCY_KEY.fullmatch(request_id):
			return f"{path}:{request_id}"
		return f"{path}:{uuid.uuid4().hex}"

	@staticmethod
	def _response_tokens(
		body: list[bytes],
		input_ceiling: int,
		output_ceiling: int,
		generation: bool,
	) -> tuple[int, int]:
		if not generation:
			return 0, 0
		try:
			payload = strict_json_loads(b"".join(body))
		except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
			return input_ceiling, output_ceiling
		if not isinstance(payload, dict):
			return input_ceiling, output_ceiling
		input_tokens = payload.get("input_tokens", input_ceiling)
		output_tokens = payload.get("output_tokens", output_ceiling)
		if (
			isinstance(input_tokens, bool) or not isinstance(input_tokens, int)
			or isinstance(output_tokens, bool) or not isinstance(output_tokens, int)
			or input_tokens < 0 or output_tokens < 0
		):
			return input_ceiling, output_ceiling
		return input_tokens, output_tokens


def _error(
	start_response: StartResponse,
	status: HTTPStatus,
	code: str,
	message: str,
) -> list[bytes]:
	body = json.dumps(
		{"error": code, "message": message},
		ensure_ascii=False,
		allow_nan=False,
	).encode("utf-8")
	start_response(f"{status.value} {status.phrase}", [
		("Content-Type", "application/json; charset=utf-8"),
		("Content-Length", str(len(body))),
		("Cache-Control", "no-store"),
	])
	return [body]


__all__ = ["CommercialEnforcementMiddleware", "CommercialRoutePolicy"]
