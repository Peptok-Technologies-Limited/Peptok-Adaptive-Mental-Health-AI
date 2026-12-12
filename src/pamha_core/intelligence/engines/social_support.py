from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from ...consent import ConsentVerificationUnavailable
from ...integration import TenantPrincipal
from ...recommendations.services import GROUP_READ_SCOPE, SupportGroupsService
from ..api import EngineOperation, EngineUnavailableError
from ..contracts import (
	EngineConsentVerifier,
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
)

_OPAQUE_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
SOCIAL_SUPPORT_PURPOSE = "social_support_resource_discovery"
SOCIAL_SUPPORT_ENGINE_ID = "social_support"
SOCIAL_SUPPORT_OPERATION_PATH = "/v1/engines/social_support/matches"
_SUPPORT_TYPES = frozenset({
	"emotional", "instrumental", "informational", "appraisal",
})
_SUPPORT_PREFERENCES = frozenset({"listening_without_advice"})
_MEMORY_CONTEXT_KEYS = {
	"social_support.topic": "topic",
	"social_support.language": "language",
	"social_support.geography": "geography",
	"social_support.group_format": "group_format",
	"social_support.support_preference": "support_preference",
}
_MEMORY_EVIDENCE_CLASSES = frozenset({"direct_report", "user_preference"})
_SUPPORT_THEORY = {
	"emotional": {
		"purpose": "empathy, listening, care, acceptance, and encouragement",
		"guidance": "acknowledge and listen before offering advice",
	},
	"instrumental": {
		"purpose": "practical assistance and tangible help",
		"guidance": "identify feasible, person-chosen practical next steps",
	},
	"informational": {
		"purpose": "knowledge, guidance, education, and relevant resources",
		"guidance": "offer relevant information without presenting it as diagnosis",
	},
	"appraisal": {
		"purpose": "constructive reflection, feedback, affirmation, and perspective",
		"guidance": "support the person's own reflection and agency",
	},
}


@dataclass(frozen=True)
class SocialSupportRequest:
	support_type: str | None = None
	support_preference: str | None = None
	topic: str | None = None
	language: str | None = None
	geography: str | None = None
	age: int | None = None
	group_format: str | None = None
	use_saved_context: bool = False
	limit: int = 20

	def __post_init__(self) -> None:
		if self.support_type is not None and (
			not isinstance(self.support_type, str) or self.support_type not in _SUPPORT_TYPES
		):
			raise ValueError("support_type must be emotional, instrumental, informational, or appraisal")
		if (
			self.support_preference is not None
			and (
				not isinstance(self.support_preference, str)
				or self.support_preference not in _SUPPORT_PREFERENCES
			)
		):
			raise ValueError("support_preference is unsupported")
		if self.support_preference is not None and self.support_type is None:
			raise ValueError("support_type is required when support_preference is supplied")
		for field in ("topic", "language", "geography"):
			value = getattr(self, field)
			if value is not None and (
				not isinstance(value, str) or not _OPAQUE_REFERENCE.fullmatch(value)
			):
				raise ValueError(f"{field} must be an opaque code when supplied")
		if self.age is not None and (
			not isinstance(self.age, int) or isinstance(self.age, bool) or not 0 <= self.age <= 120
		):
			raise ValueError("age must be an integer between 0 and 120")
		if self.group_format is not None and (
			not isinstance(self.group_format, str)
			or self.group_format not in {"online", "in_person", "hybrid"}
		):
			raise ValueError("group_format is unsupported")
		if not isinstance(self.use_saved_context, bool):
			raise ValueError("use_saved_context must be a boolean")
		if (
			not isinstance(self.limit, int)
			or isinstance(self.limit, bool)
			or not 1 <= self.limit <= 50
		):
			raise ValueError("limit must be an integer between 1 and 50")


