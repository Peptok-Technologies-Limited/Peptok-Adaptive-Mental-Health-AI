from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from ...integration import TenantPrincipal
from ...intelligence.contracts import EngineConsentVerifier as ConsentVerifier

DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION = "pamha.recommendations.personalization"
RECOMMENDATION_GENERATE_SCOPE = "recommendations:intelligence:generate"
RECOMMENDATION_READ_SCOPE = "recommendations:intelligence:read"
RECOMMENDATION_HISTORY_SCOPE = "recommendations:intelligence:history"
RECOMMENDATION_PREFERENCES_READ_SCOPE = "recommendations:intelligence:preferences:read"
RECOMMENDATION_PREFERENCES_WRITE_SCOPE = "recommendations:intelligence:preferences:write"
RECOMMENDATION_DISMISS_SCOPE = "recommendations:intelligence:dismiss"
RECOMMENDATION_EXPLAIN_SCOPE = "recommendations:intelligence:explain"

_FACT_KEYS = frozenset({
	"need", "interest", "goal", "language", "geography", "age", "age_group",
	"format", "focus_pillar",
})
_FACT_MODULES = frozenset({
	"platform", "user", "pamha_insights", "pamha_score", "pamha_memory",
	"pamha_knowledge",
})
_CLASSIFICATIONS = frozenset({
	"direct_report", "user_preference", "observed", "inferred", "professional_evidence",
})
_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
_OPAQUE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")


def _opaque(value: Any, name: str) -> str:
	if not isinstance(value, str) or not _OPAQUE_REF.fullmatch(value):
		raise ValueError(f"{name} must be a non-empty opaque reference")
	return value


def _codes(value: Any, name: str, *, maximum: int = 20) -> tuple[str, ...]:
	if isinstance(value, str):
		values = (value,)
	elif isinstance(value, (tuple, list)):
		values = tuple(value)
	else:
		raise ValueError(f"{name} must be a code or array of codes")
	if len(values) > maximum or any(not isinstance(item, str) or not _CODE.fullmatch(item) for item in values):
		raise ValueError(f"{name} must contain at most {maximum} short identifier codes")
	if len(values) != len(set(values)):
		raise ValueError(f"{name} must not contain duplicates")
	return values


def _aware(value: Any, name: str) -> datetime:
	if isinstance(value, str):
		try:
			value = datetime.fromisoformat(value.replace("Z", "+00:00"))
		except ValueError as error:
			raise ValueError(f"{name} must be an ISO timezone-aware datetime") from error
	if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
		raise ValueError(f"{name} must be timezone-aware")
	return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class ContextFact:
	"""A minimized, provenance-bearing code; free-text narratives are intentionally unsupported."""

	fact_id: str
	key: str
	values: tuple[str, ...]
	source_module: str
	classification: str
	source_ref: str
	observed_at: datetime
	consent_ref: str
	purpose: str = DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION

	def __post_init__(self) -> None:
		_opaque(self.fact_id, "fact_id")
		if self.key not in _FACT_KEYS:
			raise ValueError(f"Unsupported context fact key: {self.key}")
		if self.source_module not in _FACT_MODULES:
			raise ValueError(f"Unsupported context source module: {self.source_module}")
		if self.classification not in _CLASSIFICATIONS:
			raise ValueError(f"Unsupported context classification: {self.classification}")
		_opaque(self.source_ref, "source_ref")
		_opaque(self.consent_ref, "consent_ref")
		if self.purpose != DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION:
			raise ValueError("Context fact purpose is not authorized for recommendation personalization")
		object.__setattr__(self, "observed_at", _aware(self.observed_at, "observed_at"))
		if not isinstance(self.values, tuple):
			raise ValueError("values must be a tuple of short identifier codes")
		if self.key == "age":
			if len(self.values) != 1 or not self.values[0].isdigit():
				raise ValueError("age context must be one integer code")
			if not 0 <= int(self.values[0]) <= 120:
				raise ValueError("age context must be between 0 and 120")
		elif not self.values:
			raise ValueError("Context facts must contain at least one value")
		for value in self.values:
			if not _CODE.fullmatch(value):
				raise ValueError("Context values must be short codes, not free-text narratives")

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> ContextFact:
		if not isinstance(data, dict):
			raise ValueError("Context fact must be an object")
		allowed = {
			"fact_id", "key", "values", "source_module", "classification",
			"source_ref", "observed_at", "consent_ref", "purpose",
		}
		if set(data).difference(allowed):
			raise ValueError("Context fact contains unsupported fields")
		required = allowed.difference({"purpose"})
		if not required.issubset(data):
			raise ValueError(f"Context fact is missing fields: {', '.join(sorted(required.difference(data)))}")
		return cls(
			fact_id=data["fact_id"], key=data["key"],
			values=_codes(data["values"], "values"), source_module=data["source_module"],
			classification=data["classification"], source_ref=data["source_ref"],
			observed_at=_aware(data["observed_at"], "observed_at"),
			consent_ref=data["consent_ref"], purpose=data.get("purpose", DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION),
		)

	@property
	def value_codes(self) -> tuple[str, ...]:
		return self.values

	def provenance(self) -> dict[str, str]:
		return {
			"fact_id": self.fact_id,
			"key": self.key,
			"source_module": self.source_module,
			"classification": self.classification,
			"source_ref": self.source_ref,
			"observed_at": self.observed_at.isoformat(),
		}


