from __future__ import annotations

import json
import logging
import re
import time
import uuid
from http import HTTPStatus
from typing import Any, Callable
from urllib.parse import parse_qs, unquote

from ..api import _AUTHENTICATION_REJECTION_ERRORS, Authenticator, StartResponse
from ..api_security import strict_json_loads
from ..integration import TenantPrincipal, authorize_tenant
from ..rate_limit import (
	RateLimitUnavailable,
	TenantRateLimiter,
	check_tenant_rate_limit,
	configure_tenant_rate_limiter,
)
from .evaluation import (
	RecommendationEvaluationAnalytics,
	RecommendationOutcomeAnalytics,
	RequestMetrics,
)
from .intelligence import RecommendationIntelligenceService, RecommendationRequest
from .models import RecommendationFeedback
from .resources import RESOURCE_READ_SCOPE, SupportResourceDirectory
from .services import (
	ContentCatalogService,
	CopingToolsService,
	ProfessionalHelpService,
	RecommendationAuditService,
	RecommendationFeedbackService,
	RecommendationPrivacyService,
	SupportGroupsService,
)

_LOGGER = logging.getLogger(__name__)
_BASE = "/v1/recommendations"
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


class _RequestFailure(Exception):
	def __init__(self, status: HTTPStatus, code: str, message: str):
		super().__init__(message)
		self.status = status
		self.code = code


def create_wsgi_app(
	content: ContentCatalogService,
	coping: CopingToolsService,
	professionals: ProfessionalHelpService,
	groups: SupportGroupsService,
	feedback: RecommendationFeedbackService,
	authenticate: Authenticator,
	max_request_bytes: int = 262_144,
	*, audit: RecommendationAuditService | None = None,
	privacy: RecommendationPrivacyService | None = None,
	intelligence: RecommendationIntelligenceService | None = None,
	evaluation: RecommendationEvaluationAnalytics | None = None,
	outcomes: RecommendationOutcomeAnalytics | None = None,
	resources: SupportResourceDirectory | None = None,
	request_metrics: RequestMetrics | None = None,
	rate_limiter: TenantRateLimiter | None = None,
) -> Callable[..., list[bytes]]:
	"""Build the versioned platform-neutral recommendations WSGI API."""
	if (
		not isinstance(max_request_bytes, int) or isinstance(max_request_bytes, bool)
		or max_request_bytes < 1
	):
		raise ValueError("max_request_bytes must be positive")
	limiter = configure_tenant_rate_limiter(rate_limiter)

	def app(environ: dict[str, Any], start_response: StartResponse) -> list[bytes]:
		path = environ.get("PATH_INFO", "")
		started_at = time.perf_counter()
		if path.startswith("/v1/adapt/"):
			path = "/v1/recommendations/" + path.removeprefix("/v1/adapt/")
		elif path == "/v1/adapt":
			path = "/v1/recommendations"
		tenant_id: str | None = None
		provided_request_id = environ.get("HTTP_X_REQUEST_ID", "")
		request_id = (
			provided_request_id
			if isinstance(provided_request_id, str) and _REQUEST_ID.fullmatch(provided_request_id)
			else uuid.uuid4().hex
		)

		def start_response_with_request_id(
			status: str, headers: list[tuple[str, str]], exc_info: Any = None,
		) -> Any:
			if request_metrics is not None and tenant_id is not None:
				try:
					request_metrics.record(
						tenant_id, environ.get("REQUEST_METHOD", ""), _route_label(path),
						int(status.split(" ", 1)[0]),
						(max(0.0, time.perf_counter() - started_at) * 1000),
					)
				except Exception:  # noqa: BLE001 - metrics failure must not block request processing.
					_LOGGER.exception("Could not record request metrics request_id=%s", request_id)
			response_headers = [*headers, ("X-Request-ID", request_id)]
			if exc_info is None:
				return start_response(status, response_headers)
			return start_response(status, response_headers, exc_info)

		if path == "/v1/health":
			if environ.get("REQUEST_METHOD") != "GET":
				return _response(start_response_with_request_id, HTTPStatus.METHOD_NOT_ALLOWED, {
					"error": "method_not_allowed", "message": "HTTP method is not supported",
				})
			return _response(start_response_with_request_id, HTTPStatus.OK, {
				"status": "ok", "check": "liveness",
			})
		if path != _BASE and not path.startswith(_BASE + "/"):
			return _response(start_response_with_request_id, HTTPStatus.NOT_FOUND, {"error": "not_found"})
		authorization = environ.get("HTTP_AUTHORIZATION", "").split()
		if len(authorization) != 2 or authorization[0].casefold() != "bearer":
			return _unauthorized(start_response_with_request_id)
		try:
			principal = authenticate(authorization[1])
		except _AUTHENTICATION_REJECTION_ERRORS:
			return _unauthorized(start_response_with_request_id)
		if not isinstance(principal, TenantPrincipal):
			return _unauthorized(start_response_with_request_id)
		tenant_id = principal.tenant_id
		try:
			decision = check_tenant_rate_limit(limiter, tenant_id)
		except RateLimitUnavailable:
			return _response(
				start_response_with_request_id, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "rate_limiter_unavailable", "message": "Request limit cannot be verified"},
			)
		if not decision.allowed:
			return _response(
				start_response_with_request_id, HTTPStatus.TOO_MANY_REQUESTS,
				{"error": "rate_limited", "message": "Request limit exceeded"},
				[("Retry-After", str(decision.retry_after_seconds))],
			)

		method = environ.get("REQUEST_METHOD", "")
		if method not in {"GET", "POST", "PUT", "DELETE"}:
			return _response(start_response_with_request_id, HTTPStatus.METHOD_NOT_ALLOWED, {
				"error": "method_not_allowed", "message": "HTTP method is not supported",
			})
		try:
			payload = _read_payload(environ, method, max_request_bytes)
			query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=False, strict_parsing=False)
			result, status = _dispatch(
				method, path, principal, payload, query,
				content, coping, professionals, groups, feedback, audit, privacy, intelligence,
				evaluation, outcomes, resources, request_metrics,
			)
			return _response(start_response_with_request_id, status, result)
		except _RequestFailure as error:
			return _response(start_response_with_request_id, error.status, {
				"error": error.code, "message": str(error),
			})
		except PermissionError:
			return _response(start_response_with_request_id, HTTPStatus.FORBIDDEN, {
				"error": "forbidden", "message": "Request is not authorized",
			})
		except ValueError as error:
			message = str(error)
			if "not found" in message.casefold():
				status = HTTPStatus.NOT_FOUND
				code = "not_found"
			elif "duplicate" in message.casefold() or "version conflict" in message.casefold():
				status = HTTPStatus.CONFLICT
				code = "conflict"
			else:
				status = HTTPStatus.UNPROCESSABLE_ENTITY
				code = "invalid_request"
			return _response(start_response_with_request_id, status, {"error": code, "message": message})
		except RuntimeError:
			return _response(start_response_with_request_id, HTTPStatus.SERVICE_UNAVAILABLE, {
				"error": "provider_unavailable",
				"message": "A required external provider is not configured or available",
			})
		except Exception:  # noqa: BLE001 - recommendation failures map to a generic WSGI 500.
			_LOGGER.exception("Recommendation request failed request_id=%s", request_id)
			return _response(start_response_with_request_id, HTTPStatus.INTERNAL_SERVER_ERROR, {
				"error": "processing_error", "message": "Recommendation request could not be completed",
			})

	return app


