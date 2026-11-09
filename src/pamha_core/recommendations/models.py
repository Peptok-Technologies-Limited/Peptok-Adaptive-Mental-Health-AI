from __future__ import annotations

from dataclasses import MISSING, asdict, dataclass, fields, is_dataclass
from datetime import datetime
from enum import Enum
import json
import math
from typing import Any


SUPPORTED_SCHEMA_VERSIONS = frozenset({"v1"})
INITIAL_COPING_TOOL_TYPES = frozenset({"journaling", "gratitude", "breathing", "habit_tracking"})


class PillarId(str, Enum):
	CONTENT = "REC-001"
	COPING_TOOLS = "REC-002"
	PROFESSIONAL_HELP = "REC-003"
	SUPPORT_GROUPS = "REC-004"


class RecommendationStatus(str, Enum):
	DRAFT = "draft"
	PENDING_REVIEW = "pending_review"
	APPROVED = "approved"
	ACTIVE = "active"
	SUSPENDED = "suspended"
	ARCHIVED = "archived"


class SourceType(str, Enum):
	PLATFORM_CATALOG = "platform_catalog"
	KNOWLEDGE_ITEM = "knowledge_item"
	PAMHA_MODULE = "pamha_module"
	PROFESSIONAL_REGISTRY = "professional_registry"
	SUPPORT_GROUP_REGISTRY = "support_group_registry"
	OTHER = "other"


class PermissionStatus(str, Enum):
	PERMITTED = "permitted"
	PROHIBITED = "prohibited"
	UNKNOWN = "unknown"
	NOT_APPLICABLE = "not_applicable"


class ReviewStatus(str, Enum):
	PENDING = "pending"
	APPROVED = "approved"
	RESTRICTED = "restricted"
	REJECTED = "rejected"
	NOT_REQUIRED = "not_required"


class EvidenceType(str, Enum):
	PEER_REVIEWED_STUDY = "peer_reviewed_study"
	PROFESSIONAL_GUIDANCE = "professional_guidance"
	EDUCATIONAL_RESOURCE = "educational_resource"
	INTERNAL_PRODUCT_MATERIAL = "internal_product_material"
	OTHER = "other"


class EvidenceQuality(str, Enum):
	NOT_ASSESSED = "not_assessed"
	LOW = "low"
	MODERATE = "moderate"
	HIGH = "high"


class SafetyLevel(str, Enum):
	STANDARD = "standard"
	CAUTION = "caution"
	RESTRICTED = "restricted"
	SAFETY_CONTROLLED = "safety_controlled"


class FeedbackType(str, Enum):
	VIEWED = "viewed"
	STARTED = "started"
	COMPLETED = "completed"
	SAVED = "saved"
	DISMISSED = "dismissed"
	NOT_RELEVANT = "not_relevant"
	HELPFUL = "helpful"
	NOT_HELPFUL = "not_helpful"


class EngagementStatus(str, Enum):
	NOT_STARTED = "not_started"
	STARTED = "started"
	COMPLETED = "completed"
	SAVED = "saved"
	DISMISSED = "dismissed"


class ContentFormat(str, Enum):
	ARTICLE = "article"
	VIDEO = "video"
	AUDIO = "audio"
	INFOGRAPHIC = "infographic"
	EDUCATIONAL_RESOURCE = "educational_resource"


class ContentDifficulty(str, Enum):
	BEGINNER = "beginner"
	INTERMEDIATE = "intermediate"
	ADVANCED = "advanced"
	NOT_RATED = "not_rated"


class ProfessionalCredentialStatus(str, Enum):
	VERIFIED = "verified"
	PENDING = "pending"
	UNVERIFIED = "unverified"
	EXPIRED = "expired"
	RESTRICTED = "restricted"


class ProfessionalVerifier(str, Enum):
	PAMHA_VERIFY = "pamha_verify"
	AUTHORIZED_EXTERNAL_VERIFIER = "authorized_external_verifier"
	NOT_VERIFIED = "not_verified"


class SupportGroupFormat(str, Enum):
	ONLINE = "online"
	IN_PERSON = "in_person"
	HYBRID = "hybrid"


class ModerationStatus(str, Enum):
	UNMODERATED = "unmoderated"
	MODERATED = "moderated"
	UNKNOWN = "unknown"


