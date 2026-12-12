from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Mapping
from http import HTTPStatus
from importlib.resources import files
from typing import Any

from .platform_runtime import (
	PlatformRequestOrchestrator,
	PlatformSettings,
	request_id_from_environ,
)

StartResponse = Callable[..., Any]
WSGIApplication = Callable[[dict[str, Any], StartResponse], Iterable[bytes]]

_LOGGER = logging.getLogger("pamha.platform")
_SERVICE_PREFIXES = {
	"assessments": ("/v1/assessments",),
	"commercial": ("/v1/commercial", "/v1/admin/commercial"),
	"engines": ("/v1/engines", "/v1/engine-openapi.json"),
	"inference": ("/v1/generations",),
	"insights": ("/v1/insights",),
	"employer_insights": ("/v1/enterprise-insights",),
	"knowledge": ("/v1/knowledge", "/v1/admin/knowledge"),
	"recommendations": ("/v1/recommendations",),
	"scores": ("/v1/scores",),
	"verification": ("/v1/verifications",),
	"memory": ("/v1/memory",),
	"safety": ("/v1/safety",),
	"adapt": ("/v1/adapt",),
	"converse": ("/v1/converse",),
}
_ENGINE_IDS = (
	"mental_health_knowledge",
	"mental_health_reasoning",
	"emotional_intelligence",
	"assessment",
	"longitudinal_intelligence",
	"recommendation",
	"risk_intelligence",
	"clinical_intelligence",
	"social_support",
	"enterprise_intelligence",
)