def _read_payload(environ: dict[str, Any], method: str, maximum: int) -> dict[str, Any]:
	if method in {"GET", "DELETE"}:
		return {}
	if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
		raise _RequestFailure(
			HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "unsupported_media_type",
			"Content-Type must be application/json",
		)
	try:
		length = int(environ.get("CONTENT_LENGTH", ""))
	except ValueError as error:
		raise _RequestFailure(
			HTTPStatus.LENGTH_REQUIRED, "content_length_required",
			"A valid Content-Length is required",
		) from error
	if length < 0:
		raise ValueError("Content-Length must be non-negative")
	if length > maximum:
		raise _RequestFailure(
			HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request_too_large",
			"Request exceeds the configured size limit",
		)
	try:
		body = environ["wsgi.input"].read(length)
		payload = strict_json_loads(body)
	except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as error:
		raise ValueError("Request body must be valid JSON") from error
	if not isinstance(payload, dict):
		raise ValueError("Request body must be a JSON object")
	return payload


def _value(query: dict[str, list[str]], name: str, default: str | None = None) -> str | None:
	values = query.get(name)
	return values[0] if values else default


def _route_label(path: str) -> str:
	if path == "/v1/health":
		return "health"
	parts = [part for part in path[len(_BASE):].strip("/").split("/") if part]
	if not parts:
		return "recommendations"
	known = {
		"generate", "refresh", "history", "preferences", "dismiss", "explain",
		"status", "content", "coping", "professionals", "preparations", "referrals",
		"bookings", "escalations", "groups", "memberships", "feedback", "audit",
			"privacy", "evaluation", "resources",
	}
	return parts[0] if parts[0] in known else "recommendation_item"