def _non_empty(value: Any, field_name: str) -> None:
	if not isinstance(value, str) or not value.strip():
		raise ValueError(f"{field_name} must be a non-empty string")


def _strings(values: Any, field_name: str, *, allow_empty: bool = True) -> None:
	if not isinstance(values, tuple) or (not allow_empty and not values):
		raise ValueError(f"{field_name} must be a {'non-empty ' if not allow_empty else ''}tuple of strings")
	if any(not isinstance(value, str) or not value.strip() for value in values):
		raise ValueError(f"{field_name} must contain non-empty strings")
	if len(values) != len(set(values)):
		raise ValueError(f"{field_name} must not contain duplicates")


def _aware(value: Any, field_name: str) -> None:
	if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
		raise ValueError(f"{field_name} must include a timezone")


def _enum_value(value: Any, enum_type: type[Enum], field_name: str) -> None:
	if not isinstance(value, enum_type):
		raise ValueError(f"{field_name} must be a supported {enum_type.__name__}")


def _jsonable(value: Any) -> Any:
	if isinstance(value, Enum):
		return value.value
	if isinstance(value, datetime):
		return value.isoformat().replace("+00:00", "Z")
	if is_dataclass(value):
		return {key: _jsonable(item) for key, item in asdict(value).items()}
	if isinstance(value, dict):
		return {str(key): _jsonable(item) for key, item in value.items()}
	if isinstance(value, (tuple, list)):
		return [_jsonable(item) for item in value]
	return value


def _parse_datetime(value: Any, field_name: str) -> datetime:
	if not isinstance(value, str):
		raise ValueError(f"{field_name} must be an ISO datetime")
	try:
		parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
	except ValueError as error:
		raise ValueError(f"{field_name} must be an ISO datetime") from error
	_aware(parsed, field_name)
	return parsed


class JsonModel:
	_enum_fields: dict[str, type[Enum]] = {}
	_tuple_fields: tuple[str, ...] = ()
	_datetime_fields: tuple[str, ...] = ()
	_nested_models: dict[str, type[Any]] = {}

	def to_dict(self) -> dict[str, Any]:
		return _jsonable(self)

	def to_json(self) -> str:
		return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), allow_nan=False)

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> Any:
		if not isinstance(data, dict):
			raise ValueError(f"{cls.__name__} data must be an object")
		values = dict(data)
		allowed = {item.name for item in fields(cls)}
		unknown = set(values).difference(allowed)
		if unknown:
			raise ValueError(f"Unsupported {cls.__name__} fields: {', '.join(sorted(unknown))}")
		required = {
			item.name for item in fields(cls)
			if item.default is MISSING and item.default_factory is MISSING
		}
		missing = required.difference(values)
		if missing:
			raise ValueError(f"{cls.__name__} is missing required fields: {', '.join(sorted(missing))}")
		for field_name, enum_type in cls._enum_fields.items():
			if field_name in values and values[field_name] is not None:
				try:
					values[field_name] = enum_type(values[field_name])
				except (TypeError, ValueError) as error:
					raise ValueError(f"Unsupported {field_name}: {values[field_name]}") from error
		for field_name in cls._tuple_fields:
			if field_name in values:
				if not isinstance(values[field_name], list):
					raise ValueError(f"{field_name} must be a JSON array")
				values[field_name] = tuple(values[field_name])
		for field_name in cls._datetime_fields:
			if field_name in values and values[field_name] is not None:
				values[field_name] = _parse_datetime(values[field_name], field_name)
		for field_name, nested_type in cls._nested_models.items():
			if field_name in values and values[field_name] is not None:
				values[field_name] = nested_type.from_dict(values[field_name])
		return cls(**values)

	@classmethod
	def from_json(cls, value: str) -> Any:
		try:
			data = json.loads(value)
		except (TypeError, json.JSONDecodeError) as error:
			raise ValueError(f"Invalid {cls.__name__} JSON") from error
		return cls.from_dict(data)


