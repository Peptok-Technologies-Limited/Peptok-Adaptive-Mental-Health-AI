from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from .models import (
	ContentRecommendation,
	CopingToolRecommendation,
	EligibilityRules,
	EvidenceReference,
	PermissionStatus,
	ProfessionalCredentialStatus,
	ProfessionalHelpRecommendation,
	ProfessionalVerifier,
	Recommendation,
	RecommendationSource,
	RecommendationStatus,
	ReviewStatus,
	SafetyLevel,
	SafetyMetadata,
	SupportGroupRecommendation,
)
from .registry import RecommendationRegistry


PillarDetails = (
	ContentRecommendation | CopingToolRecommendation
	| ProfessionalHelpRecommendation | SupportGroupRecommendation
)


@dataclass(frozen=True)
class RecommendationBundle:
	recommendation: Recommendation
	source: RecommendationSource | None = None
	evidence_references: tuple[EvidenceReference, ...] = ()
	eligibility_rules: EligibilityRules | None = None
	safety_metadata: SafetyMetadata | None = None
	pillar_details: PillarDetails | None = None

	def to_dict(self) -> dict[str, Any]:
		return {
			"recommendation": self.recommendation.to_dict(),
			"source": self.source.to_dict() if self.source is not None else None,
			"evidence_references": [item.to_dict() for item in self.evidence_references],
			"eligibility_rules": self.eligibility_rules.to_dict() if self.eligibility_rules is not None else None,
			"safety_metadata": self.safety_metadata.to_dict() if self.safety_metadata is not None else None,
			"pillar_details": self.pillar_details.to_dict() if self.pillar_details is not None else None,
		}

	def to_json(self) -> str:
		return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), allow_nan=False)

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> RecommendationBundle:
		if not isinstance(data, dict):
			raise ValueError("Recommendation bundle data must be an object")
		allowed = {
			"recommendation", "source", "evidence_references",
			"eligibility_rules", "safety_metadata", "pillar_details",
		}
		if set(data).difference(allowed):
			raise ValueError("Recommendation bundle contains unsupported fields")
		missing = {"recommendation", "evidence_references"}.difference(data)
		if missing:
			raise ValueError(
				f"Recommendation bundle is missing required fields: {', '.join(sorted(missing))}"
			)
		if not isinstance(data["evidence_references"], list):
			raise ValueError("evidence_references must be a JSON array")
		recommendation = Recommendation.from_dict(data["recommendation"])
		details_data = data.get("pillar_details")
		details_model: type[Any] | None = {
			"REC-001": ContentRecommendation,
			"REC-002": CopingToolRecommendation,
			"REC-003": ProfessionalHelpRecommendation,
			"REC-004": SupportGroupRecommendation,
		}[recommendation.pillar_id]
		return cls(
			recommendation=recommendation,
			source=RecommendationSource.from_dict(data["source"]) if data.get("source") is not None else None,
			evidence_references=tuple(
				EvidenceReference.from_dict(item) for item in data.get("evidence_references", [])
			),
			eligibility_rules=EligibilityRules.from_dict(data["eligibility_rules"])
			if data.get("eligibility_rules") is not None else None,
			safety_metadata=SafetyMetadata.from_dict(data["safety_metadata"])
			if data.get("safety_metadata") is not None else None,
			pillar_details=details_model.from_dict(details_data) if details_data is not None else None,
		)

	@classmethod
	def from_json(cls, value: str) -> RecommendationBundle:
		try:
			data = json.loads(value)
		except (TypeError, json.JSONDecodeError) as error:
			raise ValueError("Invalid recommendation bundle JSON") from error
		return cls.from_dict(data)


@dataclass(frozen=True)
class EligibilityContext:
	age: int | None = None
	population: str | None = None
	geography: str | None = None
	consents: frozenset[str] = frozenset()
	matched_exclusion_criteria: frozenset[str] = frozenset()

	def __post_init__(self) -> None:
		if self.age is not None and (not isinstance(self.age, int) or isinstance(self.age, bool) or self.age < 0):
			raise ValueError("age must be a non-negative integer")
		for field_name in ("population", "geography"):
			value = getattr(self, field_name)
			if value is not None and (not isinstance(value, str) or not value.strip()):
				raise ValueError(f"{field_name} must be a non-empty string when provided")
		for field_name in ("consents", "matched_exclusion_criteria"):
			values = getattr(self, field_name)
			if not isinstance(values, frozenset) or any(not isinstance(value, str) or not value.strip() for value in values):
				raise ValueError(f"{field_name} must be a set of non-empty strings")