@dataclass(frozen=True)
class SocialSupportContext:
	"""Minimized structured context; values are codes, never free-text narratives."""

	topic: str | None = None
	language: str | None = None
	geography: str | None = None
	group_format: str | None = None
	support_preference: str | None = None

	def __post_init__(self) -> None:
		for field in ("topic", "language", "geography"):
			value = getattr(self, field)
			if value is not None and (
				not isinstance(value, str) or not _OPAQUE_REFERENCE.fullmatch(value)
			):
				raise ValueError(f"{field} must be an opaque code when supplied")
		if self.group_format is not None and self.group_format not in {
			"online", "in_person", "hybrid",
		}:
			raise ValueError("group_format is unsupported")
		if self.support_preference is not None and (
			self.support_preference not in _SUPPORT_PREFERENCES
		):
			raise ValueError("support_preference is unsupported")


class SocialSupportContextProvider(Protocol):
	def load_context(self, context: EngineRequestContext) -> SocialSupportContext: ...


class StateModelSocialSupportContextProvider:
	"""Reads only current, directly reported or user-preference state codes."""

	def __init__(self, state_model: Any) -> None:
		if not callable(getattr(state_model, "snapshot", None)):
			raise ValueError("state_model must provide snapshot")
		self.state_model = state_model

	def load_context(self, context: EngineRequestContext) -> SocialSupportContext:
		if context.subject_ref is None or context.consent_ref is None:
			raise PermissionError("Subject consent is required to read saved context")
		snapshot = self.state_model.snapshot(
			context.principal,
			context.tenant_id,
			context.subject_ref,
			context.consent_ref,
			limit=5000,
		)
		observations = getattr(snapshot, "current", None)
		if not isinstance(observations, tuple):
			raise TypeError("State Model returned an invalid snapshot")
		if getattr(snapshot, "truncated", False):
			raise EngineUnavailableError("State Model context snapshot is truncated")

		selected: dict[str, tuple[tuple[Any, ...], str]] = {}
		for observation in observations:
			field = _MEMORY_CONTEXT_KEYS.get(getattr(observation, "key", None))
			evidence = getattr(getattr(observation, "evidence_class", None), "value", None)
			if field is None or evidence not in _MEMORY_EVIDENCE_CLASSES:
				continue
			value = _validate_memory_value(field, getattr(observation, "value_code", None))
			priority = (
				getattr(observation, "observed_at", None),
				evidence == "user_preference",
				getattr(observation, "recorded_at", None),
			)
			current = selected.get(field)
			if current is None or priority > current[0]:
				selected[field] = (priority, value)
		return SocialSupportContext(**{
			field: value for field, (_, value) in selected.items()
		})


class SupportGroupCatalog(Protocol):
	def search(
		self, principal: TenantPrincipal, tenant_id: str, *, topic: str | None = None,
		language: str | None = None, geography: str | None = None,
		age: int | None = None, group_format: str | None = None, limit: int = 100,
	) -> tuple[dict[str, Any], ...]: ...


