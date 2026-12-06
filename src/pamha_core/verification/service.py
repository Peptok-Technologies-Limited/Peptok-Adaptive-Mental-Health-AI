from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Protocol

from ..integration import TenantPrincipal, authorize_tenant
from .contracts import (
	PROFESSIONAL_VERIFICATION_MONITOR_SCOPE,
	PROFESSIONAL_VERIFICATION_SUBMIT_SCOPE,
	OverallDecision,
	ProfessionalCategory,
	ProfessionalClaim,
	VerificationDimension,
	VerificationRequest,
	VerificationResponse,
	VerificationResult,
	VerificationStatus,
)

_HUMAN_REVIEW_STATUSES = frozenset({
	VerificationStatus.ADDITIONAL_EVIDENCE_REQUIRED,
	VerificationStatus.VERIFICATION_FAILED,
	VerificationStatus.LICENCE_EXPIRED,
	VerificationStatus.SUSPENDED,
	VerificationStatus.RESTRICTED,
	VerificationStatus.DISCREPANCY,
	VerificationStatus.UNABLE_TO_VERIFY,
	VerificationStatus.REVIEW_REQUIRED,
})
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class VerificationSettings:
	tenant_id: str
	enabled_dimensions: frozenset[VerificationDimension]
	allowed_jurisdictions: frozenset[str]
	enabled_categories: frozenset[tuple[str, str]]
	max_claims: int = 16

	def __post_init__(self) -> None:
		if not isinstance(self.tenant_id, str) or not self.tenant_id.strip():
			raise ValueError("tenant_id is required")
		if not isinstance(self.enabled_dimensions, frozenset) or any(
			not isinstance(item, VerificationDimension) for item in self.enabled_dimensions
		):
			raise ValueError("enabled_dimensions must contain verification dimensions")
		if not isinstance(self.allowed_jurisdictions, frozenset) or any(
			not isinstance(item, str) or not item.strip() for item in self.allowed_jurisdictions
		):
			raise ValueError("allowed_jurisdictions must contain non-empty strings")
		if not isinstance(self.enabled_categories, frozenset) or any(
			not isinstance(item, tuple) or len(item) != 2 or any(not part.strip() for part in item)
			for item in self.enabled_categories
		):
			raise ValueError("enabled_categories must contain jurisdiction/category-code pairs")
		if self.max_claims < 1:
			raise ValueError("max_claims must be positive")


class VerificationSettingsProvider(Protocol):
	def for_tenant(self, tenant_id: str) -> VerificationSettings: ...


class ProfessionalCategoryRegistry(Protocol):
	def resolve(self, jurisdiction: str, category_code: str) -> ProfessionalCategory | None: ...


class VerificationProvider(Protocol):
	provider_id: str

	def supports(self, dimension: VerificationDimension, category: ProfessionalCategory) -> bool: ...

	def verify(self, tenant_id: str, subject_ref: str, claim: ProfessionalClaim,
			   category: ProfessionalCategory, *, monitoring: bool) -> VerificationResult: ...


@dataclass(frozen=True)
class EvidenceAnalysis:
	claim_ref: str
	risk_codes: tuple[str, ...] = ()
	qualification_matches_category: bool | None = None
	identity_consistent: bool | None = None

	def __post_init__(self) -> None:
		if not self.claim_ref.strip():
			raise ValueError("claim_ref is required")
		if not isinstance(self.risk_codes, tuple) or any(
			not isinstance(code, str) or not code.strip() for code in self.risk_codes
		):
			raise ValueError("risk_codes must be a tuple of non-empty strings")
		if self.qualification_matches_category not in (True, False, None):
			raise ValueError("qualification_matches_category must be true, false, or unknown")
		if self.identity_consistent not in (True, False, None):
			raise ValueError("identity_consistent must be true, false, or unknown")


class EvidenceAnalyzer(Protocol):
	def analyze(self, tenant_id: str, subject_ref: str, claims: tuple[ProfessionalClaim, ...],
				category: ProfessionalCategory) -> tuple[EvidenceAnalysis, ...]: ...


