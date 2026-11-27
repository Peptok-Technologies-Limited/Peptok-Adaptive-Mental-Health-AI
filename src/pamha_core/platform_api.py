from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from http import HTTPStatus
from importlib.resources import files
from typing import Any

StartResponse = Callable[..., Any]
WSGIApplication = Callable[[dict[str, Any], StartResponse], Iterable[bytes]]

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_SERVICE_PREFIXES = {
	"assessments": ("/v1/assessments",),
	"engines": ("/v1/engines", "/v1/engine-openapi.json"),
	"inference": ("/v1/generations", "/metrics", "/health/live", "/health/ready"),
	"insights": ("/v1/insights",),
	"knowledge": ("/v1/knowledge", "/v1/admin/knowledge"),
	"recommendations": ("/v1/recommendations",),
	"scores": ("/v1/scores",),
	"verification": ("/v1/verifications",),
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
) -> WSGIApplication:
	"""Compose independently configured capability WSGI apps behind platform discovery routes."""
	if not isinstance(apps, Mapping):
		raise TypeError("apps must map known service names to WSGI applications")
	if set(apps) - set(_SERVICE_PREFIXES):
		raise ValueError("apps contains an unsupported PAMHA service name")
	if any(not callable(application) for application in apps.values()):
		raise TypeError("each mounted service must be a WSGI application")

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
		request_id = environ.get("HTTP_X_CORRELATION_ID", "")
		if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
			request_id = uuid.uuid4().hex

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

		service_id = _service_for_path(path)
		if service_id is None or service_id not in apps:
			return _platform_error(
				start_response, HTTPStatus.NOT_FOUND, "not_found",
				"Resource not found", request_id,
			)

		forwarded_environ = dict(environ)
		forwarded_environ["HTTP_X_CORRELATION_ID"] = request_id

		def add_platform_headers(
			status: str,
			headers: list[tuple[str, str]],
			exc_info: Any = None,
		) -> Any:
			header_names = {name.casefold() for name, _ in headers}
			platform_headers = list(headers)
			if "x-correlation-id" not in header_names:
				platform_headers.append(("X-Correlation-ID", request_id))
			if path.startswith("/v1/") and "x-pamha-api-version" not in header_names:
				platform_headers.append(("X-PAMHA-API-Version", "v1"))
			if "cache-control" not in header_names:
				platform_headers.append(("Cache-Control", "no-store"))
			if exc_info is None:
				return start_response(status, platform_headers)
			return start_response(status, platform_headers, exc_info)

		return apps[service_id](forwarded_environ, add_platform_headers)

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


def _service_for_path(path: str) -> str | None:
	matches = [
		(service_id, prefix)
		for service_id, prefixes in _SERVICE_PREFIXES.items()
		for prefix in prefixes
		if path == prefix or path.startswith(prefix + "/")
	]
	return max(matches, key=lambda match: len(match[1]))[0] if matches else None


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