class SocialSupportEngine:
	"""Matches explicit support needs to eligible, configured support resources."""

	def __init__(
		self,
		catalog: SupportGroupCatalog | SupportGroupsService | None,
		consent_verifier: EngineConsentVerifier | None,
		context_provider: SocialSupportContextProvider | None = None,
	) -> None:
		self.catalog = catalog
		self.consent_verifier = consent_verifier
		self.context_provider = context_provider

	def discover(
		self, context: EngineRequestContext, request: SocialSupportRequest,
	) -> EngineResponse:
		if not isinstance(context, EngineRequestContext):
			raise TypeError("context must be an EngineRequestContext")
		if not isinstance(request, SocialSupportRequest):
			raise TypeError("request must be a SocialSupportRequest")
		if context.purpose != SOCIAL_SUPPORT_PURPOSE:
			return self._withheld(context, "Support discovery requires its purpose-specific consent.")
		if context.subject_ref is None or context.consent_ref is None:
			return self._withheld(context, "Subject consent is required for support discovery.")
		if self.consent_verifier is None:
			return self._unavailable(context, "No trusted consent verifier is configured.")
		try:
			authorize_engine_context(context, GROUP_READ_SCOPE, self.consent_verifier)
		except PermissionError:
			return self._withheld(context, "Support discovery authorization was not satisfied.")
		except ConsentVerificationUnavailable:
			return self._unavailable(context, "Support discovery authorization could not be verified.")
		if self.catalog is None:
			return self._unavailable(context, "No support-resource catalog is configured.")
		if request.support_type is None:
			return self._unavailable(
				context,
				"An explicit support_type is required; support needs are not inferred from free text.",
			)
		memory_context = SocialSupportContext()
		if request.use_saved_context:
			if self.context_provider is None:
				return self._unavailable(
					context, "Saved context was requested but no State Model adapter is configured.",
				)
			try:
				memory_context = self.context_provider.load_context(context)
				if not isinstance(memory_context, SocialSupportContext):
					raise TypeError("Context provider returned an unsupported value")
			except PermissionError:
				return self._withheld(
					context,
					"Saved context requires separate State Model read authorization and consent.",
				)
			except ConsentVerificationUnavailable:
				return self._unavailable(context, "Saved-context consent could not be verified.")
			except (EngineUnavailableError, ConnectionError, OSError, TimeoutError, TypeError, ValueError):
				return self._unavailable(context, "Saved context could not be read safely.")
		return self._search_eligible(context, request, memory_context)

	def operations(self) -> tuple[EngineOperation, ...]:
		if self.consent_verifier is None:
			raise ValueError("Social support operations require a consent verifier")

		def handle(
			context: EngineRequestContext, data: Mapping[str, Any],
		) -> EngineResponse:
			return self.discover(context, _social_support_request(data))

		return (EngineOperation(
			path=SOCIAL_SUPPORT_OPERATION_PATH,
			engine_id=SOCIAL_SUPPORT_ENGINE_ID,
			required_scope=GROUP_READ_SCOPE,
			purpose=SOCIAL_SUPPORT_PURPOSE,
			handler=handle,
			consent_verifier=self.consent_verifier,
			request_data_schema={
				"type": "object",
				"properties": {
					"support_type": {
						"type": "string",
						"enum": sorted(_SUPPORT_TYPES),
					},
					"support_preference": {
						"type": "string",
						"enum": sorted(_SUPPORT_PREFERENCES),
					},
					"topic": {"type": "string"},
					"language": {"type": "string"},
					"geography": {"type": "string"},
					"age": {"type": "integer", "minimum": 0, "maximum": 120},
					"group_format": {
						"type": "string",
						"enum": ["online", "in_person", "hybrid"],
					},
					"use_saved_context": {
						"type": "boolean",
						"default": False,
						"description": (
							"Opt in to current State Model context; requires state:snapshot:read "
							"and separate longitudinal-state consent."
						),
					},
					"limit": {"type": "integer", "minimum": 1, "maximum": 50},
				},
				"required": ["support_type"],
				"additionalProperties": False,
			},
		),)

	def _search_eligible(
		self, context: EngineRequestContext, request: SocialSupportRequest,
		memory_context: SocialSupportContext,
	) -> EngineResponse:
		if self.catalog is None:
			return self._unavailable(context, "No support-resource catalog is configured.")
		if request.support_type is None:
			return self._unavailable(
				context,
				"An explicit support_type is required; support needs are not inferred from free text.",
			)
		effective, memory_fields_used = _merge_context(request, memory_context)
		try:
			records = self.catalog.search(
				context.principal,
				context.tenant_id,
				topic=effective.topic,
				language=effective.language,
				geography=effective.geography,
				age=effective.age,
				group_format=effective.group_format,
				limit=100,
			)
			if not isinstance(records, (tuple, list)):
				raise TypeError("Catalog returned an unsupported response")
			if len(records) > 100:
				raise ValueError("Catalog returned more resources than requested")
			matches = []
			for record in records:
				if not isinstance(record, dict):
					raise TypeError("Catalog returned an unsupported resource")
				reference = record.get("group_id")
				if not isinstance(reference, str):
					raise TypeError("Catalog returned an invalid resource reference")
				if not _OPAQUE_REFERENCE.fullmatch(reference):
					raise ValueError("Catalog returned an invalid resource reference")
				if not _candidate_matches(record, effective):
					continue
				if any(match["resource_ref"] == reference for match in matches):
					continue
				factors, topic_specificity = _matching_factors(record, effective)
				matches.append({
					"resource_ref": reference,
					"matching_factors": factors,
					"_topic_specificity": topic_specificity,
				})
		except (EngineUnavailableError, ConnectionError, OSError, TimeoutError, TypeError, ValueError):
			return self._unavailable(context, "The eligible-resource catalog could not be queried safely.")
		if not matches:
			return self._unavailable(
				context,
				"No eligible support options are configured for the requested support type and preference.",
			)
		matches.sort(key=lambda item: (
			-item["_topic_specificity"], item["resource_ref"],
		))
		matches = matches[:request.limit]
		for rank, match in enumerate(matches, start=1):
			match["rank"] = rank
			del match["_topic_specificity"]
		references = [match["resource_ref"] for match in matches]
		theory = _SUPPORT_THEORY[effective.support_type]
		if effective.support_preference == "listening_without_advice":
			guidance = "listen without advice unless the person explicitly asks for it"
		else:
			guidance = theory["guidance"]
		return EngineResponse(
			engine_id=SOCIAL_SUPPORT_ENGINE_ID,
			request_id=context.request_id,
			status=EngineResponseStatus.COMPLETED,
			result={
				"resource_kind": "support_group",
				"support_theory": {
					"framework": "social_support_theory",
					"support_type": effective.support_type,
					"purpose": theory["purpose"],
					"guidance": guidance,
				},
				"support_type": effective.support_type,
				"support_preference": effective.support_preference,
				"matching_algorithm": "structured_need_filter_then_topic_specificity_v1",
				"memory_context_fields_used": memory_fields_used,
				"matches": matches,
				"eligible_resource_refs": references,
			},
			limitations=(
				"Only eligible resources explicitly configured for the requested support type and preference are returned.",
				"Support needs are matched from structured data; free-text intent is not classified.",
				"Matching ranks structured fit only; it is not a probability, clinical judgment, or measured wellbeing outcome.",
				"Saved context is opt-in and limited to consented direct reports and user preferences; current request values take precedence.",
			),
		)

	@staticmethod
	def _withheld(context: EngineRequestContext, reason: str) -> EngineResponse:
		return EngineResponse(
			SOCIAL_SUPPORT_ENGINE_ID, context.request_id, EngineResponseStatus.WITHHELD, {},
			uncertainty=reason,
			limitations=("No resource references are returned without valid authorization.",),
		)

	@staticmethod
	def _unavailable(context: EngineRequestContext, reason: str) -> EngineResponse:
		return EngineResponse(
			SOCIAL_SUPPORT_ENGINE_ID, context.request_id, EngineResponseStatus.UNAVAILABLE, {},
			uncertainty=reason,
			limitations=("Resource eligibility could not be verified.",),
		)