def _int_value(value: str | None, default: int) -> int:
	if value is None:
		return default
	try:
		return int(value)
	except ValueError as error:
		raise ValueError("Query limit/age must be an integer") from error


def _private_history_limit(value: str | None, default: int = 100) -> int:
	return _bounded_api_int(_int_value(value, default), "limit", 1, 100)


def _required(data: dict[str, Any], name: str) -> Any:
	if name not in data:
		raise ValueError(f"{name} is required")
	return data[name]


def _dispatch(
	method: str, path: str, principal: TenantPrincipal, body: dict[str, Any],
	query: dict[str, list[str]], content: ContentCatalogService,
	coping: CopingToolsService, professionals: ProfessionalHelpService,
	groups: SupportGroupsService, feedback: RecommendationFeedbackService,
	audit: RecommendationAuditService | None, privacy: RecommendationPrivacyService | None,
	intelligence: RecommendationIntelligenceService | None,
	evaluation: RecommendationEvaluationAnalytics | None,
	outcomes: RecommendationOutcomeAnalytics | None,
	resources: SupportResourceDirectory | None,
	request_metrics: RequestMetrics | None,
) -> tuple[dict[str, Any], HTTPStatus]:
	tenant = principal.tenant_id
	parts = [unquote(part) for part in path[len(_BASE):].strip("/").split("/") if part]
	if not parts:
		raise ValueError("Recommendation resource path is required")

	top_level_routes = {
		"generate", "refresh", "history", "preferences", "dismiss", "explain", "status",
		"content", "coping", "professionals", "preparations", "referrals", "bookings",
		"escalations", "groups", "memberships", "feedback", "audit", "privacy", "evaluation",
		"resources",
	}
	recommendation_item_route = parts[0] not in top_level_routes and (
		(len(parts) == 1 and method == "GET")
		or (len(parts) == 2 and parts[1] in {"feedback", "explain"})
	)
	if parts[0] in {
		"generate", "refresh", "history", "preferences", "dismiss", "explain", "status",
	} or recommendation_item_route:
		if intelligence is None:
			raise RuntimeError("Recommendation intelligence is not configured")
		if parts == ["generate"] and method == "POST":
			return intelligence.generate(
				principal, RecommendationRequest.from_dict(_nested(body, "request", {"request"})),
			), HTTPStatus.OK
		if parts == ["refresh"] and method == "POST":
			return intelligence.refresh(
				principal, RecommendationRequest.from_dict(_nested(body, "request", {"request"})),
			), HTTPStatus.OK
		if parts == ["history"] and method == "GET":
			return {"items": intelligence.history(
				principal, _value(query, "subject_ref") or "",
				limit=_private_history_limit(_value(query, "limit"), 50),
			)}, HTTPStatus.OK
		if parts == ["history", "reset"] and method == "POST":
			return intelligence.reset_history(
				principal, _required(body, "subject_ref"), _required(body, "consent_ref"),
			), HTTPStatus.OK
		if parts == ["preferences"] and method == "GET":
			return intelligence.preferences(
				principal, _value(query, "subject_ref") or "",
				_value(query, "consent_ref") or "",
			), HTTPStatus.OK
		if parts == ["preferences"] and method == "POST":
			return intelligence.save_preferences(
				principal, _required(body, "subject_ref"), _required(body, "consent_ref"),
				_nested(body, "preferences", {
					"subject_ref", "consent_ref", "preferences", "expected_version",
				}),
				_bounded_api_int(body["expected_version"], "expected_version", 1, 2**31 - 1)
				if "expected_version" in body else None,
			), HTTPStatus.OK
		if parts == ["dismiss"] and method == "POST":
			return intelligence.feedback(
				principal, _required(body, "subject_ref"), _required(body, "consent_ref"),
				{"recommendation_id": _required(body, "recommendation_id")}, dismissed=True,
			), HTTPStatus.CREATED
		if parts == ["explain"] and method == "POST":
			return intelligence.explain(
				principal, _required(body, "recommendation_id"), _required(body, "subject_ref"),
			), HTTPStatus.OK
		if parts == ["status"] and method == "GET":
			return intelligence.status(principal), HTTPStatus.OK
		if len(parts) == 1 and method == "GET":
			return intelligence.get(
				principal, parts[0], _value(query, "subject_ref") or "",
			), HTTPStatus.OK
		if len(parts) == 2 and parts[1] == "explain" and method == "GET":
			return intelligence.explain(
				principal, parts[0], _value(query, "subject_ref") or "",
			), HTTPStatus.OK
		if len(parts) == 2 and parts[1] == "feedback" and method == "POST":
			feedback_data = _nested(body, "feedback", {"feedback", "subject_ref", "consent_ref"})
			feedback_data["recommendation_id"] = parts[0]
			return intelligence.feedback(
				principal, _required(body, "subject_ref"), _required(body, "consent_ref"),
				feedback_data,
			), HTTPStatus.CREATED
		raise ValueError("Unsupported recommendation intelligence API operation")

	if parts[0] == "evaluation":
		if parts == ["evaluation", "goals"] and method == "POST":
			if outcomes is None:
				raise RuntimeError("Recommendation wellbeing-goal service is not configured")
			return outcomes.create_goal(principal, body), HTTPStatus.CREATED
		if parts == ["evaluation", "goals"] and method == "GET":
			if outcomes is None:
				raise RuntimeError("Recommendation wellbeing-goal service is not configured")
			return outcomes.goal_progress(
				principal, _value(query, "subject_ref") or "",
				_value(query, "consent_ref") or "",
			), HTTPStatus.OK
		if (
			len(parts) == 4 and parts[:2] == ["evaluation", "goals"]
			and parts[3] == "check-ins" and method == "POST"
		):
			if outcomes is None:
				raise RuntimeError("Recommendation wellbeing-goal service is not configured")
			return outcomes.record_goal_checkin(principal, parts[2], body), HTTPStatus.ACCEPTED
		if parts == ["evaluation", "outcomes"] and method == "POST":
			if outcomes is None:
				raise RuntimeError("Recommendation outcome analytics is not configured")
			return outcomes.record_outcome(principal, body), HTTPStatus.ACCEPTED
		if parts == ["evaluation", "outcomes", "report"] and method == "GET":
			if outcomes is None:
				raise RuntimeError("Recommendation outcome analytics is not configured")
			return outcomes.report(
				principal, _value(query, "protocol_ref") or "",
			), HTTPStatus.OK
		if parts == ["evaluation", "events"] and method == "POST":
			if evaluation is None:
				raise RuntimeError("Recommendation evaluation analytics is not configured")
			return evaluation.record_event(principal, body), HTTPStatus.ACCEPTED
		if parts == ["evaluation", "report"] and method == "GET":
			if evaluation is None:
				raise RuntimeError("Recommendation evaluation analytics is not configured")
			return evaluation.report(
				principal, since=_value(query, "since"), until=_value(query, "until"),
			), HTTPStatus.OK
		if parts == ["evaluation", "feedback-report"] and method == "GET":
			if evaluation is None:
				raise RuntimeError("Recommendation evaluation analytics is not configured")
			return evaluation.feedback_report(
				principal, since=_value(query, "since"), until=_value(query, "until"),
			), HTTPStatus.OK
		if parts == ["evaluation", "operations"] and method == "GET":
			if request_metrics is None:
				raise RuntimeError("Recommendation request metrics are not configured")
			return request_metrics.report(principal), HTTPStatus.OK
		raise ValueError("Unsupported recommendation evaluation API operation")

	if parts[0] == "content":
		if len(parts) == 2 and parts[1] == "outdated" and method == "GET":
			return {"items": content.outdated(
				principal, tenant, _value(query, "review_before") or "",
				_int_value(_value(query, "limit"), 100),
			)}, HTTPStatus.OK
		if len(parts) == 1 and method == "POST":
			return content.create(principal, tenant, _nested(body, "content", {"content"})), HTTPStatus.CREATED
		if len(parts) == 1 and method == "GET":
			items = content.search(
				principal, tenant, query=_value(query, "q", "") or "",
				category=_value(query, "category"), format=_value(query, "format"),
				language=_value(query, "language"), age_group=_value(query, "age_group"),
				geography=_value(query, "geography"), tag=_value(query, "tag"),
				limit=_int_value(_value(query, "limit"), 100),
			)
			return {"items": items}, HTTPStatus.OK
		if len(parts) == 2 and parts[1] == "categories" and method == "GET":
			return {"categories": sorted(content._CONTENT_CATEGORIES)}, HTTPStatus.OK
		if len(parts) == 3 and parts[1] == "categories" and method == "GET":
			return {"items": content.browse_category(
				principal, tenant, parts[2], _int_value(_value(query, "limit"), 100),
			)}, HTTPStatus.OK
		if len(parts) >= 2:
			content_id = parts[1]
			if len(parts) == 2 and method == "GET":
				return content.get(principal, tenant, content_id), HTTPStatus.OK
			if len(parts) == 2 and method == "PUT":
				return content.update(
					principal, tenant, content_id, _nested(body, "content", {"content", "expected_version"}),
					_bounded_api_int(_required(body, "expected_version"), "expected_version", 1, 2**31 - 1),
				), HTTPStatus.OK
			if len(parts) == 3 and parts[2] == "related" and method == "GET":
				return {"items": content.related(
					principal, tenant, content_id, _int_value(_value(query, "limit"), 20),
				)}, HTTPStatus.OK
			if len(parts) == 3 and parts[2] == "availability" and method == "GET":
				return content.availability(principal, tenant, content_id), HTTPStatus.OK
			if len(parts) == 3 and parts[2] == "status" and method == "POST":
				return content.set_status(
					principal, tenant, content_id, _required(body, "status"),
					_int_value(str(_required(body, "expected_version")), 0),
				), HTTPStatus.OK
			if len(parts) == 3 and parts[2] == "availability" and method == "POST":
				return content.set_availability(
					principal, tenant, content_id, _required(body, "availability_status"),
					_int_value(str(_required(body, "expected_version")), 0),
				), HTTPStatus.OK
			if len(parts) == 3 and parts[2] == "source-verification" and method == "POST":
				return content.set_source_verification(
					principal, tenant, content_id, _required(body, "status"),
					_required(body, "verification_ref"), _required(body, "checked_at"),
					_bounded_api_int(_required(body, "expected_version"), "expected_version", 1, 2**31 - 1),
				), HTTPStatus.OK
			if len(parts) == 3 and parts[2] == "rights" and method == "POST":
				return content.set_rights(
					principal, tenant, content_id, _required(body, "permissions"),
					_required(body, "review_ref"), _required(body, "reviewed_at"),
					_bounded_api_int(_required(body, "expected_version"), "expected_version", 1, 2**31 - 1),
				), HTTPStatus.OK
		raise ValueError("Unsupported content API operation")

	if parts == ["resources"] and method == "GET":
		if resources is None:
			authorize_tenant(principal, tenant, RESOURCE_READ_SCOPE)
			return {
				"status": "unavailable", "reason": "not_configured", "items": [],
			}, HTTPStatus.SERVICE_UNAVAILABLE
		return resources.search(
			principal, tenant,
			language=_value(query, "language") or "",
			locale=_value(query, "locale"),
			jurisdiction=_value(query, "jurisdiction") or "",
			region=_value(query, "region") or "",
			category=_value(query, "category"),
			cultural_context=_value(query, "cultural_context"),
		), HTTPStatus.OK

	if parts[0] == "coping":
		if len(parts) == 2 and parts[1] == "tools" and method == "GET":
			return {"tool_types": coping.available_tools(principal, tenant)}, HTTPStatus.OK
		if len(parts) == 2 and parts[1] == "journal":
			if method == "POST":
				return coping.create_journal_entry(
					principal, tenant, _required(body, "subject_ref"),
					_required(body, "consent_ref"), _nested(body, "entry", {"subject_ref", "consent_ref", "entry"}),
				), HTTPStatus.CREATED
			if method == "GET":
				return {"entries": coping.journal_history(
					principal, tenant, _value(query, "subject_ref") or "",
					_value(query, "consent_ref") or "", _private_history_limit(_value(query, "limit")),
				)}, HTTPStatus.OK
		if len(parts) == 3 and parts[1] == "journal" and parts[2] == "prompts":
			if method == "GET":
				return {"prompts": coping.list_journal_prompts(
					principal, tenant, _value(query, "subject_ref") or "",
					_value(query, "consent_ref") or "", _private_history_limit(_value(query, "limit")),
				)}, HTTPStatus.OK
			if method == "POST":
				return coping.create_journal_prompt(
					principal, tenant, _required(body, "subject_ref"), _required(body, "consent_ref"),
					_required(body, "prompt"), body.get("category", "reflection"),
				), HTTPStatus.CREATED
		if len(parts) == 3 and parts[1] == "journal":
			return _private_record_action(
				method, principal, tenant, coping, body, query, "journal_entry", parts[2],
			)
		if len(parts) == 2 and parts[1] == "gratitude":
			if method == "POST":
				return coping.create_gratitude_entry(
					principal, tenant, _required(body, "subject_ref"),
					_required(body, "consent_ref"), _nested(body, "entry", {"subject_ref", "consent_ref", "entry"}),
				), HTTPStatus.CREATED
			if method == "GET":
				return {"entries": coping.gratitude_history(
					principal, tenant, _value(query, "subject_ref") or "",
					_value(query, "consent_ref") or "", _private_history_limit(_value(query, "limit")),
				)}, HTTPStatus.OK
		if len(parts) == 3 and parts[1] == "gratitude" and parts[2] == "prompts":
			if method == "GET":
				return {"prompts": coping.list_gratitude_prompts(
					principal, tenant, _value(query, "subject_ref") or "",
					_value(query, "consent_ref") or "", _private_history_limit(_value(query, "limit")),
				)}, HTTPStatus.OK
			if method == "POST":
				return coping.create_gratitude_prompt(
					principal, tenant, _required(body, "subject_ref"), _required(body, "consent_ref"),
					_required(body, "prompt"),
				), HTTPStatus.CREATED
		if len(parts) == 3 and parts[1] == "gratitude" and parts[2] == "goals" and method == "POST":
			return coping.set_gratitude_goal(
				principal, tenant, _required(body, "subject_ref"), _required(body, "consent_ref"),
				_required(body, "goal"), body.get("reminder_local_time"),
			), HTTPStatus.CREATED
		if len(parts) == 3 and parts[1] == "breathing" and parts[2] == "sessions" and method == "POST":
			return coping.start_breathing_session(
				principal, tenant, _required(body, "subject_ref"), _required(body, "consent_ref"),
				_nested(body, "configuration", {"subject_ref", "consent_ref", "configuration"}),
			), HTTPStatus.CREATED
		if len(parts) == 5 and parts[1:3] == ["breathing", "sessions"] and parts[4] == "complete" and method == "POST":
			return coping.complete_breathing_session(
				principal, tenant, _required(body, "subject_ref"), _required(body, "consent_ref"),
				parts[3], body.get("feedback"),
			), HTTPStatus.OK
		if len(parts) == 2 and parts[1] == "habits":
			if method == "POST":
				return coping.create_habit(
					principal, tenant, _required(body, "subject_ref"),
					_required(body, "consent_ref"), _nested(body, "habit", {"subject_ref", "consent_ref", "habit"}),
				), HTTPStatus.CREATED
			if method == "GET":
				return {"habits": coping.habit_history(
					principal, tenant, _value(query, "subject_ref") or "",
					_value(query, "consent_ref") or "", _private_history_limit(_value(query, "limit")),
				)}, HTTPStatus.OK
		if len(parts) == 3 and parts[1] == "habits" and parts[2] == "completions" and method == "POST":
			raise ValueError("Habit completions path requires /habits/{habit_id}/completions")
		if len(parts) == 4 and parts[1] == "habits" and parts[3] == "completions" and method == "POST":
			return coping.complete_habit(
				principal, tenant, _required(body, "subject_ref"), _required(body, "consent_ref"),
				parts[2], _required(body, "completed_on"),
			), HTTPStatus.OK
		if len(parts) == 3 and parts[1] == "habits":
			if method == "PUT":
				return coping.update_habit(
					principal, tenant, _required(body, "subject_ref"), _required(body, "consent_ref"),
					parts[2], _nested(body, "habit", {"subject_ref", "consent_ref", "expected_version", "habit"}),
					_bounded_api_int(_required(body, "expected_version"), "expected_version", 1, 2**31 - 1),
				), HTTPStatus.OK
			if method == "DELETE":
				return {"deleted": coping.delete_private_record(
					principal, tenant, _value(query, "subject_ref") or "",
					_value(query, "consent_ref") or "", "habit", parts[2],
				)}, HTTPStatus.OK
		raise ValueError("Unsupported coping-tools API operation")

	if parts[0] == "professionals":
		if len(parts) == 1 and method == "POST":
			return professionals.add_professional(principal, tenant, body), HTTPStatus.CREATED
		if len(parts) == 1 and method == "GET":
			return {"professionals": professionals.search_professionals(
				principal, tenant, category=_value(query, "category"),
				specialisation=_value(query, "specialisation"), language=_value(query, "language"),
				geography=_value(query, "geography"), service_mode=_value(query, "service_mode"),
				limit=_int_value(_value(query, "limit"), 100),
			)}, HTTPStatus.OK
		if len(parts) == 2 and parts[1] == "matching" and method == "POST":
			return {"matches": professionals.match(
				principal, tenant, needs=_tuple_field(body, "needs"),
				consent_ref=_required(body, "consent_ref"),
				subject_ref=_required(body, "subject_ref"),
				language=body.get("language"), geography=body.get("geography"),
				service_mode=body.get("service_mode"),
				limit=_bounded_api_int(body.get("limit", 10), "limit", 1, 100),
			)}, HTTPStatus.OK
		if len(parts) == 3 and parts[2] == "verification" and method == "GET":
			return professionals.verification_status(principal, tenant, parts[1]), HTTPStatus.OK
		raise ValueError("Unsupported professional-help API operation")

	if parts[0] == "preparations":
		if len(parts) == 1 and method == "POST":
			return professionals.create_preparation(
				principal, tenant, _required(body, "subject_ref"),
				_required(body, "consent_ref"), _nested(
					body, "preparation", {"subject_ref", "consent_ref", "preparation"},
				),
			), HTTPStatus.CREATED
		if len(parts) == 2 and method == "GET":
			return professionals.get_preparation(
				principal, tenant, _value(query, "subject_ref") or "",
				_value(query, "consent_ref") or "", parts[1],
			), HTTPStatus.OK
		if len(parts) == 3 and parts[2] == "share" and method == "POST":
			return professionals.prepare_share(
				principal, tenant, _required(body, "subject_ref"), _required(body, "consent_ref"),
				_required(body, "share_consent_ref"), parts[1],
				_tuple_field(body, "selected_fields"),
			), HTTPStatus.OK
		raise ValueError("Unsupported therapist-preparation API operation")

	if parts[0] == "referrals":
		if len(parts) == 1 and method == "POST":
			return professionals.create_referral(
				principal, tenant, _required(body, "subject_ref"), _required(body, "consent_ref"),
				_required(body, "destination_ref"), _required(body, "reason_code"),
			), HTTPStatus.CREATED
		if len(parts) == 3 and parts[2] == "status" and method == "POST":
			return professionals.update_referral_status(
				principal, tenant, _required(body, "subject_ref"), _required(body, "consent_ref"),
				parts[1], _required(body, "status"),
				_bounded_api_int(_required(body, "expected_version"), "expected_version", 1, 2**31 - 1),
				body.get("confirmation_ref"),
			), HTTPStatus.OK
		raise ValueError("Unsupported referral API operation")

	if parts[0] == "bookings":
		if len(parts) == 2 and parts[1] == "availability" and method == "GET":
			return {"availability": professionals.booking_availability(
				principal, tenant, _value(query, "professional_ref") or "",
			)}, HTTPStatus.OK
		if len(parts) == 1 and method == "POST":
			return professionals.request_booking(
				principal, tenant, _required(body, "professional_ref"),
				_required(body, "subject_ref"), _required(body, "consent_ref"),
				_required(body, "slot_ref"),
			), HTTPStatus.OK
		if len(parts) == 2 and method == "GET":
			return professionals.booking_status(principal, tenant, parts[1]), HTTPStatus.OK
		if len(parts) == 2 and method == "DELETE":
			return professionals.cancel_booking(principal, tenant, parts[1]), HTTPStatus.OK
		raise ValueError("Unsupported booking API operation")

	if parts[0] == "escalations" and len(parts) == 1 and method == "POST":
		return professionals.escalate(
			principal, tenant, trigger_ref=_required(body, "trigger_ref"),
			category=_required(body, "category"), destination_ref=_required(body, "destination_ref"),
			user_ref=body.get("user_ref"), consent_ref=body.get("consent_ref"),
		), HTTPStatus.ACCEPTED

	if parts[0] == "groups":
		if len(parts) == 1 and method == "POST":
			return groups.create_group(principal, tenant, body), HTTPStatus.CREATED
		if len(parts) == 1 and method == "GET":
			return {"groups": groups.search(
				principal, tenant, query=_value(query, "q", "") or "",
				topic=_value(query, "topic"), language=_value(query, "language"),
				geography=_value(query, "geography"), age=_optional_int(query, "age"),
				group_format=_value(query, "format"), limit=_int_value(_value(query, "limit"), 100),
			)}, HTTPStatus.OK
		if len(parts) == 3 and parts[2] == "status" and method == "POST":
			return groups.set_group_status(
				principal, tenant, parts[1], _required(body, "status"),
				_bounded_api_int(_required(body, "expected_version"), "expected_version", 1, 2**31 - 1),
			), HTTPStatus.OK
		if len(parts) == 3 and parts[2] == "memberships" and method == "POST":
			return groups.request_membership(
				principal, tenant, _required(body, "subject_ref"), _required(body, "consent_ref"),
				parts[1], _bounded_api_int(_required(body, "age"), "age", 0, 120),
			), HTTPStatus.CREATED
		if len(parts) == 3 and parts[2] == "reports" and method == "POST":
			return groups.report_safety_concern(
				principal, tenant, _required(body, "subject_ref"), _required(body, "consent_ref"),
				parts[1], _required(body, "category"), _required(body, "event_ref"),
			), HTTPStatus.CREATED
		if len(parts) == 2 and method == "GET":
			return groups.get_group(
				principal, tenant, parts[1], age=_optional_int(query, "age"),
			), HTTPStatus.OK
		raise ValueError("Unsupported support-groups API operation")

	if parts[0] == "memberships" and len(parts) == 3 and parts[2] == "status" and method == "POST":
		return groups.transition_membership(
			principal, tenant, parts[1], _required(body, "status"),
			_bounded_api_int(_required(body, "expected_version"), "expected_version", 1, 2**31 - 1),
			subject_ref=body.get("subject_ref"), consent_ref=body.get("consent_ref"),
		), HTTPStatus.OK

	if parts[0] == "feedback" and len(parts) == 1 and method == "POST":
		feedback_data = _required(body, "feedback")
		if not isinstance(feedback_data, dict):
			raise ValueError("feedback must be an object")
		return feedback.submit(
			principal, tenant, _required(body, "consent_ref"),
			RecommendationFeedback.from_dict(feedback_data),
		), HTTPStatus.CREATED

	if parts[0] == "audit" and len(parts) == 1 and method == "GET":
		if audit is None:
			raise RuntimeError("Recommendation audit service is not configured")
		return {"events": audit.events(
			principal, tenant, _int_value(_value(query, "limit"), 100),
		)}, HTTPStatus.OK

	if parts[0] == "privacy" and len(parts) == 1 and method == "POST":
		if privacy is None:
			raise RuntimeError("Recommendation privacy service is not configured")
		result = privacy.erase_subject(principal, tenant, _required(body, "subject_ref"))
		status = (
			HTTPStatus.ACCEPTED
			if result.get("status") in {"pending", "running", "retry_required"}
			else HTTPStatus.OK
		)
		return result, status

	raise ValueError("Unsupported recommendation API operation")