class ProfessionalVerificationService:
	"""Routes claims to authorized, jurisdiction-aware verification providers."""

	def __init__(self, providers: tuple[VerificationProvider, ...], settings: VerificationSettingsProvider,
			 category_registry: ProfessionalCategoryRegistry,
			 evidence_analyzer: EvidenceAnalyzer | None = None):
		self.providers = providers
		self.settings = settings
		self.category_registry = category_registry
		self.evidence_analyzer = evidence_analyzer

	def verify(self, principal: TenantPrincipal, tenant_id: str,
			   request: VerificationRequest) -> VerificationResponse:
		return self._run(principal, tenant_id, request, monitoring=False)

	def monitor(self, principal: TenantPrincipal, tenant_id: str,
				request: VerificationRequest) -> VerificationResponse:
		return self._run(principal, tenant_id, request, monitoring=True)

	def _run(self, principal: TenantPrincipal, tenant_id: str, request: VerificationRequest,
			 monitoring: bool) -> VerificationResponse:
		scope = PROFESSIONAL_VERIFICATION_MONITOR_SCOPE if monitoring else PROFESSIONAL_VERIFICATION_SUBMIT_SCOPE
		authorize_tenant(principal, tenant_id, scope)
		settings = self.settings.for_tenant(principal.tenant_id)
		if settings.tenant_id != principal.tenant_id:
			raise RuntimeError("Settings provider returned a different tenant")
		jurisdiction = request.jurisdiction.strip().casefold()
		if jurisdiction not in {item.casefold() for item in settings.allowed_jurisdictions}:
			raise PermissionError("Jurisdiction is not enabled for this tenant")
		category = self.category_registry.resolve(request.jurisdiction, request.category_code)
		if category is None:
			raise ValueError("Professional category is not present in the trusted category registry")
		if category.jurisdiction.casefold() != jurisdiction:
			raise RuntimeError("Category registry returned a category from another jurisdiction")
		if (category.jurisdiction.casefold(), category.code.casefold()) not in {
			(jurisdiction, code.casefold()) for allowed_jurisdiction, code in settings.enabled_categories
			if allowed_jurisdiction.casefold() == jurisdiction
		}:
			raise PermissionError("Professional category is not enabled for this tenant")
		if len(request.claims) > settings.max_claims:
			raise ValueError("Verification request exceeds the tenant claim limit")
		if any(claim.dimension not in settings.enabled_dimensions for claim in request.claims):
			raise PermissionError("A requested verification dimension is disabled for this tenant")

		evidence_analyses = self._analyze_evidence(principal.tenant_id, request, category)
		results = [self._verify_claim(
			principal.tenant_id, request, claim, category, monitoring,
			evidence_analyses.get(claim.claim_ref, ())) for claim in request.claims]
		provided_dimensions = {claim.dimension for claim in request.claims}
		for dimension in category.required_dimensions - provided_dimensions:
			results.append(VerificationResult(
				claim_ref=f"missing-{dimension.value}",
				dimension=dimension,
				status=VerificationStatus.PENDING_VERIFICATION,
				provider_id="pamha.verify.category-policy",
				checked_at=datetime.now(timezone.utc),
				reason_codes=("required_claim_missing",),
				explanation="This check is required for the selected professional category.",
				human_review_required=True,
			))
		if any(result.status is VerificationStatus.ADDITIONAL_EVIDENCE_REQUIRED for result in results):
			overall_decision = OverallDecision.ADDITIONAL_EVIDENCE_REQUIRED
		elif any(result.human_review_required or result.risk_codes or result.status in (
			VerificationStatus.VERIFICATION_FAILED, VerificationStatus.LICENCE_EXPIRED,
			VerificationStatus.SUSPENDED, VerificationStatus.RESTRICTED,
			VerificationStatus.UNABLE_TO_VERIFY, VerificationStatus.REVIEW_REQUIRED,
			VerificationStatus.DISCREPANCY,
		) for result in results):
			overall_decision = OverallDecision.REVIEW_REQUIRED
		else:
			overall_decision = OverallDecision.PENDING_HUMAN_APPROVAL
		return VerificationResponse(
			request_id=str(uuid.uuid4()),
			subject_ref=request.subject_ref,
			checked_at=datetime.now(timezone.utc),
			results=tuple(results),
			professional_category=category,
			overall_decision=overall_decision,
			monitoring=monitoring,
		)

	def _analyze_evidence(self, tenant_id: str, request: VerificationRequest,
					  category: ProfessionalCategory) -> dict[str, tuple[str, ...]]:
		claims_with_evidence = tuple(claim for claim in request.claims if claim.evidence_refs)
		if not claims_with_evidence:
			return {}
		if self.evidence_analyzer is None:
			return {claim.claim_ref: ("evidence_not_screened",) for claim in claims_with_evidence}
		try:
			analyses = self.evidence_analyzer.analyze(tenant_id, request.subject_ref, claims_with_evidence, category)
			by_ref = {analysis.claim_ref: analysis for analysis in analyses}
			if set(by_ref) != {claim.claim_ref for claim in claims_with_evidence}:
				raise ValueError("Evidence analyzer returned incomplete or unexpected claim results")
		except Exception as error:  # noqa: BLE001 - analyzer failure forces human review and fail-closed output.
			_LOGGER.error(
				"Verification evidence analysis failed",
				extra={"error_type": type(error).__name__},
			)
			return {claim.claim_ref: ("evidence_analysis_unavailable",) for claim in claims_with_evidence}
		flags: dict[str, tuple[str, ...]] = {}
		for claim in claims_with_evidence:
			analysis = by_ref[claim.claim_ref]
			risk_codes = set(analysis.risk_codes)
			if analysis.identity_consistent is False:
				risk_codes.add("identity_mismatch")
			if (claim.dimension is VerificationDimension.ACADEMIC_QUALIFICATION
					and analysis.qualification_matches_category is False):
				risk_codes.add("qualification_category_mismatch")
			flags[claim.claim_ref] = tuple(sorted(risk_codes))
		return flags

	def _verify_claim(self, tenant_id: str, request: VerificationRequest, claim: ProfessionalClaim,
				  category: ProfessionalCategory, monitoring: bool,
				  analysis_risks: tuple[str, ...]) -> VerificationResult:
		if not category.regulated and claim.dimension in (
			VerificationDimension.PROFESSIONAL_REGISTRATION,
			VerificationDimension.PRACTISING_LICENCE,
			VerificationDimension.PROFESSIONAL_STANDING,
		):
			return VerificationResult(
				claim_ref=claim.claim_ref,
				dimension=claim.dimension,
				status=VerificationStatus.NOT_APPLICABLE,
				provider_id="pamha.verify.category-policy",
				checked_at=datetime.now(timezone.utc),
				reason_codes=("category_not_statutorily_regulated",),
				explanation="The configured professional category does not require statutory registration or licensing.",
			)
		if claim.dimension is VerificationDimension.PRACTISING_LICENCE and not category.practising_licence_required:
			return VerificationResult(
				claim_ref=claim.claim_ref,
				dimension=claim.dimension,
				status=VerificationStatus.NOT_APPLICABLE,
				provider_id="pamha.verify.category-policy",
				checked_at=datetime.now(timezone.utc),
				reason_codes=("practising_licence_not_required_for_category",),
				explanation="A practising licence is not required for the configured professional category.",
			)
		try:
			provider = next((candidate for candidate in self.providers if candidate.supports(
				claim.dimension, category)), None)
		except Exception as error:  # noqa: BLE001 - provider discovery failure must not imply verification.
			_LOGGER.error(
				"Verification provider discovery failed",
				extra={"error_type": type(error).__name__},
			)
			provider = None
		if provider is None:
			return VerificationResult(
				claim_ref=claim.claim_ref,
				dimension=claim.dimension,
				status=VerificationStatus.UNABLE_TO_VERIFY,
				provider_id="pamha.verify.router",
				checked_at=datetime.now(timezone.utc),
				reason_codes=("provider_unavailable",),
				explanation="No authorized provider supports this check and jurisdiction.",
				evidence_refs=claim.evidence_refs,
				risk_codes=analysis_risks,
				human_review_required=True,
			)
		try:
			result = provider.verify(
				tenant_id, request.subject_ref, claim, category, monitoring=monitoring)
		except Exception as error:  # noqa: BLE001 - provider failures require a conservative unavailable result.
			_LOGGER.error(
				"Verification provider call failed",
				extra={"error_type": type(error).__name__},
			)
			return VerificationResult(
				claim_ref=claim.claim_ref,
				dimension=claim.dimension,
				status=VerificationStatus.UNABLE_TO_VERIFY,
				provider_id=provider.provider_id,
				checked_at=datetime.now(timezone.utc),
				reason_codes=("provider_error",),
				explanation="The authorized verification provider could not complete this check.",
				evidence_refs=claim.evidence_refs,
				risk_codes=analysis_risks,
				human_review_required=True,
			)
		if not isinstance(result, VerificationResult):
			return VerificationResult(
				claim_ref=claim.claim_ref,
				dimension=claim.dimension,
				status=VerificationStatus.UNABLE_TO_VERIFY,
				provider_id=provider.provider_id,
				checked_at=datetime.now(timezone.utc),
				reason_codes=("provider_contract_error",),
				explanation="The verification provider returned an unsupported result.",
			)
		if result.claim_ref != claim.claim_ref or result.dimension != claim.dimension:
			raise RuntimeError("Verification provider returned a result for a different claim")
		if result.provider_id != provider.provider_id:
			raise RuntimeError("Verification provider returned an unexpected provider identity")
		checked_result = replace(
			result,
			provider_status=result.status,
			evidence_refs=claim.evidence_refs,
			risk_codes=tuple(sorted(set(result.risk_codes) | set(analysis_risks))),
			human_review_required=(result.human_review_required or bool(result.risk_codes) or bool(analysis_risks)
							   or result.status in _HUMAN_REVIEW_STATUSES),
		)
		if analysis_risks:
			status = (VerificationStatus.REVIEW_REQUIRED if result.status is VerificationStatus.VERIFIED
					  else result.status)
			checked_result = replace(checked_result, status=status,
				reason_codes=tuple(dict.fromkeys((*checked_result.reason_codes, "evidence_review_required"))),
				explanation=("Evidence screening raised a review flag; authenticity and eligibility require human assessment."
					if status is VerificationStatus.REVIEW_REQUIRED else checked_result.explanation))
		if (claim.dimension is VerificationDimension.PRACTISING_LICENCE
				and checked_result.provider_status is VerificationStatus.VERIFIED
				and checked_result.expires_at is not None
				and checked_result.expires_at <= datetime.now(timezone.utc)):
			checked_result = replace(
				checked_result,
				status=VerificationStatus.LICENCE_EXPIRED,
				reason_codes=tuple(dict.fromkeys((*checked_result.reason_codes, "credential_expired"))),
				human_review_required=True,
				explanation="The provider-reported practising-licence expiry has passed.",
			)
		return checked_result