def create_platform_wsgi_app(
	apps: Mapping[str, WSGIApplication],
	*,
	settings: PlatformSettings | None = None,
	required_services: Iterable[str] = (),
	readiness_checks: Mapping[str, Callable[[], bool]] | None = None,
	service_prefixes: Mapping[str, tuple[str, ...]] | None = None,
	orchestrator: PlatformRequestOrchestrator | None = None,
	metrics_authorizer: Callable[[dict[str, Any]], bool] | None = None,
) -> WSGIApplication:
	"""Compose independently configured capability WSGI apps behind platform discovery routes."""
	if not isinstance(apps, Mapping):
		raise TypeError("apps must map known service names to WSGI applications")
	if set(apps) - set(_SERVICE_PREFIXES):
		raise ValueError("apps contains an unsupported PAMHA service name")
	if any(not callable(application) for application in apps.values()):
		raise TypeError("each mounted service must be a WSGI application")
	if isinstance(required_services, (str, bytes)):
		raise ValueError("required_services must contain known service identifiers")
	try:
		required_service_set = frozenset(required_services)
	except TypeError as error:
		raise ValueError("required_services must contain known service identifiers") from error
	if any(
		not isinstance(service, str) or service not in _SERVICE_PREFIXES
		for service in required_service_set
	):
		raise ValueError("required_services must contain known service identifiers")
	if readiness_checks is not None and (
		not isinstance(readiness_checks, Mapping)
		or set(readiness_checks) - set(_SERVICE_PREFIXES)
		or any(not callable(check) for check in readiness_checks.values())
	):
		raise ValueError("readiness_checks must map known services to callables")
	if metrics_authorizer is not None and not callable(metrics_authorizer):
		raise TypeError("metrics_authorizer must be callable")
	prefixes = _validated_service_prefixes(
		_SERVICE_PREFIXES if service_prefixes is None else service_prefixes,
	)
	if settings is not None and not isinstance(settings, PlatformSettings):
		raise TypeError("settings must be a PlatformSettings value")
	platform_settings = settings or PlatformSettings.from_environment()
	if orchestrator is not None and not isinstance(
		orchestrator, PlatformRequestOrchestrator,
	):
		raise TypeError("orchestrator must be a PlatformRequestOrchestrator")
	request_orchestrator = (
		PlatformRequestOrchestrator(platform_settings)
		if orchestrator is None else orchestrator
	)

	catalog_bytes = files("pamha_core").joinpath("platform_api_catalog.json").read_bytes()
	catalog = json.loads(catalog_bytes)
	engine_catalog_bytes = files("pamha_core").joinpath("engine_catalog.json").read_bytes()
	engine_catalog = json.loads(engine_catalog_bytes)
	if (
		not isinstance(engine_catalog, dict)
		or not isinstance(engine_catalog.get("systems"), list)
		or tuple(
			system.get("system_id")
			for system in engine_catalog["systems"]
			if isinstance(system, dict)
		) != _ENGINE_IDS
	):
		raise RuntimeError("The PAMHA engine catalog must define the ten versioned systems")
	openapi_bytes = files("pamha_core").joinpath("platform_api_openapi.json").read_bytes()
	mounted_services = frozenset(apps)

	def app(environ: dict[str, Any], start_response: StartResponse) -> Iterable[bytes]:
		path = environ.get("PATH_INFO", "")
		method = environ.get("REQUEST_METHOD", "")
		request_id = request_id_from_environ(environ)

		if path == "/health/live":
			if method != "GET":
				return _platform_error(
					start_response, HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed",
					"Use GET", request_id,
				)
			return _platform_json(start_response, HTTPStatus.OK, {
				"status": "alive",
				"request_id": request_id,
				"api_version": platform_settings.api_version,
			}, request_id)

		if path == "/health/ready":
			if method != "GET":
				return _platform_error(
					start_response, HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed",
					"Use GET", request_id,
				)
			checks = _readiness_report(
				apps, required_service_set, readiness_checks or {},
			)
			ready = all(
				checks.get(service_id, {}).get("status") == "ready"
				for service_id in required_service_set
			)
			return _platform_json(
				start_response,
				HTTPStatus.OK if ready else HTTPStatus.SERVICE_UNAVAILABLE,
				{
					"status": "ready" if ready else "not_ready",
					"readiness_scope": "configured_service_composition",
					"request_id": request_id,
					"services": checks,
				},
				request_id,
			)

		if path == "/metrics":
			if method != "GET":
				return _platform_error(
					start_response, HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed",
					"Use GET", request_id,
				)
			if metrics_authorizer is None:
				if "inference" in apps:
					return request_orchestrator.invoke(
						"inference", apps["inference"], environ, start_response, request_id,
					)
				return _platform_error(
					start_response, HTTPStatus.NOT_FOUND, "not_found",
					"Resource not found", request_id,
				)
			try:
				authorized = metrics_authorizer(environ)
			except Exception as error:  # noqa: BLE001 - metrics authorization fails closed.
				_LOGGER.error(
					"Platform metrics authorization failed",
					extra={
						"event": "metrics_authorization_failed",
						"component": "platform",
						"request_id": request_id,
						"error_type": type(error).__name__,
					},
				)
				authorized = False
			if not isinstance(authorized, bool) or not authorized:
				return _platform_error(
					start_response, HTTPStatus.FORBIDDEN, "forbidden",
					"Metrics access is not authorized", request_id,
				)
			body = request_orchestrator.metrics.render_prometheus().encode("utf-8")
			return _platform_response(
				start_response, HTTPStatus.OK, body, request_id,
				"text/plain; version=0.0.4; charset=utf-8",
			)

		if path == "/openapi.json":
			if method != "GET":
				return _platform_error(
					start_response, HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed",
					"Use GET", request_id,
				)
			return _platform_response(
				start_response, HTTPStatus.OK, openapi_bytes, request_id,
				"application/json; charset=utf-8",
			)

		if path == "/v1/capabilities":
			if method != "GET":
				return _platform_error(
					start_response, HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed",
					"Use GET", request_id,
				)
			body = dict(catalog)
			body["services"] = [
				{
					**{
						key: value for key, value in service.items()
						if key != "required_services"
					},
					"mounted": bool(service["required_services"])
					and set(service["required_services"]).issubset(mounted_services),
					"readiness": _capability_readiness(
						service, apps, readiness_checks or {},
					),
				}
				for service in catalog["services"]
			]
			return _platform_json(start_response, HTTPStatus.OK, body, request_id)

		if path == "/v1/engines":
			if method != "GET":
				return _platform_error(
					start_response, HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed",
					"Use GET", request_id,
				)
			return _platform_json(
				start_response, HTTPStatus.OK,
				_engine_catalog_response(engine_catalog, mounted_services), request_id,
			)

		engine_detail_path = (
			path.startswith("/v1/engines/")
			and len(path.removeprefix("/v1/engines/").split("/")) == 1
		)
		if engine_detail_path:
			if method != "GET":
				return _platform_error(
					start_response, HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed",
					"Use GET", request_id,
				)
			system_id = path.removeprefix("/v1/engines/")
			system = next(
				(item for item in engine_catalog["systems"] if item["system_id"] == system_id),
				None,
			)
			if system is None:
				return _platform_error(
					start_response, HTTPStatus.NOT_FOUND, "not_found",
					"Engine not found", request_id,
				)
			return _platform_json(start_response, HTTPStatus.OK, {
				"catalog_version": engine_catalog["catalog_version"],
				"system": _engine_system_response(system, mounted_services),
			}, request_id)

		if path.startswith("/v1/"):
			content_length = environ.get("CONTENT_LENGTH")
			if method in {"POST", "PUT", "PATCH"} and not content_length:
				return _platform_error(
					start_response, HTTPStatus.LENGTH_REQUIRED,
					"content_length_required",
					"A valid Content-Length is required.", request_id,
				)
			if content_length:
				try:
					request_bytes = int(content_length)
				except (TypeError, ValueError):
					return _platform_error(
						start_response, HTTPStatus.LENGTH_REQUIRED,
						"content_length_required",
						"A valid Content-Length is required.", request_id,
					)
				if request_bytes < 0 or request_bytes > platform_settings.max_request_bytes:
					return _platform_error(
						start_response, HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
						"request_too_large",
						"Request exceeds the configured platform size limit.", request_id,
					)

		service_id = _service_for_path(path, prefixes)
		if service_id is None:
			return _platform_error(
				start_response, HTTPStatus.NOT_FOUND, "not_found",
				"Resource not found", request_id,
			)

		target_service_id = service_id
		if target_service_id == "safety":
			target_service_id = "engines"
		elif target_service_id == "adapt":
			target_service_id = "recommendations"
		elif target_service_id == "converse":
			target_service_id = "knowledge"
		if target_service_id not in apps:
			return _platform_error(
				start_response, HTTPStatus.NOT_FOUND, "not_found",
				"Resource not found", request_id,
			)

		forward_environ = dict(environ)
		forward_environ["PATH_INFO"] = _forward_path(service_id, path)
		return request_orchestrator.invoke(
			target_service_id, apps[target_service_id],
			forward_environ, start_response, request_id,
		)

	return app


