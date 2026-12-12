"""Server-side Python client for the PAMHA Recommendations HTTP API."""

from __future__ import annotations

import json
import logging
import math
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, TypedDict
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..timeouts import (
	current_request_deadline,
	current_request_time,
	remaining_timeout,
)

_LOGGER = logging.getLogger(__name__)
_RETRYABLE_STATUSES = frozenset({429, 502, 503, 504})


def _url_origin(url: str) -> tuple[str, str, int] | None:
	try:
		parts = urlsplit(url)
		if parts.scheme not in {"https", "http"} or not parts.hostname:
			return None
		port = parts.port or (443 if parts.scheme == "https" else 80)
		if parts.username is not None or parts.password is not None:
			return None
		return parts.scheme, parts.hostname.casefold(), port
	except ValueError:
		return None


def _is_timeout_error(error: BaseException) -> bool:
	if isinstance(error, TimeoutError):
		return True
	reason = getattr(error, "reason", None)
	return isinstance(reason, TimeoutError)


class _SameOriginRedirectHandler(HTTPRedirectHandler):
	def __init__(self, base_url: str):
		super().__init__()
		self._origin = _url_origin(base_url)

	def redirect_request(self, request, fp, code, message, headers, new_url):
		if self._origin is None or _url_origin(new_url) != self._origin:
			raise HTTPError(
				new_url, code, "Cross-origin redirect refused", headers, fp,
			)
		return super().redirect_request(request, fp, code, message, headers, new_url)


ContextFactKey = Literal[
	"need", "interest", "goal", "language", "geography", "age",
	"age_group", "format", "focus_pillar",
]


class _ContextFactRequired(TypedDict):
	fact_id: str
	key: ContextFactKey
	values: list[str]
	source_module: Literal["platform", "user", "pamha_insights", "pamha_score", "pamha_memory", "pamha_knowledge"]
	classification: Literal[
		"direct_report", "user_preference", "observed", "inferred", "professional_evidence",
	]
	source_ref: str
	observed_at: str
	consent_ref: str


class ContextFactPayload(_ContextFactRequired, total=False):
	purpose: str


class _RecommendationRequestRequired(TypedDict):
	subject_ref: str
	consent_ref: str


class RecommendationRequestPayload(_RecommendationRequestRequired, total=False):
	facts: list[ContextFactPayload]
	focus_pillars: list[Literal["REC-001", "REC-002", "REC-003", "REC-004"]]
	limit: int
	request_more: bool


class RecommendationRankingPayload(TypedDict, total=False):
	factor_match_score: float
	method: str
	reported_support_match_score: float | None
	matched_reported_support_factors: list[str]
	ordering_method: str
	configuration_version: str
	calibrated: bool


class RecommendationResultPayload(TypedDict, total=False):
	recommendation: dict[str, Any]
	resource_ref: str
	ranking: RecommendationRankingPayload
	priority_label: str
	explanation: dict[str, Any]
	limitations: list[str]
	eligibility: dict[str, Any]
	decision_id: str


class RecommendationGenerationResponse(TypedDict, total=False):
	decision_id: str
	status: str
	policy_version: str
	generated_at: str
	recommendations: list[RecommendationResultPayload]
	safety_directive: dict[str, Any]
	unavailable_context_sources: list[str]
	unavailable_pillars: list[str]
	skipped: list[dict[str, str]]
	refresh: bool


class RecommendationHistoryResponse(TypedDict):
	items: list[RecommendationResultPayload]


class RecommendationPreferencesResponse(TypedDict):
	preferences: dict[str, Any]
	record_version: int | None


@dataclass(frozen=True)
class RequestEvent:
	method: str
	path: str
	request_id: str
	status_code: int | None
	duration_ms: int


class PAMHAClientError(Exception):
	"""Base class for client-side transport and response errors."""


class PAMHAAPIError(PAMHAClientError):
	"""An unsuccessful HTTP response returned by PAMHA."""

	def __init__(
		self, status_code: int, code: str, message: str,
		request_id: str | None = None,
	):
		super().__init__(message)
		self.status_code = status_code
		self.code = code
		self.request_id = request_id