def _social_support_request(data: Mapping[str, Any]) -> SocialSupportRequest:
	if not isinstance(data, Mapping):
		raise TypeError("data must be an object")
	allowed = {
		"support_type", "support_preference", "topic", "language", "geography",
		"age", "group_format", "use_saved_context", "limit",
	}
	if set(data).difference(allowed):
		raise ValueError("Social support data contains unsupported fields")
	return SocialSupportRequest(**dict(data))


def _validate_memory_value(field: str, value: Any) -> str:
	if not isinstance(value, str) or not _OPAQUE_REFERENCE.fullmatch(value):
		raise ValueError("State Model returned an invalid social-support context code")
	if field == "group_format" and value not in {"online", "in_person", "hybrid"}:
		raise ValueError("State Model returned an unsupported group format")
	if field == "support_preference" and value not in _SUPPORT_PREFERENCES:
		raise ValueError("State Model returned an unsupported support preference")
	return value


def _merge_context(
	request: SocialSupportRequest, memory: SocialSupportContext,
) -> tuple[SocialSupportRequest, list[str]]:
	fields = ("topic", "language", "geography", "group_format", "support_preference")
	values = {}
	memory_fields_used = []
	for field in fields:
		request_value = getattr(request, field)
		memory_value = getattr(memory, field)
		values[field] = request_value if request_value is not None else memory_value
		if request_value is None and memory_value is not None:
			memory_fields_used.append(field)
	return SocialSupportRequest(
		support_type=request.support_type,
		age=request.age,
		use_saved_context=request.use_saved_context,
		limit=request.limit,
		**values,
	), sorted(memory_fields_used)