def _engine_catalog_response(
	catalog: dict[str, Any],
	mounted_services: frozenset[str],
) -> dict[str, Any]:
	return {
		"catalog_version": catalog["catalog_version"],
		"architecture": catalog["architecture"],
		"systems": [
			_engine_system_response(system, mounted_services)
			for system in catalog["systems"]
		],
	}


def _engine_system_response(
	system: dict[str, Any],
	mounted_services: frozenset[str],
) -> dict[str, Any]:
	return {
		**system,
		"mounted_services": [
			service_id for service_id in system["mounted_services"]
			if service_id in mounted_services
		],
	}


def _service_for_path(
	path: str,
	service_prefixes: Mapping[str, tuple[str, ...]] = _SERVICE_PREFIXES,
) -> str | None:
	matches = [
		(service_id, prefix)
		for service_id, prefixes in service_prefixes.items()
		for prefix in prefixes
		if path == prefix or path.startswith(prefix + "/")
	]
	return max(matches, key=lambda match: len(match[1]))[0] if matches else None


def _forward_path(service_id: str, path: str) -> str:
	"""Translate product aliases to their existing guarded reference routes."""
	if service_id == "safety":
		suffix = path.removeprefix("/v1/safety/")
		if suffix == "assessments":
			return "/v1/engines/risk_intelligence/assessments"
	if service_id == "converse":
		if path == "/v1/converse/conversations":
			return "/v1/knowledge/conversations"
	if service_id == "adapt":
		suffix = path.removeprefix("/v1/adapt/")
		if suffix:
			return f"/v1/recommendations/{suffix}"
		return "/v1/recommendations"
	return path


