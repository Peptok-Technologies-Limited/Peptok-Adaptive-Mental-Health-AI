from __future__ import annotations

import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Protocol
from urllib.parse import urlparse

from ..consent import verify_purpose_consent
from ..data.governance.retention import (
	DataRetentionPolicy,
	retention_expiry,
	validate_retention_policy,
)
from ..integration import TenantPrincipal, authorize_tenant
from ..intelligence.contracts import EngineConsentVerifier as ConsentVerifier
from .models import RecommendationFeedback
from .storage import RecommendationRepository

_LOGGER = logging.getLogger(__name__)

CONTENT_READ_SCOPE = "recommendations:content:read"
CONTENT_WRITE_SCOPE = "recommendations:content:write"
CONTENT_REVIEW_SCOPE = "recommendations:content:review"
CONTENT_RIGHTS_SCOPE = "recommendations:content:rights:review"
CONTENT_SOURCE_VERIFY_SCOPE = "recommendations:content:source:verify"
COPING_READ_SCOPE = "recommendations:coping:read"
COPING_WRITE_SCOPE = "recommendations:coping:write"
PROFESSIONAL_READ_SCOPE = "recommendations:professionals:read"
PROFESSIONAL_WRITE_SCOPE = "recommendations:professionals:write"
REFERRAL_WRITE_SCOPE = "recommendations:referrals:write"
GROUP_READ_SCOPE = "recommendations:groups:read"
GROUP_WRITE_SCOPE = "recommendations:groups:write"
GROUP_MODERATE_SCOPE = "recommendations:groups:moderate"
FEEDBACK_WRITE_SCOPE = "recommendations:feedback:write"
AUDIT_READ_SCOPE = "recommendations:audit:read"
PRIVACY_ERASE_SCOPE = "recommendations:privacy:erase"

DATA_PURPOSE_JOURNAL = "pamha.recommendations.journal"
DATA_PURPOSE_GRATITUDE = "pamha.recommendations.gratitude"
DATA_PURPOSE_COPING = "pamha.recommendations.coping"
DATA_PURPOSE_PROFESSIONAL_PREPARATION = "pamha.recommendations.professional_preparation"
DATA_PURPOSE_PROFESSIONAL_SHARE = "pamha.recommendations.professional_preparation.share"
DATA_PURPOSE_REFERRAL = "pamha.recommendations.referral"
DATA_PURPOSE_GROUP_MEMBERSHIP = "pamha.recommendations.group_membership"
DATA_PURPOSE_FEEDBACK = "pamha.recommendations.feedback"

_CONTENT_FORMATS = frozenset({
	"article", "video", "audio", "podcast", "infographic", "educational_guide",
	"exercise", "downloadable_resource", "external_learning_resource",
	"expert_discussion", "lived_experience_story", "coping_strategy",
	"emotional_wellbeing_resource",
})
_CONTENT_CATEGORIES = frozenset({
	"mental_health_education", "psychology_emotional_wellbeing", "anxiety_stress",
	"depression_awareness", "trauma_education", "relationships_social_wellbeing",
	"sleep_relaxation", "personal_development", "positive_psychology", "coping_strategies",
	"mindfulness", "professional_education", "preventive_wellbeing", "recovery_resilience",
})
_PROFESSIONAL_STATUSES = frozenset({
	"verified", "pending_verification", "additional_evidence_required",
	"verification_failed", "expired", "licence_expired", "suspended", "restricted",
})
_GROUP_STATUSES = frozenset({"draft", "active", "suspended", "archived"})
_GROUP_CATEGORIES = frozenset({
	"anxiety_stress", "depression_emotional_wellbeing", "grief_bereavement",
	"trauma_recovery", "addiction_recovery", "relationships", "family_parenting",
	"caregiver_support", "youth_wellbeing", "life_transitions", "general_mental_wellbeing",
})
_GROUP_SUPPORT_TYPES = frozenset({
	"emotional", "instrumental", "informational", "appraisal",
})
_GROUP_SUPPORT_PREFERENCES = frozenset({"listening_without_advice"})
_MEMBERSHIP_STATUSES = frozenset({"pending", "approved", "joined", "left", "rejected"})
_REFERRAL_STATUSES = frozenset({
	"requested", "destination_acknowledged", "appointment_confirmed",
	"completed", "cancelled", "rejected",
})
_ALLOWED_TOOL_TYPES = {
	"journaling", "gratitude", "breathing", "habit_tracking", "mindfulness",
	"meditation", "guided_relaxation", "sleep_hygiene", "stress_management",
	"self_reflection", "physical_wellness",
}
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9._:-]{1,160}$")


class ProfessionalVerificationLookup(Protocol):
	def status_for(
		self, tenant_id: str, professional_ref: str, jurisdiction: str,
	) -> dict[str, Any] | None: ...


class BookingProvider(Protocol):
	def availability(self, tenant_id: str, professional_ref: str) -> tuple[dict[str, Any], ...]:
		"""Return slots with opaque slot_ref and timezone-aware starts_at fields."""
		...
	def request_booking(
		self, tenant_id: str, professional_ref: str, subject_ref: str, slot_ref: str,
	) -> dict[str, Any]: ...
	def cancel_booking(self, tenant_id: str, booking_ref: str) -> dict[str, Any]: ...
	def booking_status(self, tenant_id: str, booking_ref: str) -> dict[str, Any]: ...


class SafetyEscalationAuthorizer(Protocol):
	def authorize(
		self, tenant_id: str, trigger_ref: str, category: str, destination_ref: str,
	) -> dict[str, Any]: ...


class HumanHandoffProvider(Protocol):
	def submit(self, tenant_id: str, escalation: dict[str, Any]) -> dict[str, Any]: ...

class FacilitatorEligibilityLookup(Protocol):
	def is_eligible(
		self, tenant_id: str, facilitator_ref: str, *, leadership_type: str,
	) -> bool: ...


class CommunitySafetyLookup(Protocol):
	"""Trusted provider for current moderation/safeguarding reviews."""

	def status_for(
		self, tenant_id: str, group_ref: str, *, leadership_type: str,
	) -> dict[str, Any] | None: ...


def _authorize(principal: TenantPrincipal, tenant_id: str, scope: str) -> None:
	authorize_tenant(principal, tenant_id, scope)


def _consent(
	verifier: ConsentVerifier, tenant_id: str, subject_ref: str,
	consent_ref: str, purpose: str,
) -> None:
	_record_id(subject_ref, "subject_ref")
	if not isinstance(consent_ref, str) or not consent_ref.strip():
		raise PermissionError("An active, purpose-specific consent reference is required")
	if not verify_purpose_consent(
		verifier, tenant_id, subject_ref, consent_ref, purpose,
	):
		raise PermissionError("Active consent for the requested purpose is required")


def _non_empty(value: Any, field: str, *, maximum: int = 1024) -> str:
	if not isinstance(value, str) or not value.strip() or len(value) > maximum:
		raise ValueError(f"{field} must be a non-empty string of at most {maximum} characters")
	return value.strip()


def _string_list(value: Any, field: str, *, required: bool = False) -> list[str]:
	if not isinstance(value, list) or (required and not value) or any(
		not isinstance(item, str) or not item.strip() for item in value
	):
		raise ValueError(f"{field} must be a {'non-empty ' if required else ''}array of non-empty strings")
	if len(value) != len(set(value)):
		raise ValueError(f"{field} must not contain duplicates")
	return value


def _object(data: Any, allowed: set[str], required: set[str], label: str) -> dict[str, Any]:
	if not isinstance(data, dict):
		raise ValueError(f"{label} must be an object")
	missing = required.difference(data)
	unknown = set(data).difference(allowed)
	if missing or unknown:
		parts = []
		if missing:
			parts.append(f"missing fields: {', '.join(sorted(missing))}")
		if unknown:
			parts.append(f"unsupported fields: {', '.join(sorted(unknown))}")
		raise ValueError(f"{label} has {'; '.join(parts)}")
	return dict(data)


def _now() -> str:
	return datetime.now(timezone.utc).isoformat()


def _record_id(value: Any, field: str = "record_id") -> str:
	value = _non_empty(value, field, maximum=160)
	if not _SAFE_IDENTIFIER.fullmatch(value):
		raise ValueError(f"{field} must be an opaque identifier")
	return value