def _candidate_matches(record: dict[str, Any], request: SocialSupportRequest) -> bool:
	support_types = _configured_values(record, "support_types", _SUPPORT_TYPES)
	if support_types is None or request.support_type not in support_types:
		return False
	if request.support_preference is not None:
		preferences = _configured_values(
			record, "support_preferences", _SUPPORT_PREFERENCES,
		)
		if preferences is None or request.support_preference not in preferences:
			return False
	if request.topic is not None and not _topic_match(record, request.topic):
		return False
	if request.language is not None:
		language = record.get("language")
		if not isinstance(language, str) or language.casefold() != request.language.casefold():
			return False
	if request.geography is not None:
		regions = record.get("geographic_coverage")
		if not isinstance(regions, (list, tuple)) or request.geography not in regions:
			return False
	if request.group_format is not None and record.get("format") != request.group_format:
		return False
	minimum_age = record.get("minimum_age")
	maximum_age = record.get("maximum_age")
	if (
		not isinstance(minimum_age, int) or isinstance(minimum_age, bool)
		or not isinstance(maximum_age, int) or isinstance(maximum_age, bool)
		or not 0 <= minimum_age <= maximum_age <= 120
	):
		raise ValueError("Catalog returned invalid age eligibility metadata")
	if request.age is not None:
		if minimum_age > request.age or maximum_age < request.age:
			return False
	elif minimum_age > 0 or maximum_age < 120:
		return False
	return True


def _topic_match(record: dict[str, Any], topic: str) -> bool:
	for field in ("topic", "category"):
		value = record.get(field)
		if isinstance(value, str) and topic.casefold() in value.casefold():
			return True
	return False


def _matching_factors(
	record: dict[str, Any], request: SocialSupportRequest,
) -> tuple[list[str], int]:
	factors = ["support_type"]
	if request.support_preference is not None:
		factors.append("support_preference")
	if request.topic is not None:
		values = []
		for field in ("topic", "category"):
			value = record.get(field)
			if isinstance(value, str):
				values.append(value.casefold())
		if any(value == request.topic.casefold() for value in values):
			factors.append("exact_topic")
			topic_specificity = 2
		else:
			factors.append("related_topic")
			topic_specificity = 1
	else:
		topic_specificity = 0
	if request.language is not None:
		factors.append("language")
	if request.geography is not None:
		factors.append("geographic_coverage")
	if request.age is not None:
		factors.append("age_eligible")
	if request.group_format is not None:
		factors.append("group_format")
	return factors, topic_specificity


def _configured_values(
	record: dict[str, Any], field: str, allowed: frozenset[str],
) -> frozenset[str] | None:
	values = record.get(field)
	if values is None:
		return None
	if (
		not isinstance(values, (list, tuple))
		or any(not isinstance(value, str) or value not in allowed for value in values)
		or len(values) != len(set(values))
	):
		raise ValueError(f"Catalog returned invalid {field} configuration")
	return frozenset(values)
