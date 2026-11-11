from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ...integration import TenantPrincipal
from ..models import Recommendation, RecommendationStatus
from ..registry import RecommendationRegistry
from ..services import (
	CONTENT_READ_SCOPE,
	COPING_READ_SCOPE,
	GROUP_READ_SCOPE,
	PROFESSIONAL_READ_SCOPE,
	ContentCatalogService,
	CopingToolsService,
	ProfessionalHelpService,
	SupportGroupsService,
)
from .context import AggregatedContext
from .contracts import RecommendationPolicy, RecommendationPreferences

_LOGGER = logging.getLogger(__name__)
_TOOL_TYPES = {
	"journaling": ("freeform_journaling", "subcat_freeform_journaling", {"journal", "journaling", "reflection"}),
	"gratitude": ("gratitude_exercise", "subcat_gratitude_exercise", {"gratitude"}),
	"breathing": ("breathing_exercise", "subcat_breathing_exercise", {"breathing"}),
	"habit_tracking": ("habit_tracking", "subcat_habit_tracking", {"habit", "habits", "habit_tracking"}),
	"mindfulness": ("mindfulness_exercise", "subcat_mindfulness_exercise", {"mindfulness", "meditation"}),
	"meditation": ("mindfulness_exercise", "subcat_mindfulness_exercise", {"meditation", "mindfulness"}),
	"guided_relaxation": ("relaxation_routine", "subcat_relaxation_routine", {"relaxation", "guided_relaxation"}),
	"sleep_hygiene": ("sleep_routine", "subcat_sleep_routine", {"sleep", "sleep_hygiene", "routine"}),
	"stress_management": ("stress_management", "subcat_stress_management", {"stress", "stress_management", "coping"}),
	"self_reflection": ("self_reflection", "subcat_self_reflection", {"reflection", "self_reflection"}),
	"physical_wellness": ("physical_wellness_activity", "subcat_physical_wellness_activity", {"physical_wellness", "movement", "activity"}),
}
_FORMAT_TYPES = {
	"video": ("content_audio_visual", "wellbeing_video", "subcat_wellbeing_video"),
	"audio": ("content_audio_visual", "wellbeing_audio", "subcat_wellbeing_audio"),
	"podcast": ("content_audio_visual", "wellbeing_audio", "subcat_wellbeing_audio"),
	"expert_discussion": ("content_education", "expert_resource", "subcat_expert_resource"),
	"lived_experience_story": ("content_motivation", "motivational_resource", "subcat_motivational_resource"),
	"coping_strategy": ("content_education", "psychoeducation_resource", "subcat_psychoeducation_resource"),
	"emotional_wellbeing_resource": ("content_education", "psychoeducation_resource", "subcat_psychoeducation_resource"),
}
_FORMAT_TYPES_DEFAULT = ("content_education", "educational_article", "subcat_educational_article")


@dataclass(frozen=True)
class Candidate:
	recommendation: Recommendation
	resource_ref: str
	match_terms: frozenset[str]
	language: str | None = None
	geographies: frozenset[str] = frozenset()
	age_groups: frozenset[str] = frozenset()
	formats: frozenset[str] = frozenset()
	evidence_refs: tuple[str, ...] = ()
	provenance: dict[str, Any] | None = None


@dataclass(frozen=True)
class CandidateBatch:
	candidates: tuple[Candidate, ...]
	unavailable_pillars: tuple[str, ...]
	skipped: tuple[dict[str, str], ...]