@dataclass(frozen=True)
class RecommendationRequest:
	subject_ref: str
	consent_ref: str
	facts: tuple[ContextFact, ...] = ()
	focus_pillars: tuple[str, ...] = ()
	limit: int | None = None
	request_more: bool = False

	def __post_init__(self) -> None:
		_opaque(self.subject_ref, "subject_ref")
		_opaque(self.consent_ref, "consent_ref")
		if not isinstance(self.facts, tuple) or any(not isinstance(fact, ContextFact) for fact in self.facts):
			raise ValueError("facts must contain ContextFact values")
		if len({fact.fact_id for fact in self.facts}) != len(self.facts):
			raise ValueError("Context fact identifiers must be unique")
		if any(fact.consent_ref != self.consent_ref for fact in self.facts):
			raise ValueError("Every context fact must use the request's consent reference")
		if not isinstance(self.focus_pillars, tuple) or any(
			pillar not in {"REC-001", "REC-002", "REC-003", "REC-004"}
			for pillar in self.focus_pillars
		):
			raise ValueError("focus_pillars must contain official pillar IDs")
		if len(set(self.focus_pillars)) != len(self.focus_pillars):
			raise ValueError("focus_pillars must not contain duplicates")
		if self.limit is not None and (
			not isinstance(self.limit, int) or isinstance(self.limit, bool) or not 1 <= self.limit <= 50
		):
			raise ValueError("limit must be between 1 and 50")
		if not isinstance(self.request_more, bool):
			raise ValueError("request_more must be a boolean")

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> RecommendationRequest:
		if not isinstance(data, dict):
			raise ValueError("Recommendation request must be an object")
		allowed = {
			"subject_ref", "consent_ref", "facts", "focus_pillars", "limit", "request_more",
		}
		if set(data).difference(allowed):
			raise ValueError("Recommendation request contains unsupported fields")
		if not {"subject_ref", "consent_ref"}.issubset(data):
			raise ValueError("subject_ref and consent_ref are required")
		facts = data.get("facts", [])
		pillars = data.get("focus_pillars", [])
		if not isinstance(facts, list) or not isinstance(pillars, list):
			raise ValueError("facts and focus_pillars must be arrays")
		return cls(
			subject_ref=data["subject_ref"], consent_ref=data["consent_ref"],
			facts=tuple(ContextFact.from_dict(item) for item in facts),
			focus_pillars=tuple(pillars), limit=data.get("limit"),
			request_more=data.get("request_more", False),
		)


