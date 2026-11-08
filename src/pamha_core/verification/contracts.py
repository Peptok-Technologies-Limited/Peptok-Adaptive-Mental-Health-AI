from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

PROFESSIONAL_VERIFICATION_SUBMIT_SCOPE = "verifications:submit"
PROFESSIONAL_VERIFICATION_MONITOR_SCOPE = "verifications:monitor"


class VerificationDimension(str, Enum):
	IDENTITY = "identity"
	ACADEMIC_QUALIFICATION = "academic_qualification"
	PROFESSIONAL_REGISTRATION = "professional_registration"
	PRACTISING_LICENCE = "practising_licence"
	PROFESSIONAL_STANDING = "professional_standing"
	SPECIALISATION = "specialisation"
	EXPERIENCE = "experience"
	REFERENCES = "references"


class VerificationStatus(str, Enum):
	VERIFIED = "verified"
	PENDING_VERIFICATION = "pending_verification"
	ADDITIONAL_EVIDENCE_REQUIRED = "additional_evidence_required"
	VERIFICATION_FAILED = "verification_failed"
	LICENCE_EXPIRED = "licence_expired"
	SUSPENDED = "suspended"
	RESTRICTED = "restricted"
	NOT_APPLICABLE = "not_applicable"
	DISCREPANCY = "discrepancy"
	UNABLE_TO_VERIFY = "unable_to_verify"
	REVIEW_REQUIRED = "review_required"


class OverallDecision(str, Enum):
	PENDING_HUMAN_APPROVAL = "pending_human_approval"
	ADDITIONAL_EVIDENCE_REQUIRED = "additional_evidence_required"
	REVIEW_REQUIRED = "review_required"


@dataclass(frozen=True)
class ProfessionalCategory:
	code: str
	name: str
	jurisdiction: str
	regulated: bool
	regulator_id: str | None
	regulator_name: str | None
	registration_required: bool
	practising_licence_required: bool
	required_dimensions: frozenset[VerificationDimension]

	def __post_init__(self) -> None:
		for field_name, value in (("code", self.code), ("name", self.name),
							  ("jurisdiction", self.jurisdiction)):
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{field_name} is required")
		if not all(isinstance(value, bool) for value in (
			self.regulated, self.registration_required, self.practising_licence_required
		)):
			raise ValueError("category policy flags must be booleans")
		if self.regulated and (
			not isinstance(self.regulator_id, str) or not self.regulator_id.strip()
			or not isinstance(self.regulator_name, str) or not self.regulator_name.strip()
		):
			raise ValueError("regulated categories require an authoritative regulator mapping")
		if not self.regulated and (self.registration_required or self.practising_licence_required):
			raise ValueError("unregulated categories cannot require statutory registration or a practising licence")
		if self.practising_licence_required and not self.registration_required:
			raise ValueError("a practising licence requirement must also require professional registration")
		if not isinstance(self.required_dimensions, frozenset) or any(
			not isinstance(dimension, VerificationDimension) for dimension in self.required_dimensions
		):
			raise ValueError("required_dimensions must contain verification dimensions")
		if self.registration_required and VerificationDimension.PROFESSIONAL_REGISTRATION not in self.required_dimensions:
			raise ValueError("registration-required categories must require registration verification")
		if self.practising_licence_required and VerificationDimension.PRACTISING_LICENCE not in self.required_dimensions:
			raise ValueError("licence-required categories must require practising-licence verification")
		if not self.regulated and self.required_dimensions.intersection({
			VerificationDimension.PROFESSIONAL_REGISTRATION,
			VerificationDimension.PRACTISING_LICENCE,
			VerificationDimension.PROFESSIONAL_STANDING,
		}):
			raise ValueError("unregulated categories cannot require statutory registration, licensing, or standing checks")


@dataclass(frozen=True)
class ProfessionalClaim:
	dimension: VerificationDimension
	claim_ref: str
	issuer: str
	evidence_refs: tuple[str, ...] = ()

	def __post_init__(self) -> None:
		if not isinstance(self.dimension, VerificationDimension):
			raise ValueError("dimension must be a supported verification dimension")
		if not isinstance(self.claim_ref, str) or not self.claim_ref.strip() or len(self.claim_ref) > 256:
			raise ValueError("claim_ref must be a non-empty opaque reference of at most 256 characters")
		if not isinstance(self.issuer, str) or not self.issuer.strip() or len(self.issuer) > 256:
			raise ValueError("issuer must be a non-empty name of at most 256 characters")
		if not isinstance(self.evidence_refs, tuple) or any(
			not isinstance(reference, str) or not reference.strip() or len(reference) > 512
			for reference in self.evidence_refs
		):
			raise ValueError("evidence_refs must contain opaque references, not document contents")


