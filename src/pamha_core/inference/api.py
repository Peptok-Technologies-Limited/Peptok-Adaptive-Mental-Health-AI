from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from http import HTTPStatus
from importlib.resources import files
from typing import Any

from jsonschema import Draft202012Validator, ValidationError

from ..api import _AUTHENTICATION_REJECTION_ERRORS, StartResponse, _error, _response
from ..rate_limit import (
	RateLimitUnavailable,
	TenantRateLimiter,
	check_tenant_rate_limit,
	configure_tenant_rate_limiter,
)
from .contracts import InferenceContext
from .engine import (
	GenerationEngine,
	GenerationError,
	GenerationOptions,
	GenerationRequest,
)
from .gateway import (
	GenerationLimitError,
	InferenceAuthorizationError,
	InferenceCapacityError,
	PromptLimitError,
	RegistryInferenceService,
)
from .manager import ModelManager
from .observability import (
	HealthChecker,
	InferenceMetricsExporter,
	InferenceMonitor,
	MetricsRegistry,
)
from .security import Principal, RequestGuard

Authenticator = Callable[[str], Principal]


def create_inference_wsgi_app(
	engine: GenerationEngine,
	manager: ModelManager,
	authenticate: Authenticator,
	request_guard: RequestGuard,
	*,
	health: HealthChecker | None = None,
	metrics: MetricsRegistry | None = None,
	metrics_exporter: InferenceMetricsExporter | None = None,
	rate_limiter: TenantRateLimiter | None = None,
	max_request_bytes: int = 1_048_576,
	max_prompt_characters: int = 32_768,
) -> Callable[..., list[bytes]]:
	"""Create an authenticated JSON adapter; mount behind a production WSGI server and TLS."""
	if max_request_bytes < 1 or max_prompt_characters < 1:
		raise ValueError("Request size limits must be positive")
	limiter = configure_tenant_rate_limiter(rate_limiter)
	monitor = InferenceMonitor(
		metrics,
		logging.getLogger("pamha_core.inference.api"),
		metrics_exporter,
	)
	inference_service = RegistryInferenceService(
		engine,
		manager,
		request_guard,
		monitor=monitor,
	)
	health_checker = health or HealthChecker()
	openapi = json.loads(files("pamha_core.inference").joinpath("openapi.json").read_text(encoding="utf-8"))
	request_validator = Draft202012Validator(openapi["components"]["schemas"]["GenerationRequest"])

	def app(environ: dict[str, Any], start_response: StartResponse) -> list[bytes]:
		path = environ.get("PATH_INFO", "")
		method = environ.get("REQUEST_METHOD", "")
		if path == "/health/live" and method == "GET":
			return _response(start_response, HTTPStatus.OK, health_checker.liveness().as_dict())
		if path == "/health/ready" and method == "GET":
			report = health_checker.readiness()
			status = HTTPStatus.OK if report.status == "ok" else HTTPStatus.SERVICE_UNAVAILABLE
			return _response(start_response, status, {"status": report.status})
		if path == "/openapi.json" and method == "GET":
			body = files("pamha_core.inference").joinpath("openapi.json").read_bytes()
			start_response("200 OK", [
				("Content-Type", "application/json; charset=utf-8"),
				("Content-Length", str(len(body))),
				("Cache-Control", "no-store"),
			])
			return [body]
		if path == "/metrics":
			if method != "GET":
				return _error(start_response, HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed", "Use GET")
			principal, failure = _authenticate(environ, authenticate, start_response)
			if failure is not None:
				return failure
			if principal is None or not principal.has_permission("inference:metrics:read"):
				return _error(start_response, HTTPStatus.FORBIDDEN, "forbidden", "Metrics access is not authorized")
			body = monitor.metrics.render_prometheus().encode("utf-8")
			start_response("200 OK", [
				("Content-Type", "text/plain; version=0.0.4; charset=utf-8"),
				("Content-Length", str(len(body))),
				("Cache-Control", "no-store"),
			])
			return [body]
		if path != "/v1/generations":
			return _error(start_response, HTTPStatus.NOT_FOUND, "not_found", "Resource not found")
		if method != "POST":
			return _error(start_response, HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed", "Use POST")
		principal, failure = _authenticate(environ, authenticate, start_response)
		if failure is not None:
			return failure
		if principal is None:
			return _error(start_response, HTTPStatus.UNAUTHORIZED, "unauthorized", "Valid bearer credentials are required")
		try:
			decision = check_tenant_rate_limit(limiter, principal.tenant_id)
		except RateLimitUnavailable:
			return _error(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				"rate_limiter_unavailable", "Request limit cannot be verified",
			)
		if not decision.allowed:
			return _error(
				start_response, HTTPStatus.TOO_MANY_REQUESTS,
				"rate_limited", "Request limit exceeded",
				[("Retry-After", str(decision.retry_after_seconds))],
			)
		if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
			return _error(start_response, HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "unsupported_media_type",
						  "Content-Type must be application/json")
		try:
			content_length = int(environ.get("CONTENT_LENGTH", ""))
		except (TypeError, ValueError):
			return _error(start_response, HTTPStatus.LENGTH_REQUIRED, "content_length_required",
						  "A valid Content-Length is required")
		if content_length < 0 or content_length > max_request_bytes:
			return _error(start_response, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request_too_large",
						  "Request exceeds the configured size limit")
		try:
			payload = json.loads(
				environ["wsgi.input"].read(content_length),
				object_pairs_hook=_reject_duplicate_keys,
				parse_constant=_reject_json_constant,
			)
			request_validator.validate(payload)
			model_id = payload["model_id"]
			model_version = payload["model_version"]
			prompt = payload["prompt"]
			raw_options = payload.get("options", {})
			if not prompt or len(prompt) > max_prompt_characters:
				raise ValueError("invalid_fields")
			options = GenerationOptions(**raw_options)
			if options.max_new_tokens > request_guard.quota.max_generation_tokens:
				return _error(start_response, HTTPStatus.UNPROCESSABLE_ENTITY, "generation_limit_exceeded",
							  "max_new_tokens exceeds the tenant limit")
		except (
			KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError,
			ValidationError, ValueError,
		):
			return _error(start_response, HTTPStatus.UNPROCESSABLE_ENTITY, "invalid_request",
						  "Request does not match the generation contract")

		request_id = uuid.uuid4().hex
		try:
			result = inference_service.generate(
				InferenceContext(
					principal=principal,
					request_id=request_id,
					caller="public_api",
					purpose="text_generation",
				),
				GenerationRequest(
					prompt=prompt,
					model_id=model_id,
					model_version=model_version,
					options=options,
				),
			)
		except PromptLimitError:
			return _error(start_response, HTTPStatus.UNPROCESSABLE_ENTITY, "prompt_limit_exceeded",
						  "Prompt exceeds the tenant or model context limit")
		except GenerationLimitError:
			return _error(start_response, HTTPStatus.UNPROCESSABLE_ENTITY, "generation_limit_exceeded",
						  "max_new_tokens exceeds the tenant limit")
		except InferenceAuthorizationError:
			return _error(start_response, HTTPStatus.FORBIDDEN, "forbidden", "Request is not authorized")
		except (PermissionError, InferenceCapacityError):
			return _error(start_response, HTTPStatus.TOO_MANY_REQUESTS, "request_limit_exceeded",
						  "Request is not permitted by tenant policy or capacity")
		except GenerationError:
			return _error(start_response, HTTPStatus.INTERNAL_SERVER_ERROR, "inference_failed",
						  "Generation could not be completed",
						  [("X-Request-ID", request_id)])
		except Exception as exc:  # noqa: BLE001 - inference engine and registry failures map to a generic 500.
			monitor.logger.error(
				"Inference generation failed request_id=%s error_type=%s",
				request_id,
				type(exc).__name__,
			)
			return _error(start_response, HTTPStatus.INTERNAL_SERVER_ERROR, "inference_failed",
						  "Generation could not be completed",
						  [("X-Request-ID", request_id)])
		return _response(start_response, HTTPStatus.OK, {
			"request_id": request_id,
			"model_id": result.model_id,
			"model_version": result.model_version,
			"text": result.text,
			"input_tokens": len(result.prompt_tokens),
			"output_tokens": len(result.generated_tokens),
			"stopped_early": result.stopped_early,
		}, [("X-Request-ID", request_id)])

	return app


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
	result: dict[str, Any] = {}
	for key, value in pairs:
		if key in result:
			raise ValueError("duplicate_json_key")
		result[key] = value
	return result


def _reject_json_constant(value: str) -> None:
	raise ValueError(f"invalid_json_number:{value}")


def _authenticate(
	environ: dict[str, Any],
	authenticate: Authenticator,
	start_response: StartResponse,
) -> tuple[Principal | None, list[bytes] | None]:
	authorization = environ.get("HTTP_AUTHORIZATION", "").split()
	if len(authorization) != 2 or authorization[0].casefold() != "bearer":
		return None, _error(
			start_response, HTTPStatus.UNAUTHORIZED, "unauthorized",
			"Valid bearer credentials are required", [("WWW-Authenticate", "Bearer")],
		)
	try:
		principal = authenticate(authorization[1])
	except _AUTHENTICATION_REJECTION_ERRORS:
		return None, _error(
			start_response, HTTPStatus.UNAUTHORIZED, "unauthorized",
			"Valid bearer credentials are required", [("WWW-Authenticate", "Bearer")],
		)
	if not isinstance(principal, Principal):
		return None, _error(
			start_response, HTTPStatus.UNAUTHORIZED, "unauthorized",
			"Valid bearer credentials are required", [("WWW-Authenticate", "Bearer")],
		)
	return principal, None


__all__ = ["create_inference_wsgi_app"]