class ContentCatalogService:
	_RECORD_TYPE = "content"
	_FIELDS = {
		"content_id", "title", "description", "category", "subcategory", "format",
		"author_or_organisation", "source_ref", "source_verification_status",
		"source_verification_ref", "source_verified_at", "rights_review_ref",
		"rights_reviewed_at",
		"resource_url", "resource_ref",
		"language", "geographic_relevance", "age_suitability", "estimated_minutes",
		"tags", "keywords", "publication_date", "last_reviewed_at", "licence",
		"permissions", "evidence_refs", "editorial_review_status", "accessibility",
		"status", "availability_status", "duplicate_of",
	}
	_REQUIRED = {
		"content_id", "title", "description", "category", "format",
		"author_or_organisation", "source_ref", "language", "age_suitability",
		"source_verification_status", "licence", "permissions",
		"editorial_review_status", "accessibility",
	}

	def __init__(self, repository: RecommendationRepository):
		self.repository = repository

	def create(self, principal: TenantPrincipal, tenant_id: str, data: dict[str, Any]) -> dict[str, Any]:
		_authorize(principal, tenant_id, CONTENT_WRITE_SCOPE)
		record = self._validate(data)
		if record["content_id"] != _record_id(record["content_id"], "content_id"):
			raise ValueError("Invalid content_id")
		record.setdefault("subcategory", None)
		record.setdefault("resource_url", None)
		record.setdefault("resource_ref", None)
		record.setdefault("geographic_relevance", [])
		record.setdefault("estimated_minutes", None)
		record.setdefault("tags", [])
		record.setdefault("keywords", [])
		record.setdefault("publication_date", None)
		record.setdefault("last_reviewed_at", None)
		record.setdefault("evidence_refs", [])
		record.setdefault("status", "draft")
		record.setdefault("availability_status", "available")
		record.setdefault("duplicate_of", None)
		record["status"] = "draft"
		record["editorial_review_status"] = "pending"
		record["source_verification_status"] = "pending"
		record["source_verification_ref"] = None
		record["source_verified_at"] = None
		record["permissions"] = {
			"commercial_use": False, "redistribution": False,
			"platform_delivery": False, "training": False,
		}
		record["rights_review_ref"] = None
		record["rights_reviewed_at"] = None
		if not record["resource_url"] and not record["resource_ref"]:
			raise ValueError("resource_url or resource_ref is required")
		for current in self.repository.list(tenant_id, self._RECORD_TYPE, limit=500):
			if (current["title"].casefold() == record["title"].casefold()
					and current["source_ref"].casefold() == record["source_ref"].casefold()):
				raise ValueError(f"Duplicate content resource; existing content_id: {current['content_id']}")
		return self.repository.create(
			tenant_id, self._RECORD_TYPE, record["content_id"], None, record,
			actor_ref=principal.subject, retain_history=True,
		)

	def get(self, principal: TenantPrincipal, tenant_id: str, content_id: str) -> dict[str, Any]:
		_authorize(principal, tenant_id, CONTENT_READ_SCOPE)
		record = self.repository.get(tenant_id, self._RECORD_TYPE, _record_id(content_id, "content_id"))
		if record is None:
			raise ValueError("Content resource not found")
		if record["status"] != "active" or record["availability_status"] != "available":
			if not {CONTENT_WRITE_SCOPE, CONTENT_REVIEW_SCOPE}.intersection(principal.scopes):
				raise ValueError("Content resource not found")
		return record

	def update(
		self, principal: TenantPrincipal, tenant_id: str, content_id: str,
		data: dict[str, Any], expected_version: int,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, CONTENT_WRITE_SCOPE)
		record = self._validate(data)
		if record["content_id"] != content_id:
			raise ValueError("content_id cannot be changed")
		record.setdefault("subcategory", None)
		record.setdefault("resource_url", None)
		record.setdefault("resource_ref", None)
		record.setdefault("geographic_relevance", [])
		record.setdefault("estimated_minutes", None)
		record.setdefault("tags", [])
		record.setdefault("keywords", [])
		record.setdefault("publication_date", None)
		record.setdefault("last_reviewed_at", None)
		record.setdefault("evidence_refs", [])
		record.setdefault("availability_status", "available")
		record.setdefault("duplicate_of", None)
		current = self.repository.get(tenant_id, self._RECORD_TYPE, content_id)
		if current is None:
			raise ValueError("Content resource not found")
		record["status"] = "draft"
		record["editorial_review_status"] = "pending"
		record["last_reviewed_at"] = None
		record["source_verification_status"] = "pending"
		record["source_verification_ref"] = None
		record["source_verified_at"] = None
		record["permissions"] = {
			"commercial_use": False, "redistribution": False,
			"platform_delivery": False, "training": False,
		}
		record["rights_review_ref"] = None
		record["rights_reviewed_at"] = None
		return self.repository.update(
			tenant_id, self._RECORD_TYPE, content_id, record,
			expected_version=expected_version, actor_ref=principal.subject, retain_history=True,
		)

	def set_status(
		self, principal: TenantPrincipal, tenant_id: str, content_id: str,
		status: str, expected_version: int,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, CONTENT_REVIEW_SCOPE)
		if status not in {"approved", "active", "suspended", "archived", "draft"}:
			raise ValueError("Unsupported content lifecycle status")
		record = self.repository.get(tenant_id, self._RECORD_TYPE, content_id)
		if record is None:
			raise ValueError("Content resource not found")
		if status == "active":
			if record["status"] != "approved":
				raise ValueError("Content must be approved before activation")
			if record["editorial_review_status"] != "approved":
				raise ValueError("Only editorially approved content may be activated")
			if record["permissions"].get("commercial_use") is not True:
				raise ValueError("Explicit commercial-use permission is required")
			if record["permissions"].get("platform_delivery") is not True:
				raise ValueError("Explicit platform-delivery permission is required")
			if (record["source_verification_status"] != "verified"
					or not record.get("source_verification_ref") or not record.get("source_verified_at")):
				raise ValueError("Source verification must be approved before activation")
			if not record.get("rights_review_ref") or not record.get("rights_reviewed_at"):
				raise ValueError("Content usage rights must be reviewed before activation")
		if status == "approved":
			record["editorial_review_status"] = "approved"
			record["last_reviewed_at"] = _now()
		if status == "suspended":
			record["availability_status"] = "suspended"
		elif status == "active":
			record["availability_status"] = "available"
		record.pop("record_version", None)
		record.pop("created_at", None)
		record.pop("updated_at", None)
		record.pop("expires_at", None)
		record["status"] = status
		return self.repository.update(
			tenant_id, self._RECORD_TYPE, content_id, record,
			expected_version=expected_version, actor_ref=principal.subject, retain_history=True,
		)

	def set_source_verification(
		self, principal: TenantPrincipal, tenant_id: str, content_id: str,
		status: str, verification_ref: str, checked_at: str, expected_version: int,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, CONTENT_SOURCE_VERIFY_SCOPE)
		if status not in {"verified", "failed"}:
			raise ValueError("Source verification status must be verified or failed")
		record = self.repository.get(tenant_id, self._RECORD_TYPE, content_id)
		if record is None:
			raise ValueError("Content resource not found")
		_record_id(verification_ref, "verification_ref")
		_parse_aware_datetime(checked_at, "checked_at")
		for field in ("record_version", "created_at", "updated_at", "expires_at"):
			record.pop(field, None)
		record.update({
			"source_verification_status": status,
			"source_verification_ref": verification_ref,
			"source_verified_at": checked_at,
		})
		return self.repository.update(
			tenant_id, self._RECORD_TYPE, content_id, record,
			expected_version=expected_version, actor_ref=principal.subject, retain_history=True,
		)

	def set_rights(
		self, principal: TenantPrincipal, tenant_id: str, content_id: str,
		permissions: dict[str, bool], review_ref: str, reviewed_at: str,
		expected_version: int,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, CONTENT_RIGHTS_SCOPE)
		if not isinstance(permissions, dict) or set(permissions) != {
			"commercial_use", "redistribution", "platform_delivery", "training",
		} or any(not isinstance(value, bool) for value in permissions.values()):
			raise ValueError("All content permissions must be explicitly reviewed booleans")
		_record_id(review_ref, "review_ref")
		_parse_aware_datetime(reviewed_at, "reviewed_at")
		record = self.repository.get(tenant_id, self._RECORD_TYPE, content_id)
		if record is None:
			raise ValueError("Content resource not found")
		for field in ("record_version", "created_at", "updated_at", "expires_at"):
			record.pop(field, None)
		record.update({
			"permissions": permissions,
			"rights_review_ref": review_ref,
			"rights_reviewed_at": reviewed_at,
		})
		return self.repository.update(
			tenant_id, self._RECORD_TYPE, content_id, record,
			expected_version=expected_version, actor_ref=principal.subject, retain_history=True,
		)

	def search(
		self, principal: TenantPrincipal, tenant_id: str, *,
		query: str = "", category: str | None = None, format: str | None = None,
		language: str | None = None, age_group: str | None = None,
		geography: str | None = None, tag: str | None = None, limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		_authorize(principal, tenant_id, CONTENT_READ_SCOPE)
		if query and (not isinstance(query, str) or len(query) > 256):
			raise ValueError("query must be at most 256 characters")
		if category is not None and category not in _CONTENT_CATEGORIES:
			raise ValueError("Unknown content category")
		if format is not None and format not in _CONTENT_FORMATS:
			raise ValueError("Unsupported content format")
		records = self.repository.list(tenant_id, self._RECORD_TYPE, limit=limit)
		needle = query.casefold().strip()
		return tuple(record for record in records if
			record["status"] == "active"
			and record.get("availability_status") == "available"
			and record.get("editorial_review_status") == "approved"
			and record.get("permissions", {}).get("commercial_use") is True
			and record.get("permissions", {}).get("platform_delivery") is True
			and (not needle or needle in " ".join(
				[record["title"], record["description"], *record.get("keywords", []), *record.get("tags", [])]
			).casefold())
			and (category is None or record["category"] == category)
			and (format is None or record["format"] == format)
			and (language is None or record["language"].casefold() == language.casefold())
			and (age_group is None or age_group in record["age_suitability"])
			and (geography is None or not record.get("geographic_relevance")
				 or geography in record["geographic_relevance"])
			and (tag is None or tag in record.get("tags", []))
		)

	def related(
		self, principal: TenantPrincipal, tenant_id: str, content_id: str, limit: int = 20,
	) -> tuple[dict[str, Any], ...]:
		if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
			raise ValueError("limit must be between 1 and 100")
		current = self.get(principal, tenant_id, content_id)
		candidates = self.search(principal, tenant_id, category=current["category"], limit=500)
		return tuple(item for item in candidates if item["content_id"] != content_id)[:limit]

	def outdated(
		self, principal: TenantPrincipal, tenant_id: str, review_before: str,
		limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		_authorize(principal, tenant_id, CONTENT_REVIEW_SCOPE)
		cutoff = _parse_aware_datetime(review_before, "review_before")
		results = []
		for item in self.repository.list(tenant_id, self._RECORD_TYPE, limit=limit):
			reviewed = item.get("last_reviewed_at")
			if not reviewed:
				results.append(item)
				continue
			try:
				if _parse_aware_datetime(reviewed, "last_reviewed_at") < cutoff:
					results.append(item)
			except ValueError:
				results.append(item)
		return tuple(results)

	def set_availability(
		self, principal: TenantPrincipal, tenant_id: str, content_id: str,
		availability_status: str, expected_version: int,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, CONTENT_REVIEW_SCOPE)
		if availability_status not in {"available", "broken_link", "expired", "unavailable", "suspended"}:
			raise ValueError("Unsupported content availability status")
		record = self.repository.get(tenant_id, self._RECORD_TYPE, content_id)
		if record is None:
			raise ValueError("Content resource not found")
		for field in ("record_version", "created_at", "updated_at", "expires_at"):
			record.pop(field, None)
		record["availability_status"] = availability_status
		return self.repository.update(
			tenant_id, self._RECORD_TYPE, content_id, record,
			expected_version=expected_version, actor_ref=principal.subject, retain_history=True,
		)

	def browse_category(
		self, principal: TenantPrincipal, tenant_id: str, category: str, limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		return self.search(principal, tenant_id, category=category, limit=limit)

	def availability(
		self, principal: TenantPrincipal, tenant_id: str, content_id: str,
	) -> dict[str, Any]:
		record = self.get(principal, tenant_id, content_id)
		return {
			"content_id": content_id,
			"available": record["status"] == "active" and record["availability_status"] == "available",
			"status": record["status"],
			"availability_status": record["availability_status"],
		}

	@classmethod
	def _validate(cls, data: dict[str, Any]) -> dict[str, Any]:
		record = _object(data, cls._FIELDS, cls._REQUIRED, "content resource")
		_record_id(record["content_id"], "content_id")
		for field in ("title", "description", "author_or_organisation", "source_ref", "language"):
			_non_empty(record[field], field, maximum=4000 if field == "description" else 512)
		if record["source_verification_status"] not in {"pending", "verified", "failed"}:
			raise ValueError("Unsupported source_verification_status")
		if record.get("source_verification_ref") is not None:
			_record_id(record["source_verification_ref"], "source_verification_ref")
		if record.get("source_verified_at") is not None:
			_parse_aware_datetime(record["source_verified_at"], "source_verified_at")
		if record.get("rights_review_ref") is not None:
			_record_id(record["rights_review_ref"], "rights_review_ref")
		if record.get("rights_reviewed_at") is not None:
			_parse_aware_datetime(record["rights_reviewed_at"], "rights_reviewed_at")
		if record["category"] not in _CONTENT_CATEGORIES:
			raise ValueError("Unsupported content category")
		if record["format"] not in _CONTENT_FORMATS:
			raise ValueError("Unsupported content format")
		_string_list(record["age_suitability"], "age_suitability", required=True)
		for field in ("geographic_relevance", "tags", "keywords", "evidence_refs"):
			record.setdefault(field, [])
			_string_list(record[field], field)
		for field in ("resource_url", "resource_ref", "subcategory"):
			if record.get(field) is not None:
				_non_empty(record[field], field)
		if record.get("resource_url") is not None:
			parsed_url = urlparse(record["resource_url"])
			if parsed_url.scheme != "https" or not parsed_url.netloc:
				raise ValueError("resource_url must be an absolute HTTPS URL")
		for field in ("publication_date", "last_reviewed_at"):
			if record.get(field) is not None:
				_parse_date_or_datetime(record[field], field)
		if record.get("estimated_minutes") is not None:
			value = record["estimated_minutes"]
			if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1440:
				raise ValueError("estimated_minutes must be between 0 and 1440")
		if not isinstance(record["licence"], dict) or not record["licence"]:
			raise ValueError("licence must declare source terms")
		permissions = record["permissions"]
		if not isinstance(permissions, dict) or set(permissions).difference({
			"commercial_use", "redistribution", "platform_delivery", "training",
		}) or not {"commercial_use", "platform_delivery"}.issubset(permissions) or any(
			not isinstance(value, bool) for value in permissions.values()
		):
			raise ValueError("permissions must explicitly declare commercial_use and platform_delivery")
		if not isinstance(record["editorial_review_status"], str) or record["editorial_review_status"] not in {
			"pending", "approved", "rejected", "expired",
		}:
			raise ValueError("Unsupported editorial_review_status")
		if not isinstance(record["accessibility"], dict):
			raise ValueError("accessibility must be an object")
		return record


def _parse_date_or_datetime(value: Any, field: str) -> None:
	if not isinstance(value, str):
		raise ValueError(f"{field} must be an ISO date or datetime")
	try:
		try:
			date.fromisoformat(value)
		except ValueError:
			parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
			if parsed.tzinfo is None or parsed.utcoffset() is None:
				raise ValueError
	except ValueError as error:
		raise ValueError(f"{field} must be an ISO date or timezone-aware datetime") from error


def _parse_aware_datetime(value: Any, field: str) -> datetime:
	if not isinstance(value, str):
		raise ValueError(f"{field} must be a timezone-aware ISO datetime")
	try:
		parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
	except ValueError as error:
		raise ValueError(f"{field} must be a timezone-aware ISO datetime") from error
	if parsed.tzinfo is None or parsed.utcoffset() is None:
		raise ValueError(f"{field} must be a timezone-aware ISO datetime")
	return parsed.astimezone(timezone.utc)


class CopingToolsService:
	"""Consent-gated private activities; journal content is never exposed to other modules."""

	def __init__(
		self, repository: RecommendationRepository, consent_verifier: ConsentVerifier,
		*, default_retention_days: int | None = None,
		retention_policy: DataRetentionPolicy | None = None,
	):
		if default_retention_days is not None and (
			not isinstance(default_retention_days, int)
			or isinstance(default_retention_days, bool)
			or default_retention_days < 1
		):
			raise ValueError("default_retention_days must be positive")
		self.repository = repository
		self.consent_verifier = consent_verifier
		self.default_retention_days = default_retention_days
		validate_retention_policy(retention_policy)
		self.retention_policy = retention_policy
		self._registered_tools = set(_ALLOWED_TOOL_TYPES)

	def register_tool(self, principal: TenantPrincipal, tenant_id: str, tool_type: str) -> None:
		_authorize(principal, tenant_id, COPING_WRITE_SCOPE)
		if not isinstance(tool_type, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", tool_type):
			raise ValueError("tool_type must be a lowercase identifier")
		if tool_type in self._registered_tools:
			raise ValueError(f"Tool type is already registered: {tool_type}")
		self._registered_tools.add(tool_type)

	def available_tools(self, principal: TenantPrincipal, tenant_id: str) -> tuple[str, ...]:
		_authorize(principal, tenant_id, COPING_READ_SCOPE)
		return tuple(sorted(self._registered_tools))

	def create_journal_entry(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, data: dict[str, Any],
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, COPING_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, _record_id(subject_ref, "subject_ref"),
			consent_ref, DATA_PURPOSE_JOURNAL)
		record = _object(data, {"title", "text", "prompt_ref", "mood_association"}, {"text"}, "journal entry")
		text = _non_empty(record["text"], "text", maximum=20_000)
		if record.get("title") is not None:
			record["title"] = _non_empty(record["title"], "title", maximum=200)
		if record.get("prompt_ref") is not None:
			_record_id(record["prompt_ref"], "prompt_ref")
		if record.get("mood_association") is not None and record["mood_association"] not in {
			"calm", "stressed", "sad", "angry", "hopeful", "mixed", "not_reported",
		}:
			raise ValueError("mood_association must be a non-diagnostic supported label")
		record.update({
			"entry_id": str(uuid.uuid4()), "subject_ref": subject_ref,
			"entry_type": "journal", "text": text, "created_at": _now(),
		})
		return self._create_private(
			principal, tenant_id, "journal_entry", record["entry_id"], subject_ref,
			record, DATA_PURPOSE_JOURNAL, consent_ref,
		)

	def create_journal_prompt(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, prompt: str, category: str = "reflection",
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, COPING_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_JOURNAL)
		_non_empty(prompt, "prompt", maximum=500)
		_non_empty(category, "category", maximum=80)
		prompt_id = str(uuid.uuid4())
		return self._create_private(
			principal, tenant_id, "journal_prompt", prompt_id, subject_ref,
			{"prompt_id": prompt_id, "subject_ref": subject_ref, "prompt": prompt,
			 "category": category, "created_at": _now()},
			DATA_PURPOSE_JOURNAL, consent_ref,
		)

	def list_journal_prompts(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		_authorize(principal, tenant_id, COPING_READ_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_JOURNAL)
		return self.repository.list(tenant_id, "journal_prompt", owner_ref=subject_ref, limit=limit)

	def get_private_record(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, record_type: str, record_id: str,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, COPING_READ_SCOPE)
		purposes = {
			"journal_entry": DATA_PURPOSE_JOURNAL, "journal_prompt": DATA_PURPOSE_JOURNAL,
			"gratitude_entry": DATA_PURPOSE_GRATITUDE, "gratitude_prompt": DATA_PURPOSE_GRATITUDE,
			"gratitude_goal": DATA_PURPOSE_GRATITUDE, "habit": DATA_PURPOSE_COPING,
			"breathing_session": DATA_PURPOSE_COPING,
		}
		if record_type not in purposes:
			raise ValueError("Unsupported private record type")
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, purposes[record_type])
		record = self.repository.get(
			tenant_id, record_type, _record_id(record_id), owner_ref=subject_ref,
		)
		if record is None:
			raise ValueError("Private record not found")
		return record

	def journal_history(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		_authorize(principal, tenant_id, COPING_READ_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_JOURNAL)
		return self.repository.list(tenant_id, "journal_entry", owner_ref=subject_ref, limit=limit)

	def update_journal_entry(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str, consent_ref: str,
		entry_id: str, data: dict[str, Any], expected_version: int,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, COPING_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_JOURNAL)
		record = _object(data, {"title", "text", "prompt_ref", "mood_association"}, {"text"}, "journal entry")
		_non_empty(record["text"], "text", maximum=20_000)
		if record.get("title") is not None:
			_non_empty(record["title"], "title", maximum=200)
		if record.get("prompt_ref") is not None:
			_record_id(record["prompt_ref"], "prompt_ref")
		if record.get("mood_association") is not None and record["mood_association"] not in {
			"calm", "stressed", "sad", "angry", "hopeful", "mixed", "not_reported",
		}:
			raise ValueError("Unsupported non-diagnostic mood association")
		current = self.repository.get(tenant_id, "journal_entry", _record_id(entry_id), owner_ref=subject_ref)
		if current is None:
			raise ValueError("Journal entry not found")
		record.update({
			"entry_id": entry_id, "subject_ref": subject_ref, "entry_type": "journal",
			"created_at": current["created_at"],
		})
		return self.repository.update(
			tenant_id, "journal_entry", entry_id, record, expected_version=expected_version,
			actor_ref=principal.subject, owner_ref=subject_ref,
			expires_at=self._expiry(),
		)

	def delete_private_record(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		record_type: str, record_id: str,
	) -> bool:
		_authorize(principal, tenant_id, COPING_WRITE_SCOPE)
		if record_type not in {
			"journal_entry", "journal_prompt", "gratitude_entry", "gratitude_prompt",
			"gratitude_goal", "habit", "breathing_session",
		}:
			raise ValueError("Unsupported private record type")
		_record_id(subject_ref, "subject_ref")
		return self.repository.delete(
			tenant_id, record_type, _record_id(record_id), actor_ref=principal.subject,
			owner_ref=subject_ref,
		)

	def create_gratitude_entry(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, data: dict[str, Any],
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, COPING_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_GRATITUDE)
		record = _object(data, {"items", "prompt_ref", "reflection"}, {"items"}, "gratitude entry")
		items = _string_list(record["items"], "items", required=True)
		if len(items) > 20 or any(len(item) > 2000 for item in items):
			raise ValueError("gratitude entries allow at most 20 items of 2000 characters each")
		if record.get("prompt_ref") is not None:
			_record_id(record["prompt_ref"], "prompt_ref")
		if record.get("reflection") is not None:
			_non_empty(record["reflection"], "reflection", maximum=5000)
		record.update({
			"entry_id": str(uuid.uuid4()), "subject_ref": subject_ref,
			"entry_type": "gratitude", "created_at": _now(),
		})
		return self._create_private(
			principal, tenant_id, "gratitude_entry", record["entry_id"], subject_ref,
			record, DATA_PURPOSE_GRATITUDE, consent_ref,
		)

	def gratitude_history(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		_authorize(principal, tenant_id, COPING_READ_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_GRATITUDE)
		return self.repository.list(tenant_id, "gratitude_entry", owner_ref=subject_ref, limit=limit)

	def create_gratitude_prompt(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, prompt: str,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, COPING_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_GRATITUDE)
		_non_empty(prompt, "prompt", maximum=500)
		prompt_id = str(uuid.uuid4())
		return self._create_private(
			principal, tenant_id, "gratitude_prompt", prompt_id, subject_ref,
			{"prompt_id": prompt_id, "subject_ref": subject_ref, "prompt": prompt, "created_at": _now()},
			DATA_PURPOSE_GRATITUDE, consent_ref,
		)

	def list_gratitude_prompts(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		_authorize(principal, tenant_id, COPING_READ_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_GRATITUDE)
		return self.repository.list(tenant_id, "gratitude_prompt", owner_ref=subject_ref, limit=limit)

	def set_gratitude_goal(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, goal: str, reminder_local_time: str | None = None,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, COPING_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_GRATITUDE)
		_non_empty(goal, "goal", maximum=300)
		if reminder_local_time is not None and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", reminder_local_time):
			raise ValueError("reminder_local_time must be HH:MM; delivery is not provided by PAMHA")
		record_id = str(uuid.uuid4())
		data = {
			"goal_id": record_id, "subject_ref": subject_ref, "goal": goal,
			"reminder_local_time": reminder_local_time, "created_at": _now(),
			"reminder_delivery": "not_configured",
		}
		return self._create_private(
			principal, tenant_id, "gratitude_goal", record_id, subject_ref,
			data, DATA_PURPOSE_GRATITUDE, consent_ref,
		)

	def start_breathing_session(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, config: dict[str, Any],
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, COPING_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_COPING)
		data = _object(
			config, {"inhale_seconds", "exhale_seconds", "hold_seconds", "duration_seconds"},
			{"inhale_seconds", "exhale_seconds", "duration_seconds"}, "breathing configuration",
		)
		inhale = _bounded_int(data["inhale_seconds"], "inhale_seconds", 1, 10)
		exhale = _bounded_int(data["exhale_seconds"], "exhale_seconds", 1, 12)
		hold = _bounded_int(data.get("hold_seconds", 0), "hold_seconds", 0, 5)
		duration = _bounded_int(data["duration_seconds"], "duration_seconds", 30, 900)
		if inhale + hold + exhale > 20:
			raise ValueError("Breathing cycle must not exceed 20 seconds")
		session_id = str(uuid.uuid4())
		record = {
			"session_id": session_id, "subject_ref": subject_ref, "inhale_seconds": inhale,
			"exhale_seconds": exhale, "hold_seconds": hold, "duration_seconds": duration,
			"status": "started", "started_at": _now(), "completed_at": None,
			"user_feedback": None,
			"safety_guidance": "Use a comfortable pace, do not force or strain, and stop if uncomfortable. This is not treatment.",
		}
		return self._create_private(
			principal, tenant_id, "breathing_session", session_id, subject_ref,
			record, DATA_PURPOSE_COPING, consent_ref,
		)

	def complete_breathing_session(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str, consent_ref: str,
		session_id: str, feedback: str | None = None,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, COPING_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_COPING)
		record = self.repository.get(tenant_id, "breathing_session", session_id, owner_ref=subject_ref)
		if record is None or record["status"] != "started":
			raise ValueError("Active breathing session not found")
		expected_version = record["record_version"]
		if feedback is not None and feedback not in {"comfortable", "neutral", "uncomfortable"}:
			raise ValueError("Unsupported non-sensitive breathing feedback")
		record.update({"status": "completed", "completed_at": _now(), "user_feedback": feedback})
		for field in ("record_version", "created_at", "updated_at", "expires_at"):
			record.pop(field, None)
		return self.repository.update(
			tenant_id, "breathing_session", session_id, record,
			expected_version=expected_version, actor_ref=principal.subject,
			owner_ref=subject_ref, expires_at=self._expiry(),
		)

	def create_habit(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, data: dict[str, Any],
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, COPING_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_COPING)
		record = _object(
			data, {"name", "category", "target_per_week", "reminder_local_time"},
			{"name", "category", "target_per_week"}, "habit",
		)
		_non_empty(record["name"], "name", maximum=160)
		_non_empty(record["category"], "category", maximum=80)
		record["target_per_week"] = _bounded_int(record["target_per_week"], "target_per_week", 1, 7)
		if record.get("reminder_local_time") is not None and not re.fullmatch(
			r"(?:[01]\d|2[0-3]):[0-5]\d", record["reminder_local_time"]
		):
			raise ValueError("reminder_local_time must be HH:MM; delivery is not provided by PAMHA")
		habit_id = str(uuid.uuid4())
		record.update({
			"habit_id": habit_id, "subject_ref": subject_ref, "completion_dates": [],
			"created_at": _now(), "reminder_delivery": "not_configured",
		})
		return self._create_private(
			principal, tenant_id, "habit", habit_id, subject_ref,
			record, DATA_PURPOSE_COPING, consent_ref,
		)

	def complete_habit(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, habit_id: str, completed_on: str,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, COPING_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_COPING)
		try:
			date.fromisoformat(completed_on)
		except (TypeError, ValueError) as error:
			raise ValueError("completed_on must be an ISO date") from error
		record = self.repository.get(tenant_id, "habit", habit_id, owner_ref=subject_ref)
		if record is None:
			raise ValueError("Habit not found")
		dates = set(record["completion_dates"])
		dates.add(completed_on)
		record["completion_dates"] = sorted(dates)
		expected_version = record.pop("record_version")
		for field in ("created_at", "updated_at", "expires_at"):
			record.pop(field, None)
		weeks = {date.fromisoformat(item).isocalendar()[:2] for item in dates}
		current_streak = _current_week_streak(weeks, date.fromisoformat(completed_on))
		record["progress_summary"] = {
			"completion_count": len(dates), "active_week_count": len(weeks),
			"current_week_streak": current_streak,
		}
		return self.repository.update(
			tenant_id, "habit", habit_id, record,
			expected_version=expected_version, actor_ref=principal.subject,
			owner_ref=subject_ref, expires_at=self._expiry(),
		)

	def habit_history(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		_authorize(principal, tenant_id, COPING_READ_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_COPING)
		return self.repository.list(tenant_id, "habit", owner_ref=subject_ref, limit=limit)

	def update_habit(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, habit_id: str, data: dict[str, Any], expected_version: int,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, COPING_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_COPING)
		record = _object(
			data, {"name", "category", "target_per_week", "reminder_local_time"},
			{"name", "category", "target_per_week"}, "habit",
		)
		_non_empty(record["name"], "name", maximum=160)
		_non_empty(record["category"], "category", maximum=80)
		record["target_per_week"] = _bounded_int(record["target_per_week"], "target_per_week", 1, 7)
		if record.get("reminder_local_time") is not None and not re.fullmatch(
			r"(?:[01]\d|2[0-3]):[0-5]\d", record["reminder_local_time"]
		):
			raise ValueError("reminder_local_time must be HH:MM; delivery is not provided by PAMHA")
		current = self.repository.get(tenant_id, "habit", habit_id, owner_ref=subject_ref)
		if current is None:
			raise ValueError("Habit not found")
		record.update({
			"habit_id": habit_id, "subject_ref": subject_ref,
			"completion_dates": current["completion_dates"], "created_at": current["created_at"],
			"reminder_delivery": "not_configured",
		})
		if "progress_summary" in current:
			record["progress_summary"] = current["progress_summary"]
		return self.repository.update(
			tenant_id, "habit", habit_id, record, expected_version=expected_version,
			actor_ref=principal.subject, owner_ref=subject_ref, expires_at=self._expiry(),
		)

	def _create_private(
		self, principal: TenantPrincipal, tenant_id: str, record_type: str,
		record_id: str, subject_ref: str, data: dict[str, Any], purpose: str, consent_ref: str,
	) -> dict[str, Any]:
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, purpose)
		return self.repository.create(
			tenant_id, record_type, record_id, subject_ref, data,
			actor_ref=principal.subject, expires_at=self._expiry(),
		)

	def _expiry(self) -> datetime | None:
		return retention_expiry(
			self.retention_policy,
			"user_generated_content",
			override_days=self.default_retention_days,
		)


def _bounded_int(value: Any, field: str, minimum: int, maximum: int) -> int:
	if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
		raise ValueError(f"{field} must be an integer between {minimum} and {maximum}")
	return value


def _current_week_streak(weeks: set[tuple[int, int]], completed_on: date) -> int:
	current = completed_on.isocalendar()[:2]
	streak = 0
	while current in weeks:
		streak += 1
		monday = date.fromisocalendar(current[0], current[1], 1) - timedelta(days=7)
		current = monday.isocalendar()[:2]
	return streak


class ProfessionalHelpService:
	def __init__(
		self, repository: RecommendationRepository, consent_verifier: ConsentVerifier,
		verification_lookup: ProfessionalVerificationLookup | None = None,
		booking_provider: BookingProvider | None = None,
		safety_authorizer: SafetyEscalationAuthorizer | None = None,
		handoff_provider: HumanHandoffProvider | None = None,
		facilitator_eligibility: FacilitatorEligibilityLookup | None = None,
		*, retention_policy: DataRetentionPolicy | None = None,
	):
		self.repository = repository
		self.consent_verifier = consent_verifier
		self.verification_lookup = verification_lookup
		self.booking_provider = booking_provider
		self.safety_authorizer = safety_authorizer
		self.handoff_provider = handoff_provider
		self.facilitator_eligibility = facilitator_eligibility
		validate_retention_policy(retention_policy)
		self.retention_policy = retention_policy

	def add_professional(
		self, principal: TenantPrincipal, tenant_id: str, record: dict[str, Any],
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, PROFESSIONAL_WRITE_SCOPE)
		required = {
			"professional_ref", "display_name", "category", "specialisations",
			"jurisdiction", "verification_status", "verification_source",
			"verification_checked_at", "service_modes", "languages", "services",
			"directory_status",
		}
		data = _object(
			record, required | {"qualifications", "location_ref", "availability_ref", "consultation_preferences",
				"verification_expires_at", "supported_populations"}, required, "professional record",
		)
		_record_id(data["professional_ref"], "professional_ref")
		for field in ("display_name", "category", "jurisdiction", "verification_source"):
			_non_empty(data[field], field)
		for field in ("specialisations", "service_modes", "languages", "services"):
			_string_list(data[field], field)
		data.setdefault("supported_populations", [])
		_string_list(data["supported_populations"], "supported_populations")
		if not set(data["supported_populations"]).issubset({"children", "adolescents", "adults", "all_ages"}):
			raise ValueError("supported_populations contains an unsupported population")
		if not set(data["service_modes"]).issubset({"online", "in_person"}):
			raise ValueError("service_modes must be online and/or in_person")
		if data["verification_status"] not in _PROFESSIONAL_STATUSES:
			raise ValueError("Unsupported professional verification status")
		if data["verification_status"] == "verified":
			if "recommendations:professionals:verification:import" not in principal.scopes:
				raise PermissionError("Only an authorized verification integration may submit verified status")
			if data["verification_source"] not in {"pamha_verify", "authorized_external_verifier"}:
				raise ValueError("Only PAMHA-Verify or an authorized verifier can establish verified status")
			_parse_aware_datetime(data["verification_checked_at"], "verification_checked_at")
			if not data.get("verification_expires_at"):
				raise ValueError("Verified records require a verification expiry")
			_parse_aware_datetime(data["verification_expires_at"], "verification_expires_at")
		if data["directory_status"] not in {"active", "suspended", "archived"}:
			raise ValueError("Unsupported directory_status")
		data.setdefault("qualifications", [])
		data.setdefault("consultation_preferences", [])
		for optional in ("location_ref", "availability_ref"):
			if data.get(optional) is not None:
				_record_id(data[optional], optional)
		return self.repository.create(
			tenant_id, "professional", data["professional_ref"], None, data,
			actor_ref=principal.subject, retain_history=True,
		)

	def search_professionals(
		self, principal: TenantPrincipal, tenant_id: str, *,
		category: str | None = None, specialisation: str | None = None,
		language: str | None = None, geography: str | None = None,
		service_mode: str | None = None, limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		_authorize(principal, tenant_id, PROFESSIONAL_READ_SCOPE)
		items = self.repository.list(tenant_id, "professional", limit=limit)
		results = []
		for item in items:
			verification = self._verification_details(tenant_id, item)
			status = verification["status"]
			if status != "verified" or item["directory_status"] != "active":
				continue
			verified_specialisations = verification["verified_specialisations"]
			if category is not None and item["category"] != category:
				continue
			if specialisation is not None and specialisation not in verified_specialisations:
				continue
			if language is not None and language.casefold() not in {x.casefold() for x in item["languages"]}:
				continue
			if geography is not None and item.get("location_ref") != geography:
				continue
			if service_mode is not None and service_mode not in item["service_modes"]:
				continue
			item["current_verification_status"] = status
			item["verified_qualifications"] = verification["verified_qualifications"]
			item["verified_specialisations"] = verified_specialisations
			item["verified_registration"] = verification["registration"]
			results.append(item)
		return tuple(results)

	def verification_status(
		self, principal: TenantPrincipal, tenant_id: str, professional_ref: str,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, PROFESSIONAL_READ_SCOPE)
		professional = self.repository.get(tenant_id, "professional", _record_id(professional_ref),)
		if professional is None:
			raise ValueError("Professional record not found")
		result = {
			"professional_ref": professional_ref,
			"status": self._current_verification(tenant_id, professional),
			"verification_source": professional["verification_source"],
			"checked_at": professional.get("verification_checked_at"),
			"expires_at": professional.get("verification_expires_at"),
		}
		return result

	def match(
		self, principal: TenantPrincipal, tenant_id: str, *, needs: tuple[str, ...],
		consent_ref: str, subject_ref: str, language: str | None = None,
		geography: str | None = None, service_mode: str | None = None, limit: int = 10,
	) -> tuple[dict[str, Any], ...]:
		_authorize(principal, tenant_id, PROFESSIONAL_READ_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_PROFESSIONAL_PREPARATION)
		if not isinstance(needs, tuple) or any(not isinstance(item, str) or not item.strip() for item in needs):
			raise ValueError("needs must be a tuple of user-stated support needs")
		matches = []
		for professional in self.search_professionals(
			principal, tenant_id, language=language, geography=geography,
			service_mode=service_mode, limit=500,
		):
			availability = self.current_availability(
				principal, tenant_id, professional["professional_ref"],
			)
			if not availability["available"]:
				continue
			factors = []
			if not needs or set(needs).intersection(professional["verified_specialisations"]):
				if needs:
					factors.append("user_stated_specialisation")
				if language:
					factors.append("language_preference")
				if geography:
					factors.append("location_preference")
				if service_mode:
					factors.append("consultation_format_preference")
				factors.append("current_availability")
				matches.append({
					"professional_ref": professional["professional_ref"],
					"display_name": professional["display_name"],
					"matching_factors": factors,
					"verification_status": "verified",
					"availability_checked_at": availability["checked_at"],
					"available_slot_count": availability["future_slot_count"],
					"choice_note": "This is a preference-based discovery result, not a clinical-fit determination.",
				})
				if len(matches) >= limit:
					break
		return tuple(matches)

	def create_preparation(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, data: dict[str, Any],
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, PROFESSIONAL_WRITE_SCOPE)
		_consent(
			self.consent_verifier, tenant_id, subject_ref, consent_ref,
			DATA_PURPOSE_PROFESSIONAL_PREPARATION,
		)
		record = _object(
			data, {"concerns", "questions", "goals", "discussion_notes", "selected_share_fields"},
			set(), "preparation record",
		)
		for field in ("concerns", "questions", "goals", "discussion_notes"):
			if field in record:
				_string_list(record[field], field)
				if any(len(item) > 2000 for item in record[field]):
					raise ValueError(f"{field} entries must be at most 2000 characters")
		_string_list(record.get("selected_share_fields", []), "selected_share_fields")
		if set(record.get("selected_share_fields", [])).difference({
			"concerns", "questions", "goals", "discussion_notes",
		}):
			raise ValueError("selected_share_fields contains unsupported fields")
		preparation_id = str(uuid.uuid4())
		record.update({
			"preparation_id": preparation_id, "subject_ref": subject_ref,
			"created_at": _now(), "shared": False,
		})
		return self._create_private(
			principal, tenant_id, "preparation", preparation_id, subject_ref,
			record, DATA_PURPOSE_PROFESSIONAL_PREPARATION, consent_ref,
		)

	def get_preparation(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, preparation_id: str,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, PROFESSIONAL_READ_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref,
			DATA_PURPOSE_PROFESSIONAL_PREPARATION)
		record = self.repository.get(tenant_id, "preparation", preparation_id, owner_ref=subject_ref)
		if record is None:
			raise ValueError("Preparation record not found")
		return record

	def prepare_share(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, share_consent_ref: str, preparation_id: str,
		selected_fields: tuple[str, ...],
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, PROFESSIONAL_READ_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref,
			DATA_PURPOSE_PROFESSIONAL_PREPARATION)
		_consent(self.consent_verifier, tenant_id, subject_ref, share_consent_ref,
			DATA_PURPOSE_PROFESSIONAL_SHARE)
		record = self.get_preparation(principal, tenant_id, subject_ref, consent_ref, preparation_id)
		if not isinstance(selected_fields, tuple) or not selected_fields:
			raise ValueError("Explicit user selection of fields to share is required")
		allowed = {"concerns", "questions", "goals", "discussion_notes"}
		if set(selected_fields).difference(allowed):
			raise ValueError("Unsupported preparation share field")
		return {
			"preparation_id": preparation_id,
			"share_payload": {field: record.get(field, []) for field in selected_fields},
			"requires_explicit_confirmation": True,
			"transmitted": False,
		}

	def create_referral(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, destination_ref: str, reason_code: str,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, REFERRAL_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_REFERRAL)
		referral_id = str(uuid.uuid4())
		record = {
			"referral_id": referral_id, "subject_ref": subject_ref,
			"destination_ref": _record_id(destination_ref, "destination_ref"),
			"reason_code": _non_empty(reason_code, "reason_code", maximum=80),
			"status": "requested", "consent_confirmed": True,
			"requested_at": _now(), "external_ref": None,
			"status_confirmation_ref": None,
		}
		return self._create_private(
			principal, tenant_id, "referral", referral_id, subject_ref,
			record, DATA_PURPOSE_REFERRAL, consent_ref,
		)

	def update_referral_status(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, referral_id: str, status: str, expected_version: int,
		confirmation_ref: str | None = None,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, REFERRAL_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_REFERRAL)
		if status not in _REFERRAL_STATUSES:
			raise ValueError("Unsupported referral status")
		record = self.repository.get(tenant_id, "referral", referral_id, owner_ref=subject_ref)
		if record is None:
			raise ValueError("Referral not found")
		current = record["status"]
		transitions = {
			"requested": {"destination_acknowledged", "cancelled", "rejected"},
			"destination_acknowledged": {"appointment_confirmed", "cancelled", "rejected"},
			"appointment_confirmed": {"completed", "cancelled"},
		}
		if status not in transitions.get(current, set()):
			raise ValueError("Referral status transition is not permitted")
		if status in {"destination_acknowledged", "appointment_confirmed", "completed"}:
			_authorize(principal, tenant_id, PROFESSIONAL_WRITE_SCOPE)
			record["status_confirmation_ref"] = _record_id(confirmation_ref, "confirmation_ref")
		record["status"] = status
		record["updated_at_local"] = _now()
		for field in ("record_version", "created_at", "updated_at", "expires_at"):
			record.pop(field, None)
		return self.repository.update(
			tenant_id, "referral", referral_id, record, expected_version=expected_version,
			actor_ref=principal.subject, owner_ref=subject_ref,
		)

	def request_booking(
		self, principal: TenantPrincipal, tenant_id: str,
		professional_ref: str, subject_ref: str, consent_ref: str, slot_ref: str,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, PROFESSIONAL_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_REFERRAL)
		if self.booking_provider is None:
			raise RuntimeError("Appointment booking provider is not configured")
		response = self.booking_provider.request_booking(
			tenant_id, _record_id(professional_ref, "professional_ref"),
			_record_id(subject_ref, "subject_ref"), _record_id(slot_ref, "slot_ref"),
		)
		if not isinstance(response, dict) or response.get("status") not in {"confirmed", "pending", "rejected"}:
			raise RuntimeError("Booking provider returned an invalid response")
		if response["status"] == "confirmed" and not response.get("booking_ref"):
			raise RuntimeError("Confirmed bookings require a provider booking reference")
		return response

	def booking_availability(
		self, principal: TenantPrincipal, tenant_id: str, professional_ref: str,
	) -> tuple[dict[str, Any], ...]:
		_authorize(principal, tenant_id, PROFESSIONAL_READ_SCOPE)
		if self.booking_provider is None:
			raise RuntimeError("Appointment booking provider is not configured")
		return self.booking_provider.availability(
			tenant_id, _record_id(professional_ref, "professional_ref"),
		)

	def current_availability(
		self, principal: TenantPrincipal, tenant_id: str, professional_ref: str,
	) -> dict[str, Any]:
		slots = self.booking_availability(principal, tenant_id, professional_ref)
		if not isinstance(slots, (tuple, list)):
			raise RuntimeError("Booking provider returned invalid availability")
		now = datetime.now(timezone.utc)
		future_slots = []
		for slot in slots:
			if not isinstance(slot, dict):
				continue
			try:
				_record_id(slot.get("slot_ref"), "slot_ref")
				starts_at = _parse_aware_datetime(slot.get("starts_at"), "starts_at")
			except (TypeError, ValueError):
				continue
			if starts_at > now:
				future_slots.append(slot)
		return {
			"available": bool(future_slots),
			"checked_at": now.isoformat(),
			"future_slot_count": len(future_slots),
		}

	def cancel_booking(
		self, principal: TenantPrincipal, tenant_id: str, booking_ref: str,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, PROFESSIONAL_WRITE_SCOPE)
		if self.booking_provider is None:
			raise RuntimeError("Appointment booking provider is not configured")
		return self.booking_provider.cancel_booking(tenant_id, _record_id(booking_ref, "booking_ref"))

	def booking_status(
		self, principal: TenantPrincipal, tenant_id: str, booking_ref: str,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, PROFESSIONAL_READ_SCOPE)
		if self.booking_provider is None:
			raise RuntimeError("Appointment booking provider is not configured")
		return self.booking_provider.booking_status(tenant_id, _record_id(booking_ref, "booking_ref"))

	def escalate(
		self, principal: TenantPrincipal, tenant_id: str, *,
		trigger_ref: str, category: str, destination_ref: str,
		user_ref: str | None = None, consent_ref: str | None = None,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, "recommendations:safety:escalate")
		if self.safety_authorizer is None or self.handoff_provider is None:
			raise RuntimeError("Safety authorization and human handoff providers must be configured")
		authorization = self.safety_authorizer.authorize(
			tenant_id, _record_id(trigger_ref, "trigger_ref"),
			_non_empty(category, "category", maximum=80),
			_record_id(destination_ref, "destination_ref"),
		)
		if not isinstance(authorization, dict) or authorization.get("authorized") is not True:
			raise PermissionError("PAMHA-Safety did not authorize this escalation")
		if not authorization.get("safety_decision_ref"):
			raise RuntimeError("Safety authorization lacks an auditable decision reference")
		if user_ref is not None:
			_consent(self.consent_verifier, tenant_id, user_ref, consent_ref or "", DATA_PURPOSE_REFERRAL)
		dispatch = self.handoff_provider.submit(tenant_id, {
			"trigger_ref": trigger_ref,
			"category": category,
			"destination_ref": destination_ref,
			"safety_decision_ref": authorization["safety_decision_ref"],
			"user_ref": user_ref,
		})
		if not isinstance(dispatch, dict) or dispatch.get("status") not in {"submitted", "acknowledged", "rejected"}:
			raise RuntimeError("Human handoff provider returned an invalid response")
		return {
			"handoff_ref": dispatch.get("handoff_ref"),
			"status": dispatch["status"],
			"human_acknowledged": dispatch["status"] == "acknowledged",
			"message": "A human response is not guaranteed unless the provider confirms acknowledgement.",
		}

	def _verification_details(self, tenant_id: str, professional: dict[str, Any]) -> dict[str, Any]:
		if self.verification_lookup is None:
			return {"status": "pending_verification"}
		try:
			result = self.verification_lookup.status_for(
				tenant_id, professional["professional_ref"], professional["jurisdiction"],
			)
		except Exception as error:  # noqa: BLE001 - verification lookup failures must remain pending, never verified.
			_LOGGER.error(
				"Professional verification lookup failed",
				extra={"error_type": type(error).__name__},
			)
			return {"status": "pending_verification"}
		if not isinstance(result, dict) or result.get("status") not in _PROFESSIONAL_STATUSES:
			return {"status": "pending_verification"}
		status = result["status"]
		if status == "licence_expired":
			return {"status": "expired"}
		if status == "verified":
			if result.get("verification_source") not in {"pamha_verify", "authorized_external_verifier"}:
				return {"status": "pending_verification"}
			try:
				checked = _parse_aware_datetime(result["checked_at"], "checked_at")
				expires = _parse_aware_datetime(result["expires_at"], "expires_at")
			except (KeyError, TypeError, ValueError):
				return {"status": "pending_verification"}
			now = datetime.now(timezone.utc)
			if expires <= now or checked > now:
				return {"status": "expired"}
			qualifications = result.get("verified_qualifications")
			specialisations = result.get("verified_specialisations")
			registration_required = result.get("registration_required")
			if (
				not isinstance(qualifications, list) or not qualifications
				or any(not isinstance(item, str) or not item.strip() for item in qualifications)
				or not isinstance(specialisations, list)
				or any(not isinstance(item, str) or not item.strip() for item in specialisations)
				or not isinstance(registration_required, bool)
			):
				return {"status": "pending_verification"}
			registration = {
				"required": registration_required,
				"status": "not_required",
				"authority": None,
				"reference": None,
			}
			if registration_required and (
				result.get("registration_status") != "verified"
				or not isinstance(result.get("registration_authority"), str)
				or not result["registration_authority"].strip()
				or not isinstance(result.get("registration_ref"), str)
				or not result["registration_ref"].strip()
			):
				return {"status": "pending_verification"}
			if registration_required:
				registration.update({
					"status": "verified",
					"authority": result["registration_authority"].strip(),
					"reference": result["registration_ref"].strip(),
				})
			return {
				"status": "verified",
				"verified_qualifications": tuple(dict.fromkeys(item.strip() for item in qualifications)),
				"verified_specialisations": tuple(dict.fromkeys(item.strip() for item in specialisations)),
				"registration": registration,
			}
		return {"status": status}

	def _current_verification(self, tenant_id: str, professional: dict[str, Any]) -> str:
		return self._verification_details(tenant_id, professional)["status"]

	def _create_private(
		self, principal: TenantPrincipal, tenant_id: str, record_type: str,
		record_id: str, subject_ref: str, data: dict[str, Any], purpose: str, consent_ref: str,
	) -> dict[str, Any]:
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, purpose)
		return self.repository.create(
			tenant_id, record_type, record_id, subject_ref, data,
			actor_ref=principal.subject,
			expires_at=retention_expiry(self.retention_policy, "professional_support_records"),
		)


class SupportGroupsService:
	def __init__(
		self, repository: RecommendationRepository, consent_verifier: ConsentVerifier,
		facilitator_eligibility: FacilitatorEligibilityLookup | None = None,
		community_safety: CommunitySafetyLookup | None = None,
		*, retention_policy: DataRetentionPolicy | None = None,
	):
		self.repository = repository
		self.consent_verifier = consent_verifier
		self.facilitator_eligibility = facilitator_eligibility
		self.community_safety = community_safety
		validate_retention_policy(retention_policy)
		self.retention_policy = retention_policy

	def create_group(
		self, principal: TenantPrincipal, tenant_id: str, record: dict[str, Any],
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, GROUP_WRITE_SCOPE)
		required = {
			"group_id", "name", "description", "topic", "category", "format", "language",
			"geographic_coverage", "minimum_age", "maximum_age", "membership_requirements",
			"moderation_status", "availability_status", "accessibility", "safeguarding",
			"leadership_type",
		}
		data = _object(
			record,
			required | {
				"facilitator_ref", "capacity", "community_rules",
				"support_types", "support_preferences",
			},
			required,
			"support group",
		)
		_record_id(data["group_id"], "group_id")
		for field in ("name", "description", "topic", "category", "language"):
			_non_empty(data[field], field, maximum=4000 if field == "description" else 256)
		if data["category"] not in _GROUP_CATEGORIES:
			raise ValueError("Unsupported support-group category")
		if data["format"] not in {"online", "in_person", "hybrid"}:
			raise ValueError("Unsupported group format")
		if data["leadership_type"] not in {"peer_led", "professionally_supervised"}:
			raise ValueError("leadership_type must be peer_led or professionally_supervised")
		minimum = _bounded_int(data["minimum_age"], "minimum_age", 0, 120)
		maximum = _bounded_int(data["maximum_age"], "maximum_age", minimum, 120)
		data["minimum_age"], data["maximum_age"] = minimum, maximum
		for field in (
			"geographic_coverage", "membership_requirements", "community_rules",
			"support_types", "support_preferences",
		):
			data.setdefault(field, [])
			_string_list(data[field], field)
		if not set(data["support_types"]).issubset(_GROUP_SUPPORT_TYPES):
			raise ValueError("Unsupported support type")
		if not set(data["support_preferences"]).issubset(_GROUP_SUPPORT_PREFERENCES):
			raise ValueError("Unsupported support preference")
		for field in ("accessibility", "safeguarding"):
			if not isinstance(data[field], dict) or not data[field]:
				raise ValueError(f"{field} metadata is required")
		if data["moderation_status"] not in {"moderated", "unmoderated", "unknown"}:
			raise ValueError("Unsupported moderation_status")
		if data.get("facilitator_ref") is not None:
			data["facilitator_ref"] = _record_id(data["facilitator_ref"], "facilitator_ref")
		if data["moderation_status"] == "moderated" and not data.get("facilitator_ref"):
			raise ValueError("Moderated groups require a facilitator reference")
		data.setdefault("capacity", None)
		if data["capacity"] is not None:
			data["capacity"] = _bounded_int(data["capacity"], "capacity", 1, 100000)
		if data["availability_status"] not in {"available", "full", "unavailable"}:
			raise ValueError("Unsupported availability_status")
		data["status"] = "draft"
		return self.repository.create(
			tenant_id, "support_group", data["group_id"], None, data,
			actor_ref=principal.subject, retain_history=True,
		)

	def search(
		self, principal: TenantPrincipal, tenant_id: str, *,
		query: str = "", topic: str | None = None, language: str | None = None,
		geography: str | None = None, age: int | None = None,
		group_format: str | None = None, limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		_authorize(principal, tenant_id, GROUP_READ_SCOPE)
		if age is not None:
			_bounded_int(age, "age", 0, 120)
		if group_format is not None and group_format not in {"online", "in_person", "hybrid"}:
			raise ValueError("Unsupported group format")
		needle = query.casefold().strip()
		records = self.repository.list(tenant_id, "support_group", limit=limit)
		results = []
		for item in records:
			if (
				item.get("status") != "active" or item["availability_status"] != "available"
				or item["moderation_status"] != "moderated"
				or (age is not None and not item["minimum_age"] <= age <= item["maximum_age"])
				or (topic is not None and topic.casefold() not in item["topic"].casefold())
				or (language is not None and item["language"].casefold() != language.casefold())
				or (group_format is not None and item["format"] != group_format)
				or (geography is not None and geography not in item["geographic_coverage"])
				or (needle and needle not in " ".join((item["name"], item["description"], item["topic"])).casefold())
			):
				continue
			assessment = self._current_community_safety(tenant_id, item)
			if assessment is None or not self._facilitator_is_eligible(tenant_id, item):
				continue
			item["community_safety_assessment"] = assessment
			results.append(item)
		return tuple(results)

	def get_group(
		self, principal: TenantPrincipal, tenant_id: str, group_id: str, *, age: int | None = None,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, GROUP_READ_SCOPE)
		group = self.repository.get(tenant_id, "support_group", _record_id(group_id, "group_id"))
		if group is None:
			raise ValueError("Support group not found")
		if (
			group.get("status") != "active" or group.get("availability_status") != "available"
			or group.get("moderation_status") != "moderated"
		):
			raise ValueError("Support group not found")
		assessment = self._current_community_safety(tenant_id, group)
		if assessment is None or not self._facilitator_is_eligible(tenant_id, group):
			raise ValueError("Support group safety assessment is unavailable")
		if age is None:
			raise ValueError("age is required to retrieve age-restricted group details")
		if not group["minimum_age"] <= _bounded_int(age, "age", 0, 120) <= group["maximum_age"]:
			raise PermissionError("User does not meet the group's age eligibility")
		group["community_safety_assessment"] = assessment
		return group

	def set_group_status(
		self, principal: TenantPrincipal, tenant_id: str, group_id: str,
		status: str, expected_version: int,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, GROUP_WRITE_SCOPE)
		if status not in _GROUP_STATUSES:
			raise ValueError("Unsupported group status")
		group = self.repository.get(tenant_id, "support_group", group_id)
		if group is None:
			raise ValueError("Support group not found")
		if status == "active" and (
			group["moderation_status"] != "moderated" or not group.get("facilitator_ref")
			or not group.get("safeguarding")
		):
			raise ValueError("Active groups require moderation, facilitator, and safeguarding metadata")
		if status == "active" and self._current_community_safety(tenant_id, group) is None:
			raise PermissionError("A current approved community safety assessment is required")
		if status == "active" and not self._facilitator_is_eligible(tenant_id, group):
			raise PermissionError("Facilitator eligibility must be confirmed for this leadership type")
		for field in ("record_version", "created_at", "updated_at", "expires_at"):
			group.pop(field, None)
		group["status"] = status
		return self.repository.update(
			tenant_id, "support_group", group_id, group,
			expected_version=expected_version, actor_ref=principal.subject, retain_history=True,
		)

	def _current_community_safety(
		self, tenant_id: str, group: dict[str, Any],
	) -> dict[str, Any] | None:
		if self.community_safety is None:
			return None
		try:
			assessment = self.community_safety.status_for(
				tenant_id, group["group_id"], leadership_type=group["leadership_type"],
			)
		except Exception as error:
			raise RuntimeError("Community safety assessment is unavailable") from error
		if not isinstance(assessment, dict) or assessment.get("status") != "approved":
			return None
		try:
			decision_ref = _record_id(assessment.get("decision_ref"), "decision_ref")
			moderation_policy_ref = _record_id(
				assessment.get("moderation_policy_ref"), "moderation_policy_ref",
			)
			checked_at = _parse_aware_datetime(assessment.get("checked_at"), "checked_at")
			expires_at = _parse_aware_datetime(assessment.get("expires_at"), "expires_at")
		except (TypeError, ValueError):
			return None
		now = datetime.now(timezone.utc)
		if checked_at > now or expires_at <= now:
			return None
		return {
			"status": "approved", "decision_ref": decision_ref,
			"moderation_policy_ref": moderation_policy_ref,
			"checked_at": checked_at.isoformat(), "expires_at": expires_at.isoformat(),
			"leadership_type": group["leadership_type"],
		}

	def _facilitator_is_eligible(self, tenant_id: str, group: dict[str, Any]) -> bool:
		if self.facilitator_eligibility is None:
			return False
		try:
			return self.facilitator_eligibility.is_eligible(
				tenant_id, group["facilitator_ref"],
				leadership_type=group["leadership_type"],
			) is True
		except Exception as error:
			raise RuntimeError("Facilitator eligibility is unavailable") from error

	def request_membership(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, group_id: str, age: int,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, GROUP_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_GROUP_MEMBERSHIP)
		group = self.get_group(principal, tenant_id, group_id, age=age)
		if group["status"] != "active" or group["availability_status"] != "available":
			raise PermissionError("Support group is not accepting membership requests")
		memberships = self.repository.list(tenant_id, "group_membership", owner_ref=subject_ref, limit=500)
		if any(item["group_id"] == group_id and item["status"] in {"pending", "approved", "joined"}
				for item in memberships):
			raise ValueError("An active membership request already exists")
		membership_id = str(uuid.uuid4())
		record = {
			"membership_id": membership_id, "group_id": group_id, "subject_ref": subject_ref,
			"status": "pending", "requested_at": _now(), "age_at_request": age,
		}
		return self.repository.create(
			tenant_id, "group_membership", membership_id, subject_ref, record,
			actor_ref=principal.subject,
			expires_at=retention_expiry(self.retention_policy, "support_group_memberships"),
		)

	def transition_membership(
		self, principal: TenantPrincipal, tenant_id: str, membership_id: str,
		status: str, expected_version: int, *, subject_ref: str | None = None,
		consent_ref: str | None = None,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, GROUP_WRITE_SCOPE)
		if status not in _MEMBERSHIP_STATUSES:
			raise ValueError("Unsupported membership status")
		if status in {"approved", "rejected"}:
			_authorize(principal, tenant_id, GROUP_MODERATE_SCOPE)
		elif status in {"joined", "left"}:
			if subject_ref is None:
				raise PermissionError("Membership owner context is required")
			_consent(
				self.consent_verifier, tenant_id, subject_ref, consent_ref or "",
				DATA_PURPOSE_GROUP_MEMBERSHIP,
			)
		membership = self.repository.get(
			tenant_id, "group_membership", membership_id, owner_ref=subject_ref,
		)
		if membership is None:
			raise ValueError("Group membership not found")
		allowed = {
			"pending": {"approved", "rejected", "left"},
			"approved": {"joined", "left"},
			"joined": {"left"},
		}
		if status not in allowed.get(membership["status"], set()):
			raise ValueError("Membership status transition is not permitted")
		if status == "joined":
			if subject_ref is None:
				raise PermissionError("Membership owner context is required")
			return self.repository.join_support_group(
				tenant_id, membership_id, subject_ref,
				expected_version, principal.subject,
			)
		membership["status"] = status
		membership["status_changed_at"] = _now()
		version = membership.pop("record_version")
		for field in ("created_at", "updated_at", "expires_at"):
			membership.pop(field, None)
		return self.repository.update(
			tenant_id, "group_membership", membership_id, membership,
			expected_version=expected_version or version, actor_ref=principal.subject,
			owner_ref=subject_ref,
		)

	def report_safety_concern(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, group_id: str, category: str, event_ref: str,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, GROUP_WRITE_SCOPE)
		_consent(self.consent_verifier, tenant_id, subject_ref, consent_ref, DATA_PURPOSE_GROUP_MEMBERSHIP)
		_record_id(group_id, "group_id")
		_record_id(event_ref, "event_ref")
		if category not in {"harassment", "abuse", "safeguarding", "community_rules", "other"}:
			raise ValueError("Unsupported safety report category")
		report_id = str(uuid.uuid4())
		return self.repository.create(
			tenant_id, "group_safety_report", report_id, subject_ref, {
				"report_id": report_id, "group_id": group_id, "subject_ref": subject_ref,
				"category": category, "event_ref": event_ref, "status": "received",
				"escalation_ref": None, "created_at": _now(),
			}, actor_ref=principal.subject,
			expires_at=retention_expiry(self.retention_policy, "safeguarding_reports"),
		)


class RecommendationFeedbackService:
	def __init__(
		self, repository: RecommendationRepository, consent_verifier: ConsentVerifier,
		*, retention_policy: DataRetentionPolicy | None = None,
	):
		self.repository = repository
		self.consent_verifier = consent_verifier
		validate_retention_policy(retention_policy)
		self.retention_policy = retention_policy

	def submit(
		self, principal: TenantPrincipal, tenant_id: str, consent_ref: str,
		feedback: RecommendationFeedback,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, FEEDBACK_WRITE_SCOPE)
		if not isinstance(feedback, RecommendationFeedback):
			raise ValueError("feedback must be a RecommendationFeedback")
		_consent(
			self.consent_verifier, tenant_id, feedback.user_reference,
			consent_ref, DATA_PURPOSE_FEEDBACK,
		)
		if not feedback.consent_status:
			raise PermissionError("Feedback consent is required")
		return self.repository.create(
			tenant_id, "recommendation_feedback", feedback.feedback_id,
			feedback.user_reference, feedback.to_dict(), actor_ref=principal.subject,
			expires_at=retention_expiry(self.retention_policy, "recommendation_feedback"),
		)


class RecommendationAuditService:
	def __init__(self, repository: RecommendationRepository):
		self.repository = repository

	def events(
		self, principal: TenantPrincipal, tenant_id: str, limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		_authorize(principal, tenant_id, AUDIT_READ_SCOPE)
		return self.repository.audit_events(tenant_id, limit=limit)


class SubjectDeletionOutcome(Protocol):
	request_id: str
	status: str
	complete: bool
	deleted_records: int


class SubjectDeletionCoordinator(Protocol):
	def erase_subject(
		self, tenant_id: str, subject_ref: str, *, actor_ref: str,
	) -> SubjectDeletionOutcome: ...


class RecommendationPrivacyService:
	def __init__(
		self, repository: RecommendationRepository,
		deletion_coordinator: SubjectDeletionCoordinator | None = None,
	):
		if getattr(repository, "requires_coordinated_deletion", False) and deletion_coordinator is None:
			raise RuntimeError("A durable subject-deletion coordinator is required for PostgreSQL storage")
		self.repository = repository
		self.deletion_coordinator = deletion_coordinator

	def erase_subject(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
	) -> dict[str, Any]:
		_authorize(principal, tenant_id, PRIVACY_ERASE_SCOPE)
		subject_ref = _record_id(subject_ref, "subject_ref")
		if self.deletion_coordinator is not None:
			outcome = self.deletion_coordinator.erase_subject(
				tenant_id, subject_ref, actor_ref=principal.subject,
			)
			return {
				"deleted_records": outcome.deleted_records,
				"deletion_request_id": outcome.request_id,
				"status": "complete" if outcome.complete else outcome.status,
			}
		count = self.repository.delete_subject(
			tenant_id, subject_ref, actor_ref=principal.subject,
		)
		return {"deleted_records": count}