def _private_record_action(
	method: str, principal: TenantPrincipal, tenant: str, service: CopingToolsService,
	body: dict[str, Any], query: dict[str, list[str]], record_type: str, record_id: str,
) -> tuple[dict[str, Any], HTTPStatus]:
	subject = body.get("subject_ref") if method == "PUT" else _value(query, "subject_ref")
	consent = body.get("consent_ref") if method == "PUT" else _value(query, "consent_ref")
	if method == "GET":
		return service.get_private_record(principal, tenant, subject or "", consent or "", record_type, record_id), HTTPStatus.OK
	if method == "PUT" and record_type == "journal_entry":
		return service.update_journal_entry(
			principal, tenant, subject or "", consent or "", record_id,
			_nested(body, "entry", {"subject_ref", "consent_ref", "expected_version", "entry"}),
			_bounded_api_int(_required(body, "expected_version"), "expected_version", 1, 2**31 - 1),
		), HTTPStatus.OK
	if method == "DELETE":
		return {"deleted": service.delete_private_record(
			principal, tenant, subject or "", record_type, record_id,
		)}, HTTPStatus.OK
	raise ValueError("Unsupported private-record API operation")


def _nested(data: dict[str, Any], key: str, expected: set[str]) -> dict[str, Any]:
	unknown = set(data).difference(expected)
	if unknown:
		raise ValueError(f"Unsupported request fields: {', '.join(sorted(unknown))}")
	value = _required(data, key)
	if not isinstance(value, dict):
		raise ValueError(f"{key} must be an object")
	return value


def _tuple_field(data: dict[str, Any], key: str) -> tuple[str, ...]:
	value = _required(data, key)
	if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
		raise ValueError(f"{key} must be an array of non-empty strings")
	return tuple(value)


def _optional_int(query: dict[str, list[str]], key: str) -> int | None:
	value = _value(query, key)
	return _int_value(value, 0) if value is not None else None


def _bounded_api_int(value: Any, field: str, minimum: int, maximum: int) -> int:
	if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
		raise ValueError(f"{field} must be an integer between {minimum} and {maximum}")
	return value


def _response(
	start_response: StartResponse, status: HTTPStatus, body: dict[str, Any],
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
	]
	if extra_headers:
		headers.extend(extra_headers)
	start_response(f"{status.value} {status.phrase}", headers)
	return [encoded]


def _unauthorized(start_response: StartResponse) -> list[bytes]:
	result = _response(start_response, HTTPStatus.UNAUTHORIZED, {
		"error": "unauthorized", "message": "Valid bearer credentials are required",
	}, [("WWW-Authenticate", "Bearer")])
	return result