class RecommendationValidationService:
	"""Validates recommendation contracts against the authoritative Stage 1 taxonomy."""

	def __init__(
		self,
		registry: RecommendationRegistry,
		*,
		registered_coping_tool_types: tuple[str, ...] = (),
	) -> None:
		self._registry = registry
		self._coping_tool_types = set(registered_coping_tool_types)
		self._coping_tool_types.update({"journaling", "gratitude", "breathing", "habit_tracking"})

	def register_coping_tool_type(self, tool_type: str) -> None:
		if not isinstance(tool_type, str) or not tool_type.strip() or len(tool_type) > 64:
			raise ValueError("tool_type must be a non-empty identifier of at most 64 characters")
		if tool_type in self._coping_tool_types:
			raise ValueError(f"Coping tool type is already registered: {tool_type}")
		self._coping_tool_types.add(tool_type)

	def validate(
		self,
		bundle: RecommendationBundle,
		*,
		existing_recommendation_ids: tuple[str, ...] = (),
		eligibility_context: EligibilityContext | None = None,
		require_approval_ready: bool = False,
	) -> None:
		if not isinstance(bundle, RecommendationBundle):
			raise ValueError("bundle must be a RecommendationBundle")
		recommendation = bundle.recommendation
		if not isinstance(recommendation, Recommendation):
			raise ValueError("bundle.recommendation must be a Recommendation")
		require_approval_ready = require_approval_ready or recommendation.status in {
			RecommendationStatus.APPROVED, RecommendationStatus.ACTIVE,
		}
		if recommendation.recommendation_id in existing_recommendation_ids:
			raise ValueError(f"Duplicate recommendation_id: {recommendation.recommendation_id}")
		category = self._registry.categories.get(recommendation.category_id)
		if category is None or category["pillar_id"] != recommendation.pillar_id:
			raise ValueError(
				f"Category {recommendation.category_id} does not belong to pillar {recommendation.pillar_id}"
			)
		if recommendation.recommendation_type not in self._registry.types:
			raise ValueError(f"Unknown recommendation type: {recommendation.recommendation_type}")
		type_record = self._registry.types[recommendation.recommendation_type]
		if type_record["category_id"] != recommendation.category_id:
			raise ValueError(
				f"Recommendation type {recommendation.recommendation_type} does not belong to {recommendation.category_id}"
			)
		if recommendation.subcategory_id is not None:
			subcategory = self._registry.subcategories.get(recommendation.subcategory_id)
			if subcategory is None or subcategory["category_id"] != recommendation.category_id:
				raise ValueError(f"Invalid subcategory_id: {recommendation.subcategory_id}")
			if recommendation.recommendation_type not in subcategory["recommendation_type_ids"]:
				raise ValueError(
					f"Recommendation type {recommendation.recommendation_type} does not belong to {recommendation.subcategory_id}"
				)
		if any(rule_id not in self._registry.eligibility_rules for rule_id in recommendation.eligibility_requirements):
			raise ValueError("eligibility_requirements contains an unknown rule identifier")
		required_rules = type_record.get("eligibility_rule_ids", category["eligibility_rule_ids"])
		if not set(required_rules).issubset(recommendation.eligibility_requirements):
			raise ValueError("eligibility_requirements must include all taxonomy requirements")

		self._validate_source(bundle)
		self._validate_evidence(bundle)
		self._validate_eligibility(bundle, eligibility_context)
		self._validate_safety(bundle, require_approval_ready=require_approval_ready)
		self._validate_pillar_details(bundle, require_approval_ready=require_approval_ready)
		if require_approval_ready:
			if recommendation.status not in {
				RecommendationStatus.PENDING_REVIEW,
				RecommendationStatus.APPROVED,
				RecommendationStatus.ACTIVE,
				RecommendationStatus.SUSPENDED,
			}:
				raise ValueError("Only a reviewed recommendation can proceed to approval or activation")
			if bundle.source is None:
				raise ValueError("An approved recommendation requires a registered source")
			if bundle.source.verification_status is not ReviewStatus.APPROVED:
				raise ValueError("Recommendation source must be approved before activation")
			if bundle.source.commercial_use_permission is not PermissionStatus.PERMITTED:
				raise ValueError("Commercial-use permission must be explicitly permitted")
			if bundle.source.delivery_permission is not PermissionStatus.PERMITTED:
				raise ValueError("Delivery permission must be explicitly permitted")
			if bundle.eligibility_rules is None:
				raise ValueError("Eligibility rules are required before activation")
			if not recommendation.target_population:
				raise ValueError("target_population is required before activation")
			if bundle.evidence_references and any(
				item.review_status is not ReviewStatus.APPROVED for item in bundle.evidence_references
			):
				raise ValueError("All attached evidence must be reviewed before activation")

	def _validate_source(self, bundle: RecommendationBundle) -> None:
		source = bundle.source
		recommendation = bundle.recommendation
		if source is None:
			if recommendation.source_id is not None and recommendation.status is not RecommendationStatus.DRAFT:
				raise ValueError("A non-draft recommendation must resolve its source_id")
			return
		if not isinstance(source, RecommendationSource):
			raise ValueError("source must be RecommendationSource")
		if recommendation.source_id != source.source_id:
			raise ValueError("Recommendation source_id must match the source record")
		if not source.has_provenance:
			raise ValueError("Source provenance is required")
		if source.commercial_use_permission is PermissionStatus.PROHIBITED:
			raise ValueError("Commercial use is prohibited for this source")
		if source.redistribution_permission is PermissionStatus.PROHIBITED:
			raise ValueError("Redistribution is prohibited for this source")

	def _validate_evidence(self, bundle: RecommendationBundle) -> None:
		evidence = bundle.evidence_references
		if not isinstance(evidence, tuple) or any(not isinstance(item, EvidenceReference) for item in evidence):
			raise ValueError("evidence_references must contain EvidenceReference values")
		ids = [item.evidence_id for item in evidence]
		if len(ids) != len(set(ids)):
			raise ValueError("evidence_id values must be unique")
		if set(bundle.recommendation.evidence_references).difference(ids):
			raise ValueError("All evidence references must resolve to registered evidence records")

	def _validate_eligibility(
		self, bundle: RecommendationBundle, context: EligibilityContext | None,
	) -> None:
		rules = bundle.eligibility_rules
		if rules is not None:
			if not isinstance(rules, EligibilityRules):
				raise ValueError("eligibility_rules must be EligibilityRules")
			if rules.recommendation_id != bundle.recommendation.recommendation_id:
				raise ValueError("eligibility rules recommendation_id must match")
			if rules.minimum_age is not None and rules.maximum_age is not None and rules.minimum_age > rules.maximum_age:
				raise ValueError("minimum_age must not exceed maximum_age")
			if context is not None:
				if context.age is not None and (
					(rules.minimum_age is not None and context.age < rules.minimum_age)
					or (rules.maximum_age is not None and context.age > rules.maximum_age)
				):
					raise ValueError("User age is outside the eligibility range")
				if context.population is not None and rules.applicable_populations and (
					context.population not in rules.applicable_populations
				):
					raise ValueError("User population is not eligible")
				if context.geography is not None and rules.geographic_restrictions and (
					context.geography not in rules.geographic_restrictions
				):
					raise ValueError("Recommendation is not available in the user's geography")
				if not set(rules.required_user_consent).issubset(context.consents):
					raise ValueError("Required user consent is missing")
				if context.matched_exclusion_criteria.intersection(rules.exclusion_criteria):
					raise ValueError("User context matches an exclusion criterion")
		elif context is not None:
			raise ValueError("Eligibility context cannot be checked without eligibility rules")

	def _validate_safety(self, bundle: RecommendationBundle, *, require_approval_ready: bool) -> None:
		safety = bundle.safety_metadata or bundle.recommendation.safety_metadata
		if safety is None:
			if require_approval_ready:
				raise ValueError("Safety metadata is required before approval")
			return
		if not isinstance(safety, SafetyMetadata):
			raise ValueError("safety_metadata must be SafetyMetadata")
		if safety.recommendation_id != bundle.recommendation.recommendation_id:
			raise ValueError("Safety metadata recommendation_id must match")
		if safety.safety_level in {SafetyLevel.RESTRICTED, SafetyLevel.SAFETY_CONTROLLED} and (
			safety.safety_review_status is not ReviewStatus.APPROVED
		):
			if require_approval_ready:
				raise ValueError("Restricted or safety-controlled content requires an approved Safety review")
		if safety.unresolved_critical_issues and require_approval_ready:
			raise ValueError("Unresolved critical safety issues prevent approval")
		if safety.safety_level is SafetyLevel.RESTRICTED and require_approval_ready:
			raise ValueError("Restricted recommendations cannot be approved or activated")
		if safety.professional_review_required and (
			safety.safety_review_status is not ReviewStatus.APPROVED
		) and require_approval_ready:
			raise ValueError("Required professional review must be approved before activation")
		if safety.escalation_required and bundle.recommendation.recommendation_type != "safety_human_escalation":
			raise ValueError("Safety escalation cannot be represented as an ordinary recommendation")
		if bundle.recommendation.recommendation_type == "safety_human_escalation":
			if not safety.escalation_required:
				raise ValueError("Human escalation requires PAMHA-Safety escalation authorization")
			if bundle.source is None or bundle.source.source_type.value != "pamha_module":
				raise ValueError("Human escalation must originate from PAMHA-Safety")
			if bundle.source.source_id != "pamha-safety":
				raise ValueError("Human escalation source must be PAMHA-Safety")

	def _validate_pillar_details(self, bundle: RecommendationBundle, *, require_approval_ready: bool) -> None:
		recommendation = bundle.recommendation
		details = bundle.pillar_details
		if details is None:
			if require_approval_ready:
				raise ValueError("Pillar-specific details are required before approval")
			return
		expected: type[Any]
		if recommendation.pillar_id == "REC-001":
			expected = ContentRecommendation
		elif recommendation.pillar_id == "REC-002":
			expected = CopingToolRecommendation
		elif recommendation.pillar_id == "REC-003":
			expected = ProfessionalHelpRecommendation
		else:
			expected = SupportGroupRecommendation
		if not isinstance(details, expected):
			raise ValueError(f"{recommendation.pillar_id} requires {expected.__name__} details")
		if details.recommendation.recommendation_id != recommendation.recommendation_id:
			raise ValueError("Pillar detail recommendation_id must match")
		if isinstance(details, CopingToolRecommendation):
			if details.tool_type not in self._coping_tool_types:
				raise ValueError(f"Unregistered coping tool type: {details.tool_type}")
			if require_approval_ready and not details.safety_instructions:
				raise ValueError("Coping tools require safety instructions before approval")
		if isinstance(details, ContentRecommendation) and require_approval_ready:
			if details.content_review_status is not ReviewStatus.APPROVED:
				raise ValueError("Content review must be approved before activation")
			if details.licence_permissions is not PermissionStatus.PERMITTED:
				raise ValueError("Content licence permission must be explicitly permitted")
		if isinstance(details, ProfessionalHelpRecommendation):
			if details.credential_status is ProfessionalCredentialStatus.VERIFIED:
				if details.verifier is ProfessionalVerifier.NOT_VERIFIED:
					raise ValueError("AI or unverified sources cannot establish professional credentials")
			professional_provider_type = recommendation.recommendation_type in {
				"verified_professional_listing", "therapist_match", "appointment_booking",
			}
			if require_approval_ready and professional_provider_type and (
				details.credential_status is not ProfessionalCredentialStatus.VERIFIED
			):
				raise ValueError("Professional eligibility must be verified before activation")
		if isinstance(details, SupportGroupRecommendation) and require_approval_ready:
			if details.moderation_status.value != "moderated":
				raise ValueError("Support group must have verified moderation before activation")
			if not details.safety_safeguarding_requirements:
				raise ValueError("Support group safeguarding requirements are required before activation")