@dataclass(frozen=True)
class VerificationRequest:
	subject_ref: str
	jurisdiction: str
	category_code: str
	claims: tuple[ProfessionalClaim, ...]
	contract_version: str = "v1"

	def __post_init__(self) -> None:
		if self.contract_version != "v1":
			raise ValueError("Unsupported verification contract version")
		for field_name, value in (
			("subject_ref", self.subject_ref),
			("jurisdiction", self.jurisdiction),
			("category_code", self.category_code),
		):
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{field_name} is required")
		if not isinstance(self.claims, tuple) or not self.claims:
			raise ValueError("claims must be a non-empty tuple")
		if any(not isinstance(claim, ProfessionalClaim) for claim in self.claims):
			raise ValueError("claims must contain ProfessionalClaim values")
		claim_refs = [claim.claim_ref for claim in self.claims]
		if len(set(claim_refs)) != len(claim_refs):
			raise ValueError("claim_ref values must be unique within a request")


@dataclass(frozen=True)
class VerificationResult:
	claim_ref: str
	dimension: VerificationDimension
	status: VerificationStatus
	provider_id: str
	checked_at: datetime
	reason_codes: tuple[str, ...] = ()
	explanation: str = ""
	expires_at: datetime | None = None
	evidence_refs: tuple[str, ...] = ()
	risk_codes: tuple[str, ...] = ()
	human_review_required: bool = False
	provider_status: VerificationStatus | None = None

	def __post_init__(self) -> None:
		if not isinstance(self.claim_ref, str) or not self.claim_ref.strip():
			raise ValueError("claim_ref is required")
		if not isinstance(self.dimension, VerificationDimension):
			raise ValueError("dimension must be a supported verification dimension")
		if not isinstance(self.status, VerificationStatus):
			raise ValueError("status must be a supported verification status")
		if not isinstance(self.provider_id, str) or not self.provider_id.strip():
			raise ValueError("provider_id is required")
		if not _is_aware(self.checked_at):
			raise ValueError("checked_at must include a timezone")
		if self.expires_at is not None and not _is_aware(self.expires_at):
			raise ValueError("expires_at must include a timezone")
		if not isinstance(self.reason_codes, tuple) or any(
			not isinstance(code, str) or not code.strip() for code in self.reason_codes
		):
			raise ValueError("reason_codes must be a tuple of non-empty strings")
		if not isinstance(self.explanation, str):
			raise ValueError("explanation must be a string")
		for field_name, values in (("evidence_refs", self.evidence_refs), ("risk_codes", self.risk_codes)):
			if not isinstance(values, tuple) or any(not isinstance(value, str) or not value.strip() for value in values):
				raise ValueError(f"{field_name} must be a tuple of non-empty strings")
		if not isinstance(self.human_review_required, bool):
			raise ValueError("human_review_required must be a boolean")
		if self.provider_status is not None and not isinstance(self.provider_status, VerificationStatus):
			raise ValueError("provider_status must be a supported verification status")


@dataclass(frozen=True)
class VerificationResponse:
	request_id: str
	subject_ref: str
	checked_at: datetime
	results: tuple[VerificationResult, ...]
	professional_category: ProfessionalCategory | None
	overall_decision: OverallDecision = OverallDecision.PENDING_HUMAN_APPROVAL
	monitoring: bool = False
	contract_version: str = "v1"

	def __post_init__(self) -> None:
		if not isinstance(self.request_id, str) or not self.request_id.strip():
			raise ValueError("request_id is required")
		if not isinstance(self.subject_ref, str) or not self.subject_ref.strip():
			raise ValueError("subject_ref is required")
		if not _is_aware(self.checked_at):
			raise ValueError("checked_at must include a timezone")
		if not isinstance(self.results, tuple) or any(
			not isinstance(result, VerificationResult) for result in self.results
		):
			raise ValueError("results must contain VerificationResult values")
		if self.professional_category is not None and not isinstance(self.professional_category, ProfessionalCategory):
			raise ValueError("professional_category must be resolved category metadata")
		if not isinstance(self.overall_decision, OverallDecision):
			raise ValueError("overall_decision must not represent an automatic approval")
		if not isinstance(self.monitoring, bool):
			raise ValueError("monitoring must be a boolean")
		if self.contract_version != "v1":
			raise ValueError("Unsupported verification contract version")


def _is_aware(value: datetime) -> bool:
	return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None