def _validated_service_prefixes(
	service_prefixes: Mapping[str, tuple[str, ...]] | None,
) -> dict[str, tuple[str, ...]]:
	if not isinstance(service_prefixes, Mapping) or set(service_prefixes) - set(_SERVICE_PREFIXES):
		raise ValueError("service_prefixes must use known service identifiers")
	result: dict[str, tuple[str, ...]] = {}
	seen: set[str] = set()
	for service_id, raw_prefixes in service_prefixes.items():
		if not isinstance(raw_prefixes, tuple) or not raw_prefixes:
			raise ValueError(f"{service_id} prefixes must be a non-empty tuple")
		for prefix in raw_prefixes:
			if (
				not isinstance(prefix, str)
				or not prefix.startswith("/v1/")
				or prefix in {"/v1/capabilities", "/v1/engines/"}
				or prefix in seen
			):
				raise ValueError("service prefixes must be unique, versioned route paths")
			seen.add(prefix)
		result[service_id] = raw_prefixes
	return result


def _readiness_report(
	apps: Mapping[str, WSGIApplication],
	required_services: frozenset[str],
	readiness_checks: Mapping[str, Callable[[], bool]],
) -> dict[str, dict[str, str]]:
	services = set(apps) | set(required_services) | set(readiness_checks)
	report: dict[str, dict[str, str]] = {}
	for service_id in sorted(services):
		if service_id not in apps:
			report[service_id] = {"status": "not_mounted"}
			continue
		check = readiness_checks.get(service_id)
		if check is None:
			report[service_id] = {"status": "unknown"}
			continue
		try:
			result = check()
		except Exception as error:  # noqa: BLE001 - readiness callbacks fail closed.
			_LOGGER.error(
				"PAMHA readiness check failed",
				extra={
					"event": "readiness_check_failed",
					"component": service_id,
					"error_type": type(error).__name__,
				},
			)
			report[service_id] = {"status": "not_ready"}
		else:
			if not isinstance(result, bool):
				raise TypeError(f"Readiness check for {service_id} must return bool")
			report[service_id] = {"status": "ready" if result else "not_ready"}
	return report


def _capability_readiness(
	service: Mapping[str, Any],
	apps: Mapping[str, WSGIApplication],
	readiness_checks: Mapping[str, Callable[[], bool]],
) -> str:
	required = service["required_services"]
	if not required or not set(required).issubset(apps):
		return "not_ready"
	states = []
	for service_id in required:
		check = readiness_checks.get(service_id)
		if check is None:
			states.append("unknown")
			continue
		try:
			ready = check()
		except Exception as error:  # noqa: BLE001 - readiness callbacks fail closed.
			_LOGGER.error(
				"Capability readiness check failed",
				extra={
					"event": "capability_readiness_failed",
					"component": service_id,
					"error_type": type(error).__name__,
				},
			)
			states.append("not_ready")
		else:
			if not isinstance(ready, bool):
				raise TypeError(f"Readiness check for {service_id} must return bool")
			states.append("ready" if ready else "not_ready")
	if "not_ready" in states:
		return "not_ready"
	return "ready" if all(state == "ready" for state in states) else "unknown"


def _platform_json(
	start_response: StartResponse,
	status: HTTPStatus,
	body: dict[str, Any],
	request_id: str,
) -> list[bytes]:
	encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
	return _platform_response(
		start_response, status, encoded, request_id, "application/json; charset=utf-8",
	)


def _platform_error(
	start_response: StartResponse,
	status: HTTPStatus,
	code: str,
	message: str,
	request_id: str,
) -> list[bytes]:
	return _platform_json(start_response, status, {
		"error": code,
		"message": message,
		"request_id": request_id,
	}, request_id)


def _platform_response(
	start_response: StartResponse,
	status: HTTPStatus,
	body: bytes,
	request_id: str,
	content_type: str,
) -> list[bytes]:
	start_response(f"{status.value} {status.phrase}", [
		("Content-Type", content_type),
		("Content-Length", str(len(body))),
		("Cache-Control", "no-store"),
		("X-Content-Type-Options", "nosniff"),
		("X-Frame-Options", "DENY"),
		("Referrer-Policy", "no-referrer"),
		("X-Correlation-ID", request_id),
		("X-PAMHA-API-Version", "v1"),
	])
	return [body]