@dataclass(frozen=True)
class RecommendationSource(JsonModel):
	_enum_fields = {
		"source_type": SourceType, "commercial_use_permission": PermissionStatus,
		"training_permission": PermissionStatus, "redistribution_permission": PermissionStatus,
		"verification_status": ReviewStatus, "delivery_permission": PermissionStatus,
	}
	_datetime_fields = ("last_reviewed_at",)

	source_id: str
	source_type: SourceType
	source_name: str
	author_or_organisation: str
	source_url: str | None
	publication_date: str | None
	licence_type: str
	commercial_use_permission: PermissionStatus
	training_permission: PermissionStatus
	redistribution_permission: PermissionStatus
	attribution_requirements: str
	verification_status: ReviewStatus
	last_reviewed_at: datetime | None = None
	provenance_metadata: dict[str, Any] | None = None
	delivery_permission: PermissionStatus = PermissionStatus.UNKNOWN

	def __post_init__(self) -> None:
		for field_name in ("source_id", "source_name", "author_or_organisation", "licence_type"):
			_non_empty(getattr(self, field_name), field_name)
		_enum_value(self.source_type, SourceType, "source_type")
		_enum_value(self.commercial_use_permission, PermissionStatus, "commercial_use_permission")
		_enum_value(self.training_permission, PermissionStatus, "training_permission")
		_enum_value(self.redistribution_permission, PermissionStatus, "redistribution_permission")
		_enum_value(self.delivery_permission, PermissionStatus, "delivery_permission")
		_enum_value(self.verification_status, ReviewStatus, "verification_status")
		if not isinstance(self.attribution_requirements, str):
			raise ValueError("attribution_requirements must be a string")
		if self.source_url is not None:
			_non_empty(self.source_url, "source_url")
		if self.publication_date is not None:
			try:
				datetime.fromisoformat(self.publication_date)
			except (TypeError, ValueError) as error:
				raise ValueError("publication_date must be an ISO date or datetime") from error
		if self.last_reviewed_at is not None:
			_aware(self.last_reviewed_at, "last_reviewed_at")
		if self.provenance_metadata is not None and not isinstance(self.provenance_metadata, dict):
			raise ValueError("provenance_metadata must be an object")

	@property
	def has_provenance(self) -> bool:
		return bool(self.source_name.strip() and self.author_or_organisation.strip())


@dataclass(frozen=True)
class EvidenceReference(JsonModel):
	_enum_fields = {
		"evidence_type": EvidenceType, "evidence_quality": EvidenceQuality, "review_status": ReviewStatus,
	}
	_tuple_fields = ("applicability", "limitations")
	_datetime_fields = ("last_reviewed_at",)

	evidence_id: str
	evidence_type: EvidenceType
	title: str
	author_or_institution: str
	publication_date: str | None
	source_url_or_identifier: str
	evidence_quality: EvidenceQuality
	applicability: tuple[str, ...]
	limitations: tuple[str, ...]
	review_status: ReviewStatus
	reviewed_by: str | None = None
	last_reviewed_at: datetime | None = None

	def __post_init__(self) -> None:
		for field_name in ("evidence_id", "title", "author_or_institution", "source_url_or_identifier"):
			_non_empty(getattr(self, field_name), field_name)
		_enum_value(self.evidence_type, EvidenceType, "evidence_type")
		_enum_value(self.evidence_quality, EvidenceQuality, "evidence_quality")
		_enum_value(self.review_status, ReviewStatus, "review_status")
		_strings(self.applicability, "applicability")
		_strings(self.limitations, "limitations")
		if self.reviewed_by is not None:
			_non_empty(self.reviewed_by, "reviewed_by")
		if self.last_reviewed_at is not None:
			_aware(self.last_reviewed_at, "last_reviewed_at")