@dataclass(frozen=True)
class RecommendationPreferences:
	personalization_enabled: bool = True
	disabled_pillars: tuple[str, ...] = ()
	disabled_categories: tuple[str, ...] = ()
	interests: tuple[str, ...] = ()
	goals: tuple[str, ...] = ()
	language: str | None = None
	geography: str | None = None

	def __post_init__(self) -> None:
		if not isinstance(self.personalization_enabled, bool):
			raise ValueError("personalization_enabled must be a boolean")
		for field in ("disabled_pillars", "disabled_categories", "interests", "goals"):
			values = getattr(self, field)
			if not isinstance(values, tuple) or any(not isinstance(item, str) or not _CODE.fullmatch(item) for item in values):
				raise ValueError(f"{field} must contain short identifier codes")
			if len(values) != len(set(values)):
				raise ValueError(f"{field} must not contain duplicates")
		for field in ("language", "geography"):
			value = getattr(self, field)
			if value is not None and (not isinstance(value, str) or not _CODE.fullmatch(value)):
				raise ValueError(f"{field} must be a short identifier code")
		if set(self.disabled_pillars).difference({"REC-001", "REC-002", "REC-003", "REC-004"}):
			raise ValueError("disabled_pillars contains an unknown pillar")

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> RecommendationPreferences:
		if not isinstance(data, dict):
			raise ValueError("preferences must be an object")
		allowed = {
			"personalization_enabled", "disabled_pillars", "disabled_categories",
			"interests", "goals", "language", "geography",
		}
		if set(data).difference(allowed):
			raise ValueError("preferences contain unsupported fields")
		values: dict[str, Any] = {}
		for field in ("disabled_pillars", "disabled_categories", "interests", "goals"):
			values[field] = _codes(data.get(field, []), field)
		return cls(
			personalization_enabled=data.get("personalization_enabled", True),
			disabled_pillars=values["disabled_pillars"],
			disabled_categories=values["disabled_categories"],
			interests=values["interests"], goals=values["goals"],
			language=data.get("language"), geography=data.get("geography"),
		)

	def to_dict(self) -> dict[str, Any]:
		return {
			"personalization_enabled": self.personalization_enabled,
			"disabled_pillars": list(self.disabled_pillars),
			"disabled_categories": list(self.disabled_categories),
			"interests": list(self.interests), "goals": list(self.goals),
			"language": self.language, "geography": self.geography,
		}


@dataclass(frozen=True)
class RecommendationPolicy:
	tenant_id: str
	enabled_pillars: frozenset[str]
	enabled_categories: frozenset[str]
	coping_tool_populations: tuple[tuple[str, tuple[str, ...]], ...] = ()
	max_recommendations: int = 5
	max_per_pillar: int = 3
	repeat_window: int = 10
	context_max_age_days: int = 90

	def __post_init__(self) -> None:
		_opaque(self.tenant_id, "tenant_id")
		if not isinstance(self.enabled_pillars, frozenset) or not isinstance(self.enabled_categories, frozenset):
			raise ValueError("enabled pillars and categories must be frozen sets")
		if not self.enabled_pillars.issubset({"REC-001", "REC-002", "REC-003", "REC-004"}):
			raise ValueError("enabled_pillars contains an unknown pillar")
		if any(not _CODE.fullmatch(item) for item in self.enabled_categories):
			raise ValueError("enabled_categories must contain short identifier codes")
		if not isinstance(self.coping_tool_populations, tuple) or any(
			not isinstance(item, tuple) or len(item) != 2 or not isinstance(item[0], str)
			or not _CODE.fullmatch(item[0]) or not isinstance(item[1], tuple)
			or not item[1] or any(not isinstance(population, str) or not _CODE.fullmatch(population) for population in item[1])
			for item in self.coping_tool_populations
		):
			raise ValueError("coping_tool_populations must map tool IDs to supported population codes")
		if len({tool for tool, _ in self.coping_tool_populations}) != len(self.coping_tool_populations):
			raise ValueError("coping_tool_populations must not repeat tool IDs")
		for name, value, minimum, maximum in (
			("max_recommendations", self.max_recommendations, 1, 50),
			("max_per_pillar", self.max_per_pillar, 1, 50),
			("repeat_window", self.repeat_window, 0, 500),
			("context_max_age_days", self.context_max_age_days, 1, 3650),
		):
			if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
				raise ValueError(f"{name} must be between {minimum} and {maximum}")


@dataclass(frozen=True)
class RankingConfiguration:
	version: str
	factors: tuple[str, ...]
	repeat_exclusion_days: int = 30
	high_relevance_threshold: float = 0.75

	def __post_init__(self) -> None:
		_opaque(self.version, "ranking configuration version")
		allowed = {"need", "interest", "goal", "language", "geography", "format"}
		if not self.factors or any(factor not in allowed for factor in self.factors):
			raise ValueError("factors must select supported ranking factor identifiers")
		if len(self.factors) != len(set(self.factors)):
			raise ValueError("ranking factors must not contain duplicates")
		if not isinstance(self.repeat_exclusion_days, int) or isinstance(self.repeat_exclusion_days, bool) or not 0 <= self.repeat_exclusion_days <= 365:
			raise ValueError("repeat_exclusion_days must be between 0 and 365")
		if isinstance(self.high_relevance_threshold, bool) or not isinstance(self.high_relevance_threshold, (int, float)) or not 0 <= self.high_relevance_threshold <= 1:
			raise ValueError("high_relevance_threshold must be between 0 and 1")

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> RankingConfiguration:
		if not isinstance(data, dict) or set(data).difference({
			"version", "strategy", "factors", "repeat_exclusion_days", "high_relevance_threshold",
		}):
			raise ValueError("Invalid ranking configuration object")
		if data.get("strategy") != "unweighted_match_proportion_v1":
			raise ValueError("Unsupported ranking strategy")
		factors = data.get("factors")
		if not isinstance(factors, list):
			raise ValueError("factors must be an array")
		return cls(
			version=data.get("version", ""), factors=tuple(factors),
			repeat_exclusion_days=data.get("repeat_exclusion_days", 30),
			high_relevance_threshold=data.get("high_relevance_threshold", 0.75),
		)