class CandidateGenerator:
	def __init__(
		self, registry: RecommendationRegistry,
		content: ContentCatalogService,
		coping: CopingToolsService,
		professionals: ProfessionalHelpService,
		groups: SupportGroupsService,
	):
		self.registry = registry
		self.content = content
		self.coping = coping
		self.professionals = professionals
		self.groups = groups

	def generate(
		self, principal: TenantPrincipal, context: AggregatedContext,
		preferences: RecommendationPreferences, policy: RecommendationPolicy,
	) -> CandidateBatch:
		candidates: list[Candidate] = []
		unavailable: list[str] = []
		skipped: list[dict[str, str]] = []
		focus = set(context.values("focus_pillar"))
		contextual = bool(
			context.values("need") or context.values("interest") or context.values("goal") or focus
		)
		if not contextual:
			return CandidateBatch((), (), ({"reason": "no_recommendation_focus"},))

		def wants(pillar: str) -> bool:
			return contextual and (
				not focus or pillar in focus
				or not any(item in {"REC-001", "REC-002", "REC-003", "REC-004"} for item in focus)
			)

		if "REC-001" in policy.enabled_pillars and "REC-001" not in preferences.disabled_pillars and wants("REC-001"):
			if CONTENT_READ_SCOPE in principal.scopes:
				try:
					candidates.extend(self._content_candidates(principal, context))
				except (OSError, RuntimeError, TimeoutError):
					_LOGGER.exception("Content candidate source is unavailable")
					unavailable.append("REC-001")
			else:
				skipped.append({"pillar_id": "REC-001", "reason": "content_read_scope_unavailable"})
		if "REC-002" in policy.enabled_pillars and "REC-002" not in preferences.disabled_pillars and wants("REC-002"):
			if COPING_READ_SCOPE in principal.scopes:
				try:
					coping_candidates, reason = self._coping_candidates(principal, context, policy)
					candidates.extend(coping_candidates)
					if reason:
						skipped.append({"pillar_id": "REC-002", "reason": reason})
				except (OSError, RuntimeError, TimeoutError):
					_LOGGER.exception("Coping-tool candidate source is unavailable")
					unavailable.append("REC-002")
			else:
				skipped.append({"pillar_id": "REC-002", "reason": "coping_read_scope_unavailable"})
		if "REC-003" in policy.enabled_pillars and "REC-003" not in preferences.disabled_pillars and wants("REC-003"):
			if PROFESSIONAL_READ_SCOPE in principal.scopes:
				try:
					candidates.extend(self._professional_candidates(principal, context))
				except PermissionError:
					skipped.append({"pillar_id": "REC-003", "reason": "professional_personalization_consent_unavailable"})
				except (OSError, RuntimeError, TimeoutError):
					_LOGGER.exception("Professional candidate source is unavailable")
					unavailable.append("REC-003")
			else:
				skipped.append({"pillar_id": "REC-003", "reason": "professional_read_scope_unavailable"})
		if "REC-004" in policy.enabled_pillars and "REC-004" not in preferences.disabled_pillars and wants("REC-004"):
			if GROUP_READ_SCOPE in principal.scopes:
				try:
					group_candidates, reason = self._group_candidates(principal, context)
					candidates.extend(group_candidates)
					if reason:
						skipped.append({"pillar_id": "REC-004", "reason": reason})
				except (OSError, RuntimeError, TimeoutError):
					_LOGGER.exception("Support-group candidate source is unavailable")
					unavailable.append("REC-004")
			else:
				skipped.append({"pillar_id": "REC-004", "reason": "group_read_scope_unavailable"})

		eligible_candidates = tuple(
			candidate for candidate in candidates
			if candidate.recommendation.category_id in policy.enabled_categories
			and candidate.recommendation.category_id not in preferences.disabled_categories
		)
		return CandidateBatch(eligible_candidates, tuple(sorted(set(unavailable))), tuple(skipped))

	def _content_candidates(
		self, principal: TenantPrincipal, context: AggregatedContext,
	) -> tuple[Candidate, ...]:
		items = self.content.search(principal, principal.tenant_id, limit=500)
		result = []
		age_group = self._age_group(context.age())
		language = self._first(context.values("language"))
		geography = self._first(context.values("geography"))
		for item in items:
			if age_group is None and not self._age_groups(item.get("age_suitability", ())).intersection({"all", "all_ages", "general"}):
				continue
			if age_group is not None and not self._age_groups(item.get("age_suitability", ())).intersection(
				{age_group, "all", "all_ages", "general"},
			):
				continue
			if language and item["language"].casefold() != language.casefold():
				continue
			geographies = frozenset(item.get("geographic_relevance", ()))
			if geographies and (
				geography is None
				or geography.casefold() not in {value.casefold() for value in geographies}
			):
				continue
			category_id, type_id, subcategory_id = _FORMAT_TYPES.get(
				item["format"], _FORMAT_TYPES_DEFAULT,
			)
			result.append(self._candidate(
				pillar_id="REC-001", category_id=category_id, type_id=type_id,
				subcategory_id=subcategory_id, title=item["title"],
				description=item["description"], resource_ref=item["resource_ref"] or item["content_id"],
				tags=tuple(item.get("tags", ())) + tuple(item.get("keywords", ())) + (item["category"],),
				source_ref=item["source_ref"], language=item["language"],
				geographies=geographies, age_groups=self._age_groups(item.get("age_suitability", ())),
				formats=frozenset({item["format"]}),
				evidence_refs=tuple(item.get("evidence_refs", ())),
				provenance={"catalog_item_ref": item["content_id"], "record_version": item["record_version"]},
			))
		return tuple(result)

	def _coping_candidates(
		self, principal: TenantPrincipal, context: AggregatedContext, policy: RecommendationPolicy,
	) -> tuple[tuple[Candidate, ...], str | None]:
		tools = self.coping.available_tools(principal, principal.tenant_id)
		focus = "REC-002" in context.values("focus_pillar")
		terms = self._all_terms(context)
		age_group = self._age_group(context.age())
		population_map = dict(policy.coping_tool_populations)
		result = []
		for tool in tools:
			mapping = _TOOL_TYPES.get(tool)
			if (mapping is None or tool not in population_map
					or age_group is None
					or not {age_group, "all_ages"}.intersection(population_map[tool])
					or (not focus and not terms.intersection(mapping[2]))):
				continue
			type_id, subcategory_id, tags = mapping
			type_record = self.registry.types[type_id]
			category_id = type_record["category_id"]
			result.append(self._candidate(
				pillar_id="REC-002", category_id=category_id, type_id=type_id,
				subcategory_id=subcategory_id, title=type_record["name"],
				description=f"Open the integrating platform's {tool.replace('_', ' ')} tool. This optional activity is not a substitute for professional care.",
				resource_ref=f"coping-tool:{tool}", tags=tuple(tags),
				source_ref=f"pamha-coping:{tool}", language=None, geographies=frozenset(),
				age_groups=frozenset(), provenance={"tool_type": tool},
			))
		return tuple(result), None if result else "coping_tool_population_or_focus_not_configured"

	def _professional_candidates(
		self, principal: TenantPrincipal, context: AggregatedContext,
	) -> tuple[Candidate, ...]:
		needs = context.values_for("need", frozenset({"direct_report"}))
		age_group = self._age_group(context.age())
		geography = self._first(context.values("geography"))
		if not needs and "REC-003" not in context.values("focus_pillar"):
			return ()
		if age_group is None or geography is None:
			return ()
		matches = self.professionals.match(
			principal, principal.tenant_id, needs=needs,
			consent_ref=context.consent_ref, subject_ref=context.subject_ref,
			language=self._first(context.values("language")),
			geography=geography,
			service_mode=self._first(context.values("format")), limit=100,
		)
		professionals = self.professionals.search_professionals(
			principal, principal.tenant_id, language=self._first(context.values("language")),
			geography=geography, limit=500,
		)
		by_ref = {item["professional_ref"]: item for item in professionals}
		result = []
		for match in matches:
			record = by_ref.get(match["professional_ref"])
			if record is None or record.get("current_verification_status") != "verified":
				continue
			populations = self._age_groups(record.get("supported_populations", ()))
			if not populations.intersection({age_group, "all_ages"}):
				continue
			type_id = "therapist_match" if needs else "verified_professional_listing"
			subcategory_id = "subcat_therapist_match" if needs else "subcat_verified_professional_listing"
			type_record = self.registry.types[type_id]
			result.append(self._candidate(
				pillar_id="REC-003", category_id=type_record["category_id"], type_id=type_id,
				subcategory_id=subcategory_id, title=record["display_name"],
				description="Preference-based professional discovery; this is not a clinical-fit determination.",
				resource_ref=record["professional_ref"], tags=tuple(record["verified_specialisations"]),
				source_ref=record["professional_ref"], language=self._first(record["languages"]),
				geographies=frozenset({record["jurisdiction"]}),
				age_groups=frozenset(), formats=frozenset(record["service_modes"]), provenance={
					"verification_status": "verified",
					"verification_checked_at": record.get("verification_checked_at"),
					"verification_source": record.get("verification_source"),
					"verified_qualifications": list(record["verified_qualifications"]),
					"verified_specialisations": list(record["verified_specialisations"]),
					"registration": record["verified_registration"],
					"availability_checked_at": match["availability_checked_at"],
					"available_slot_count": match["available_slot_count"],
					"matching_factors": list(match["matching_factors"]),
				},
			))
		return tuple(result)

	def _group_candidates(
		self, principal: TenantPrincipal, context: AggregatedContext,
	) -> tuple[tuple[Candidate, ...], str | None]:
		age = context.age()
		if age is None:
			return (), "age_unknown_groups_withheld"
		geography = self._first(context.values("geography"))
		focus = "REC-004" in context.values("focus_pillar")
		if not context.values("need") and not focus:
			return (), None
		items = self.groups.search(
			principal, principal.tenant_id, age=age,
			language=self._first(context.values("language")),
			geography=geography, limit=500,
		)
		result = []
		for item in items:
			if geography is None and item["geographic_coverage"]:
				continue
			group_category = item["category"]
			category_id, type_id, subcategory_id = self._group_taxonomy(item)
			safety_assessment = item["community_safety_assessment"]
			result.append(self._candidate(
				pillar_id="REC-004", category_id=category_id, type_id=type_id,
				subcategory_id=subcategory_id, title=item["name"],
				description=item["description"],
				resource_ref=item["group_id"], tags=(item["topic"], group_category),
				source_ref=item["group_id"], language=item["language"],
				geographies=frozenset(item["geographic_coverage"]),
				age_groups=frozenset({f"age:{item['minimum_age']}-{item['maximum_age']}"}),
				formats=frozenset({item["format"]}),
				provenance={
					"group_ref": item["group_id"], "moderation_status": item["moderation_status"],
					"leadership_type": item["leadership_type"],
					"facilitator_ref": item.get("facilitator_ref"),
					"community_safety_assessment": safety_assessment,
				},
			))
		return tuple(result), None

	def _candidate(
		self, *, pillar_id: str, category_id: str, type_id: str, subcategory_id: str,
		title: str, description: str, resource_ref: str, tags: tuple[str, ...],
		source_ref: str, language: str | None, geographies: frozenset[str],
		age_groups: frozenset[str], formats: frozenset[str] = frozenset(),
		evidence_refs: tuple[str, ...] = (),
		provenance: dict[str, Any] | None = None,
		eligibility_requirements: tuple[str, ...] | None = None,
	) -> Candidate:
		if category_id not in self.registry.categories or self.registry.categories[category_id]["pillar_id"] != pillar_id:
			raise ValueError("Candidate category does not belong to its pillar")
		if type_id not in self.registry.types or self.registry.types[type_id]["category_id"] != category_id:
			raise ValueError("Candidate type does not belong to its category")
		category = self.registry.categories[category_id]
		required_rules = self.registry.types[type_id].get(
			"eligibility_rule_ids", category["eligibility_rule_ids"],
		)
		rules = tuple(eligibility_requirements or required_rules)
		if not set(required_rules).issubset(rules):
			raise ValueError("Candidate is missing taxonomy eligibility requirements")
		now = datetime.now(timezone.utc)
		terms = self._terms(" ".join((title, description, *tags)))
		recommendation = Recommendation(
			recommendation_id=str(uuid.uuid4()), pillar_id=pillar_id,
			category_id=category_id, subcategory_id=subcategory_id,
			title=title[:200], description=description[:4000],
			recommendation_type=type_id,
			recommendation_reason="Selected from an eligible platform resource using authorized request context.",
			created_at=now, updated_at=now, status=RecommendationStatus.ACTIVE,
			target_population=tuple(sorted(age_groups)) or ("platform_eligible",),
			language=language, geographic_relevance=tuple(sorted(geographies)),
			source_id=source_ref, eligibility_requirements=rules,
			contraindications=(), evidence_references=(),
			metadata={"resource_ref": resource_ref, "provenance": provenance or {},
				"evidence_refs": list(evidence_refs), "catalog_tags": list(tags)},
		)
		return Candidate(
			recommendation=recommendation, resource_ref=resource_ref,
			match_terms=terms, language=language, geographies=geographies,
			age_groups=age_groups, formats=formats, evidence_refs=evidence_refs, provenance=provenance,
		)

	@staticmethod
	def _terms(text: str) -> frozenset[str]:
		return frozenset(re.findall(r"[a-z0-9]+", text.casefold()))

	@classmethod
	def _all_terms(cls, context: AggregatedContext) -> set[str]:
		return {
			value.casefold().replace("-", "_")
			for key in ("need", "interest", "goal") for value in context.values(key)
		}

	@staticmethod
	def _age_groups(values: Any) -> frozenset[str]:
		if not isinstance(values, (tuple, list)):
			return frozenset()
		return frozenset(str(item).casefold() for item in values)

	@staticmethod
	def _age_group(age: int | None) -> str | None:
		if age is None:
			return None
		if age < 13:
			return "children"
		if age < 18:
			return "adolescents"
		return "adults"

	@staticmethod
	def _first(values: tuple[str, ...]) -> str | None:
		return values[0] if values else None

	@staticmethod
	def _group_taxonomy(item: dict[str, Any]) -> tuple[str, str, str]:
		if item["leadership_type"] == "peer_led":
			return "groups_peer_community", "peer_community", "subcat_peer_community"
		return "groups_facilitated", "facilitated_support_group", "subcat_facilitated_support_group"