@dataclass(frozen=True)
class EligibilityRules(JsonModel):
	_tuple_fields = (
		"applicable_populations", "inclusion_criteria", "exclusion_criteria", "required_user_consent",
		"geographic_restrictions", "additional_conditions",
	)

	eligibility_id: str
	recommendation_id: str
	minimum_age: int | None = None
	maximum_age: int | None = None
	applicable_populations: tuple[str, ...] = ()
	inclusion_criteria: tuple[str, ...] = ()
	exclusion_criteria: tuple[str, ...] = ()
	required_user_consent: tuple[str, ...] = ()
	geographic_restrictions: tuple[str, ...] = ()
	additional_conditions: tuple[str, ...] = ()

	def __post_init__(self) -> None:
		_non_empty(self.eligibility_id, "eligibility_id")
		_non_empty(self.recommendation_id, "recommendation_id")
		for field_name in (
			"applicable_populations", "inclusion_criteria", "exclusion_criteria",
			"required_user_consent", "geographic_restrictions", "additional_conditions",
		):
			_strings(getattr(self, field_name), field_name)
		for field_name in ("minimum_age", "maximum_age"):
			value = getattr(self, field_name)
			if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
				raise ValueError(f"{field_name} must be a non-negative integer")
		if self.minimum_age is not None and self.maximum_age is not None and self.minimum_age > self.maximum_age:
			raise ValueError("minimum_age must not exceed maximum_age")


@dataclass(frozen=True)
class SafetyMetadata(JsonModel):
	_enum_fields = {"safety_level": SafetyLevel, "safety_review_status": ReviewStatus}
	_tuple_fields = (
		"potential_risks", "contraindications", "safeguarding_requirements",
		"escalation_conditions", "unresolved_critical_issues",
	)
	_datetime_fields = ("last_reviewed_at",)

	safety_id: str
	recommendation_id: str
	safety_level: SafetyLevel
	potential_risks: tuple[str, ...] = ()
	contraindications: tuple[str, ...] = ()
	safeguarding_requirements: tuple[str, ...] = ()
	professional_review_required: bool = False
	escalation_required: bool = False
	escalation_conditions: tuple[str, ...] = ()
	safety_review_status: ReviewStatus = ReviewStatus.PENDING
	unresolved_critical_issues: tuple[str, ...] = ()
	reviewed_by: str | None = None
	last_reviewed_at: datetime | None = None

	def __post_init__(self) -> None:
		_non_empty(self.safety_id, "safety_id")
		_non_empty(self.recommendation_id, "recommendation_id")
		_enum_value(self.safety_level, SafetyLevel, "safety_level")
		_enum_value(self.safety_review_status, ReviewStatus, "safety_review_status")
		for field_name in (
			"potential_risks", "contraindications", "safeguarding_requirements",
			"escalation_conditions", "unresolved_critical_issues",
		):
			_strings(getattr(self, field_name), field_name)
		for field_name in ("professional_review_required", "escalation_required"):
			if not isinstance(getattr(self, field_name), bool):
				raise ValueError(f"{field_name} must be a boolean")
		if self.escalation_required and not self.escalation_conditions:
			raise ValueError("escalation_required needs escalation_conditions")
		if self.reviewed_by is not None:
			_non_empty(self.reviewed_by, "reviewed_by")
		if self.last_reviewed_at is not None:
			_aware(self.last_reviewed_at, "last_reviewed_at")