class ContextSource(Protocol):
	source_module: str

	def facts_for(
		self, principal: TenantPrincipal, subject_ref: str, consent_ref: str,
	) -> tuple[ContextFact, ...]: ...


class SafetyAction:
	ALLOW = "allow"
	RESTRICT = "restrict"
	WITHHOLD = "withhold"
	ESCALATE = "escalate"


@dataclass(frozen=True)
class SafetyDirective:
	action: str
	decision_ref: str
	policy_version: str
	checked_at: datetime
	allowed_pillars: tuple[str, ...] = ()
	blocked_resource_refs: tuple[str, ...] = ()
	approved_response: dict[str, Any] | None = None

	def __post_init__(self) -> None:
		if self.action not in {SafetyAction.ALLOW, SafetyAction.RESTRICT, SafetyAction.WITHHOLD, SafetyAction.ESCALATE}:
			raise ValueError("Unsupported Safety action")
		_opaque(self.decision_ref, "Safety decision_ref")
		_opaque(self.policy_version, "Safety policy_version")
		object.__setattr__(self, "checked_at", _aware(self.checked_at, "Safety checked_at"))
		if not isinstance(self.allowed_pillars, tuple) or any(
			item not in {"REC-001", "REC-002", "REC-003", "REC-004"} for item in self.allowed_pillars
		):
			raise ValueError("Safety allowed_pillars contains an unknown pillar")
		if not isinstance(self.blocked_resource_refs, tuple):
			raise ValueError("blocked_resource_refs must be a tuple")
		for item in self.blocked_resource_refs:
			_opaque(item, "blocked resource reference")
		if self.action == SafetyAction.RESTRICT and not self.allowed_pillars:
			raise ValueError("A restricted Safety directive must identify allowed pillars")
		if self.approved_response is not None and not isinstance(self.approved_response, dict):
			raise ValueError("approved_response must be an object")

	def to_dict(self) -> dict[str, Any]:
		return {
			"action": self.action, "decision_ref": self.decision_ref,
			"policy_version": self.policy_version, "checked_at": self.checked_at.isoformat(),
			"allowed_pillars": list(self.allowed_pillars),
			"blocked_resource_refs": list(self.blocked_resource_refs),
			"approved_response": self.approved_response,
		}


class SafetyProvider(Protocol):
	def evaluate(
		self, principal: TenantPrincipal, subject_ref: str,
		facts: tuple[ContextFact, ...],
	) -> SafetyDirective: ...


class SafetyEscalationRouter(Protocol):
	def route(
		self, principal: TenantPrincipal, subject_ref: str, *,
		request_id: str, decision_ref: str,
	) -> str: ...


class RecommendationPolicyProvider(Protocol):
	def for_tenant(self, tenant_id: str) -> RecommendationPolicy: ...


__all__ = [
	"DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION",
	"RECOMMENDATION_DISMISS_SCOPE",
	"RECOMMENDATION_EXPLAIN_SCOPE",
	"RECOMMENDATION_GENERATE_SCOPE",
	"RECOMMENDATION_HISTORY_SCOPE",
	"RECOMMENDATION_PREFERENCES_READ_SCOPE",
	"RECOMMENDATION_PREFERENCES_WRITE_SCOPE",
	"RECOMMENDATION_READ_SCOPE",
	"ConsentVerifier",
	"ContextFact",
	"ContextSource",
	"RankingConfiguration",
	"RecommendationPolicy",
	"RecommendationPolicyProvider",
	"RecommendationPreferences",
	"RecommendationRequest",
	"SafetyAction",
	"SafetyDirective",
	"SafetyEscalationRouter",
	"SafetyProvider",
]