class PAMHAConnectionError(PAMHAClientError):
	"""A request could not be completed due to a transport failure."""


class PAMHARequestTimeoutError(PAMHAConnectionError, TimeoutError):
	"""A request exceeded its configured or inherited deadline."""


class PAMHAClient:
	"""Synchronous server-side API client.

	Privileged bearer tokens must stay in a trusted server environment. This client
	does not implement credential issuance or refresh; the host platform supplies
	and rotates credentials through its authentication integration.
	"""

	def __init__(
		self, base_url: str, token: str, *, timeout: float = 10.0,
		max_retries: int = 2, retry_backoff: float = 0.1,
		max_response_bytes: int = 2_097_152,
		allow_insecure_http: bool = False,
		event_hook: Callable[[RequestEvent], None] | None = None,
	):
		if not isinstance(base_url, str) or not base_url.strip():
			raise ValueError("base_url is required")
		parts = urlsplit(base_url.rstrip("/"))
		local_hosts = {"localhost", "127.0.0.1", "::1"}
		if (
			parts.scheme not in {"https", "http"}
			or not parts.netloc or parts.query or parts.fragment
			or parts.username is not None or parts.password is not None
			or (
				parts.scheme != "https"
				and not (allow_insecure_http and parts.hostname in local_hosts)
			)
		):
			raise ValueError("base_url must use HTTPS; insecure HTTP is allowed only for loopback development")
		if not isinstance(token, str) or not token.strip() or any(char.isspace() for char in token):
			raise ValueError("token must be a non-empty bearer token")
		if (
			isinstance(timeout, bool) or not isinstance(timeout, (int, float))
			or not math.isfinite(timeout) or timeout <= 0
		):
			raise ValueError("timeout must be positive")
		if not isinstance(max_retries, int) or isinstance(max_retries, bool) or not 0 <= max_retries <= 5:
			raise ValueError("max_retries must be between 0 and 5")
		if (
			not isinstance(max_response_bytes, int) or isinstance(max_response_bytes, bool)
			or max_response_bytes < 1
		):
			raise ValueError("max_response_bytes must be a positive integer")
		if (
			isinstance(retry_backoff, bool) or not isinstance(retry_backoff, (int, float))
			or not math.isfinite(retry_backoff) or retry_backoff < 0
		):
			raise ValueError("retry_backoff must be non-negative")
		if event_hook is not None and not callable(event_hook):
			raise ValueError("event_hook must be callable")
		self.base_url = base_url.rstrip("/")
		self._opener = build_opener(_SameOriginRedirectHandler(self.base_url))
		self.token = token
		self.timeout = float(timeout)
		self.max_retries = max_retries
		self.retry_backoff = float(retry_backoff)
		self.max_response_bytes = max_response_bytes
		self.event_hook = event_hook

	def generate(
		self, request: RecommendationRequestPayload,
	) -> RecommendationGenerationResponse:
		return self._request("POST", "/generate", {"request": dict(request)})

	def refresh(
		self, request: RecommendationRequestPayload,
	) -> RecommendationGenerationResponse:
		return self._request("POST", "/refresh", {"request": dict(request)})

	def get_recommendation(self, recommendation_id: str, subject_ref: str) -> dict[str, Any]:
		return self._request(
			"GET", f"/{quote(recommendation_id, safe='')}",
			query={"subject_ref": subject_ref},
		)

	def history(
		self, subject_ref: str, *, limit: int = 50,
	) -> RecommendationHistoryResponse:
		return self._request(
			"GET", "/history", query={"subject_ref": subject_ref, "limit": limit},
		)

	def explanation(self, recommendation_id: str, subject_ref: str) -> dict[str, Any]:
		return self._request(
			"GET", f"/{quote(recommendation_id, safe='')}/explain",
			query={"subject_ref": subject_ref},
		)

	def preferences(
		self, subject_ref: str, consent_ref: str,
	) -> RecommendationPreferencesResponse:
		return self._request(
			"GET", "/preferences",
			query={"subject_ref": subject_ref, "consent_ref": consent_ref},
		)

	def update_preferences(
		self, subject_ref: str, consent_ref: str,
		preferences: Mapping[str, Any], *, expected_version: int | None = None,
	) -> dict[str, Any]:
		payload: dict[str, Any] = {
			"subject_ref": subject_ref,
			"consent_ref": consent_ref,
			"preferences": dict(preferences),
		}
		if expected_version is not None:
			payload["expected_version"] = expected_version
		return self._request("POST", "/preferences", payload)

	def dismiss(
		self, recommendation_id: str, subject_ref: str, consent_ref: str,
	) -> dict[str, Any]:
		return self._request("POST", "/dismiss", {
			"recommendation_id": recommendation_id,
			"subject_ref": subject_ref,
			"consent_ref": consent_ref,
		})

	def save(
		self, recommendation_id: str, subject_ref: str, consent_ref: str,
	) -> dict[str, Any]:
		return self.feedback(
			recommendation_id, subject_ref, consent_ref,
			{"feedback_type": "saved", "engagement_status": "saved"},
		)

	def activity(
		self, recommendation_id: str, subject_ref: str, consent_ref: str,
		activity_type: str,
	) -> dict[str, Any]:
		if activity_type not in {"viewed", "started", "completed"}:
			raise ValueError("activity_type must be viewed, started, or completed")
		return self.feedback(
			recommendation_id, subject_ref, consent_ref,
			{
				"feedback_type": activity_type,
				"engagement_status": {
					"viewed": "not_started",
					"started": "started",
					"completed": "completed",
			}[activity_type],
			"user_reported_usefulness": None,
			"user_reported_experience": None,
			},
		)

	def feedback(
		self, recommendation_id: str, subject_ref: str, consent_ref: str,
		feedback: Mapping[str, Any],
	) -> dict[str, Any]:
		return self._request(
			"POST", f"/{quote(recommendation_id, safe='')}/feedback", {
				"subject_ref": subject_ref,
				"consent_ref": consent_ref,
				"feedback": {
					"engagement_status": None,
					"user_reported_usefulness": None,
					"user_reported_experience": None,
					**dict(feedback),
				},
			},
		)

	def reset_history(self, subject_ref: str, consent_ref: str) -> dict[str, Any]:
		return self._request("POST", "/history/reset", {
			"subject_ref": subject_ref, "consent_ref": consent_ref,
		})

	def erase_subject(self, subject_ref: str) -> dict[str, Any]:
		return self._request("POST", "/privacy", {"subject_ref": subject_ref})

	def status(self) -> dict[str, Any]:
		return self._request("GET", "/status")

	def evaluation_event(self, event: Mapping[str, Any]) -> dict[str, Any]:
		return self._request("POST", "/evaluation/events", dict(event))

	def evaluation_report(
		self, *, since: str | None = None, until: str | None = None,
	) -> dict[str, Any]:
		query = {key: value for key, value in (("since", since), ("until", until)) if value is not None}
		return self._request("GET", "/evaluation/report", query=query)

	def operations_report(self) -> dict[str, Any]:
		return self._request("GET", "/evaluation/operations")

	def health(self) -> dict[str, Any]:
		return self._request("GET", "/health", recommendations_prefix=False)

	def _request(
		self, method: str, path: str, payload: Mapping[str, Any] | None = None,
		*, query: Mapping[str, str | int] | None = None,
		recommendations_prefix: bool = True,
	) -> dict[str, Any]:
		prefix = "/v1/recommendations" if recommendations_prefix else "/v1"
		url = f"{self.base_url}{prefix}{path}"
		if query:
			url = f"{url}?{urlencode(query)}"
		request_id = uuid.uuid4().hex
		body = json.dumps(payload, allow_nan=False).encode("utf-8") if payload is not None else None
		request = Request(url, data=body, method=method, headers={
			"Accept": "application/json",
			"Authorization": f"Bearer {self.token}",
			"X-Request-ID": request_id,
			**({"Content-Type": "application/json"} if body is not None else {}),
		})
		started = current_request_time()
		deadline = started + self.timeout
		inherited_deadline = current_request_deadline()
		if inherited_deadline is not None:
			deadline = min(deadline, inherited_deadline)
		status_code: int | None = None
		try:
			for attempt in range(self.max_retries + 1):
				try:
					attempt_timeout = remaining_timeout(
						self.timeout, deadline=deadline,
					)
				except TimeoutError as error:
					raise PAMHARequestTimeoutError(
						"PAMHA request exceeded its deadline",
					) from error
				try:
					with self._opener.open(request, timeout=attempt_timeout) as response:
						status_code = response.status
						response_body = response.read(self.max_response_bytes + 1)
					if current_request_time() >= deadline:
						raise PAMHARequestTimeoutError(
							"PAMHA request exceeded its deadline",
						)
					if len(response_body) > self.max_response_bytes:
						raise PAMHAClientError("PAMHA response exceeds the configured size limit")
					return self._parse_success(response_body, status_code)
				except HTTPError as error:
					status_code = error.code
					error_body = error.read(self.max_response_bytes + 1)
					if current_request_time() >= deadline:
						raise PAMHARequestTimeoutError(
							"PAMHA request exceeded its deadline",
						) from error
					response_request_id = error.headers.get("X-Request-ID") if error.headers else None
					if len(error_body) > self.max_response_bytes:
						raise PAMHAAPIError(
							status_code=error.code,
							code="response_too_large",
							message="PAMHA error response exceeds the configured size limit",
							request_id=response_request_id,
						) from error
					if method == "GET" and error.code in _RETRYABLE_STATUSES and attempt < self.max_retries:
						self._wait(attempt, deadline)
						continue
					raise self._api_error(
						error.code, error_body, response_request_id,
					) from error
				except (URLError, TimeoutError, OSError) as error:
					if _is_timeout_error(error) or current_request_time() >= deadline:
						raise PAMHARequestTimeoutError(
							"PAMHA request exceeded its deadline",
						) from error
					if method == "GET" and attempt < self.max_retries:
						self._wait(attempt, deadline)
						continue
					raise PAMHAConnectionError(
						"PAMHA request could not be completed",
					) from error
			raise PAMHAConnectionError("PAMHA request could not be completed")
		finally:
			self._emit_event(RequestEvent(
				method=method,
				path=f"{prefix}{path}",
				request_id=request_id,
				status_code=status_code,
				duration_ms=max(0, int((current_request_time() - started) * 1000)),
			))

	def _wait(self, attempt: int, deadline: float) -> None:
		try:
			remaining = remaining_timeout(self.timeout, deadline=deadline)
		except TimeoutError as error:
			raise PAMHARequestTimeoutError(
				"PAMHA request exceeded its deadline",
			) from error
		time.sleep(min(self.retry_backoff * (2 ** attempt), 1.0, remaining))
		if current_request_time() >= deadline:
			raise PAMHARequestTimeoutError("PAMHA request exceeded its deadline")

	@staticmethod
	def _parse_success(body: bytes, status_code: int) -> dict[str, Any]:
		try:
			result = json.loads(body)
		except (UnicodeDecodeError, json.JSONDecodeError) as error:
			raise PAMHAClientError("PAMHA returned an invalid JSON response") from error
		if not isinstance(result, dict):
			raise PAMHAClientError("PAMHA returned a non-object JSON response")
		if status_code >= 400:
			raise PAMHAClientError("PAMHA returned an unsuccessful response")
		return result

	@staticmethod
	def _api_error(
		status_code: int, body: bytes, request_id: str | None,
	) -> PAMHAAPIError:
		try:
			payload = json.loads(body)
		except (UnicodeDecodeError, json.JSONDecodeError):
			payload = {}
		if not isinstance(payload, dict):
			payload = {}
		code = payload.get("error")
		message = payload.get("message")
		return PAMHAAPIError(
			status_code=status_code,
			code=code if isinstance(code, str) else "http_error",
			message=message if isinstance(message, str) else f"PAMHA returned HTTP {status_code}",
			request_id=request_id,
		)

	def _emit_event(self, event: RequestEvent) -> None:
		if self.event_hook is None:
			return
		try:
			self.event_hook(event)
		except Exception:
			_LOGGER.exception("PAMHA SDK event hook failed")