@dataclass(frozen=True)
class Recommendation(JsonModel):
	_enum_fields = {"status": RecommendationStatus}
	_tuple_fields = (
		"target_population", "geographic_relevance", "evidence_references",
		"eligibility_requirements", "contraindications", "tags", "platform_compatibility",
	)
	_datetime_fields = ("created_at", "updated_at")
	_nested_models = {"safety_metadata": SafetyMetadata}

	recommendation_id: str
	pillar_id: str
	category_id: str
	title: str
	description: str
	recommendation_type: str
	recommendation_reason: str
	created_at: datetime
	updated_at: datetime
	schema_version: str = "v1"
	status: RecommendationStatus = RecommendationStatus.DRAFT
	subcategory_id: str | None = None
	target_population: tuple[str, ...] = ()
	estimated_duration: float | None = None
	delivery_method: str | None = None
	language: str | None = None
	geographic_relevance: tuple[str, ...] = ()
	source_id: str | None = None
	evidence_references: tuple[str, ...] = ()
	eligibility_requirements: tuple[str, ...] = ()
	contraindications: tuple[str, ...] = ()
	safety_metadata: SafetyMetadata | None = None
	tags: tuple[str, ...] = ()
	platform_compatibility: tuple[str, ...] = ()
	metadata: dict[str, Any] | None = None
	record_version: str = "1.0.0"
	relevance_score: float | None = None
	priority: float | None = None
	confidence: float | None = None

	def __post_init__(self) -> None:
		for field_name in (
			"recommendation_id", "pillar_id", "category_id", "title", "description",
			"recommendation_type", "recommendation_reason",
		):
			_non_empty(getattr(self, field_name), field_name)
		if len(self.title) > 200 or len(self.description) > 4000 or len(self.recommendation_reason) > 2000:
			raise ValueError("title, description, or recommendation_reason exceeds its supported length")
		if self.pillar_id not in {pillar.value for pillar in PillarId}:
			raise ValueError(f"Unknown pillar_id: {self.pillar_id}")
		_enum_value(self.status, RecommendationStatus, "status")
		_aware(self.created_at, "created_at")
		_aware(self.updated_at, "updated_at")
		if self.updated_at < self.created_at:
			raise ValueError("updated_at must not precede created_at")
		if self.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
			raise ValueError(f"Unsupported schema_version: {self.schema_version}")
		if not isinstance(self.record_version, str) or not self.record_version.strip():
			raise ValueError("record_version must be a non-empty string")
		for field_name in (
			"target_population", "geographic_relevance", "evidence_references",
			"eligibility_requirements", "contraindications", "tags", "platform_compatibility",
		):
			_strings(getattr(self, field_name), field_name)
		for field_name in ("subcategory_id", "delivery_method", "language", "source_id"):
			value = getattr(self, field_name)
			if value is not None:
				_non_empty(value, field_name)
		if self.estimated_duration is not None and (
			isinstance(self.estimated_duration, bool)
			or not isinstance(self.estimated_duration, (int, float))
			or not math.isfinite(self.estimated_duration)
			or self.estimated_duration < 0
		):
			raise ValueError("estimated_duration must be a non-negative finite number")
		for field_name in ("relevance_score", "priority", "confidence"):
			value = getattr(self, field_name)
			if value is not None and (
				isinstance(value, bool) or not isinstance(value, (int, float))
				or not math.isfinite(value) or not 0 <= value <= 1
			):
				raise ValueError(f"{field_name} must be a finite number between 0 and 1")
		if self.safety_metadata is not None:
			if not isinstance(self.safety_metadata, SafetyMetadata):
				raise ValueError("safety_metadata must be SafetyMetadata")
			if self.safety_metadata.recommendation_id != self.recommendation_id:
				raise ValueError("safety_metadata recommendation_id must match")
		if self.metadata is not None and not isinstance(self.metadata, dict):
			raise ValueError("metadata must be an object")

@dataclass(frozen=True)
class RecommendationFeedback(JsonModel):
	_enum_fields = {"feedback_type": FeedbackType, "engagement_status": EngagementStatus}
	_datetime_fields = ("feedback_timestamp",)

	feedback_id: str
	recommendation_id: str
	user_reference: str
	feedback_type: FeedbackType
	engagement_status: EngagementStatus | None
	user_reported_usefulness: bool | None
	user_reported_experience: str | None
	feedback_timestamp: datetime
	consent_status: bool
	contract_version: str = "v1"

	def __post_init__(self) -> None:
		for field_name in ("feedback_id", "recommendation_id", "user_reference"):
			_non_empty(getattr(self, field_name), field_name)
		_enum_value(self.feedback_type, FeedbackType, "feedback_type")
		if self.engagement_status is not None:
			_enum_value(self.engagement_status, EngagementStatus, "engagement_status")
		if self.user_reported_usefulness is not None and not isinstance(self.user_reported_usefulness, bool):
			raise ValueError("user_reported_usefulness must be a boolean or None")
		if self.user_reported_experience is not None and self.user_reported_experience not in {
			"positive", "neutral", "negative", "not_reported",
		}:
			raise ValueError("user_reported_experience must be a supported non-sensitive category")
		_aware(self.feedback_timestamp, "feedback_timestamp")
		if not isinstance(self.consent_status, bool):
			raise ValueError("consent_status must be a boolean")
		if self.contract_version != "v1":
			raise ValueError(f"Unsupported feedback contract version: {self.contract_version}")
		if self.feedback_type in {FeedbackType.HELPFUL, FeedbackType.NOT_HELPFUL} and not self.consent_status:
			raise ValueError("usefulness feedback requires consent")

	def to_dict(self) -> dict[str, Any]:
		return _jsonable(self)


@dataclass(frozen=True)
class ContentRecommendation(JsonModel):
	_enum_fields = {
		"content_format": ContentFormat, "content_difficulty": ContentDifficulty,
		"content_review_status": ReviewStatus, "licence_permissions": PermissionStatus,
	}
	_tuple_fields = ("age_suitability",)
	_nested_models = {"recommendation": Recommendation}

	recommendation: Recommendation
	content_id: str
	content_format: ContentFormat
	content_provider: str
	subject_area: str
	language: str
	content_difficulty: ContentDifficulty
	age_suitability: tuple[str, ...]
	content_review_status: ReviewStatus
	licence_type: str
	licence_permissions: PermissionStatus
	content_url: str | None = None
	resource_reference: str | None = None
	duration_minutes: float | None = None

	def __post_init__(self) -> None:
		_validate_pillar_model(self.recommendation, PillarId.CONTENT)
		for field_name in ("content_id", "content_provider", "subject_area", "language", "licence_type"):
			_non_empty(getattr(self, field_name), field_name)
		if not self.content_url and not self.resource_reference:
			raise ValueError("content_url or resource_reference is required")
		if self.content_url is not None:
			_non_empty(self.content_url, "content_url")
		if self.resource_reference is not None:
			_non_empty(self.resource_reference, "resource_reference")
		_enum_value(self.content_format, ContentFormat, "content_format")
		_enum_value(self.content_difficulty, ContentDifficulty, "content_difficulty")
		_enum_value(self.content_review_status, ReviewStatus, "content_review_status")
		_enum_value(self.licence_permissions, PermissionStatus, "licence_permissions")
		_strings(self.age_suitability, "age_suitability", allow_empty=False)
		_validate_duration(self.duration_minutes, "duration_minutes")


@dataclass(frozen=True)
class CopingToolRecommendation(JsonModel):
	_enum_fields = {"difficulty_level": ContentDifficulty}
	_tuple_fields = (
		"required_materials", "potential_contraindications", "safety_instructions", "adaptation_options",
	)
	_nested_models = {"recommendation": Recommendation}

	recommendation: Recommendation
	tool_id: str
	tool_type: str
	activity_instructions: str
	intended_purpose: str
	estimated_duration_minutes: float
	required_materials: tuple[str, ...]
	difficulty_level: ContentDifficulty
	frequency_recommendation: str
	completion_criteria: str
	potential_contraindications: tuple[str, ...]
	safety_instructions: tuple[str, ...]
	adaptation_options: tuple[str, ...]

	def __post_init__(self) -> None:
		_validate_pillar_model(self.recommendation, PillarId.COPING_TOOLS)
		for field_name in (
			"tool_id", "tool_type", "activity_instructions", "intended_purpose",
			"frequency_recommendation", "completion_criteria",
		):
			_non_empty(getattr(self, field_name), field_name)
		for field_name in (
			"required_materials", "potential_contraindications", "safety_instructions", "adaptation_options",
		):
			_strings(getattr(self, field_name), field_name)
		if isinstance(self.estimated_duration_minutes, bool) or not isinstance(
			self.estimated_duration_minutes, (int, float)
		) or not math.isfinite(self.estimated_duration_minutes) or self.estimated_duration_minutes < 0:
			raise ValueError("estimated_duration_minutes must be a non-negative finite number")
		_enum_value(self.difficulty_level, ContentDifficulty, "difficulty_level")


@dataclass(frozen=True)
class ProfessionalHelpRecommendation(JsonModel):
	_enum_fields = {
		"credential_status": ProfessionalCredentialStatus,
		"verifier": ProfessionalVerifier,
	}
	_tuple_fields = (
		"professional_specialisations", "service_region", "matching_criteria",
		"appointment_preparation_resources",
	)
	_datetime_fields = ("verification_checked_at",)
	_nested_models = {"recommendation": Recommendation}

	recommendation: Recommendation
	professional_reference: str | None = None
	professional_category: str | None = None
	credential_status: ProfessionalCredentialStatus = ProfessionalCredentialStatus.UNVERIFIED
	verifier: ProfessionalVerifier = ProfessionalVerifier.NOT_VERIFIED
	professional_specialisations: tuple[str, ...] = ()
	service_type: str | None = None
	regulatory_authority: str | None = None
	verification_checked_at: datetime | None = None
	availability_reference: str | None = None
	service_region: tuple[str, ...] = ()
	referral_reason: str | None = None
	matching_criteria: tuple[str, ...] = ()
	appointment_preparation_resources: tuple[str, ...] = ()
	human_escalation_required: bool = False

	def __post_init__(self) -> None:
		_validate_pillar_model(self.recommendation, PillarId.PROFESSIONAL_HELP)
		provider_types = {
			"verified_professional_listing", "therapist_match", "appointment_booking",
		}
		if self.recommendation.recommendation_type in provider_types:
			for field_name in ("professional_reference", "professional_category", "service_type"):
				_non_empty(getattr(self, field_name), field_name)
		_enum_value(self.credential_status, ProfessionalCredentialStatus, "credential_status")
		_enum_value(self.verifier, ProfessionalVerifier, "verifier")
		for field_name in ("professional_specialisations", "service_region", "matching_criteria", "appointment_preparation_resources"):
			_strings(getattr(self, field_name), field_name)
		for field_name in ("regulatory_authority", "availability_reference", "referral_reason"):
			value = getattr(self, field_name)
			if value is not None:
				_non_empty(value, field_name)
		if self.credential_status is ProfessionalCredentialStatus.VERIFIED:
			if not self.professional_reference or self.verifier is ProfessionalVerifier.NOT_VERIFIED or self.verification_checked_at is None:
				raise ValueError("verified credentials require an authorized verifier and verification timestamp")
		if self.verification_checked_at is not None:
			_aware(self.verification_checked_at, "verification_checked_at")
		if not isinstance(self.human_escalation_required, bool):
			raise ValueError("human_escalation_required must be a boolean")


@dataclass(frozen=True)
class SupportGroupRecommendation(JsonModel):
	_enum_fields = {"group_format": SupportGroupFormat, "moderation_status": ModerationStatus}
	_tuple_fields = (
		"membership_requirements", "accessibility_information",
		"safety_safeguarding_requirements", "geographic_coverage",
	)
	_nested_models = {"recommendation": Recommendation, "age_eligibility": EligibilityRules}

	recommendation: Recommendation
	group_reference: str
	group_category: str
	group_format: SupportGroupFormat
	topic_or_focus: str
	moderation_status: ModerationStatus
	age_eligibility: EligibilityRules
	language: str
	membership_requirements: tuple[str, ...]
	accessibility_information: tuple[str, ...]
	safety_safeguarding_requirements: tuple[str, ...]
	facilitator_reference: str | None = None
	geographic_coverage: tuple[str, ...] = ()

	def __post_init__(self) -> None:
		_validate_pillar_model(self.recommendation, PillarId.SUPPORT_GROUPS)
		for field_name in ("group_reference", "group_category", "topic_or_focus", "language"):
			_non_empty(getattr(self, field_name), field_name)
		_enum_value(self.group_format, SupportGroupFormat, "group_format")
		_enum_value(self.moderation_status, ModerationStatus, "moderation_status")
		if not isinstance(self.age_eligibility, EligibilityRules):
			raise ValueError("age_eligibility must be EligibilityRules")
		for field_name in (
			"membership_requirements", "accessibility_information",
			"safety_safeguarding_requirements", "geographic_coverage",
		):
			_strings(getattr(self, field_name), field_name)
		if self.moderation_status is ModerationStatus.UNKNOWN and not self.safety_safeguarding_requirements:
			raise ValueError("unknown moderation status requires explicit safety/safeguarding information")
		if self.facilitator_reference is not None:
			_non_empty(self.facilitator_reference, "facilitator_reference")


def _validate_duration(value: float | None, field_name: str) -> None:
	if value is not None and (
		isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0
	):
		raise ValueError(f"{field_name} must be a non-negative finite number")


def _validate_pillar_model(recommendation: Recommendation, expected: PillarId) -> None:
	if not isinstance(recommendation, Recommendation):
		raise ValueError("recommendation must be a Recommendation")
	if recommendation.pillar_id != expected.value:
		raise ValueError(f"specialized model requires pillar {expected.value}")
