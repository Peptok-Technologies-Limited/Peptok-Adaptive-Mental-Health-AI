from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import timezone

from ..consent import verify_purpose_consent
from ..integration import TenantPrincipal, authorize_tenant
from ..intelligence.contracts import EngineConsentVerifier as ConsentVerifier
from .contracts import (
	DATA_PURPOSE_WELLBEING_SCORE,
	WellbeingScoreRequest,
	WellbeingScoreResult,
)
from .engine import SCORE_METHODOLOGY_VERSION, WellbeingScoreEngine
from .storage import ScoreRepository

SCORE_CALCULATE_SCOPE = "scores:calculate"
SCORE_HISTORY_READ_SCOPE = "scores:history:read"
SCORE_HISTORY_DELETE_SCOPE = "scores:history:delete"


class WellbeingScoreService:
	def __init__(self, engine: WellbeingScoreEngine, repository: ScoreRepository,
			 consent_verifier: ConsentVerifier):
		self.engine = engine
		self.repository = repository
		self.consent_verifier = consent_verifier

	def calculate(self, principal: TenantPrincipal, tenant_id: str,
				  request: WellbeingScoreRequest) -> WellbeingScoreResult:
		authorize_tenant(principal, tenant_id, SCORE_CALCULATE_SCOPE)
		if not verify_purpose_consent(
			self.consent_verifier,
			principal.tenant_id,
			request.subject_ref,
			request.consent_ref,
			DATA_PURPOSE_WELLBEING_SCORE,
		):
			raise PermissionError("Active consent for wellbeing scoring is required")
		previous = self.repository.latest(
			principal.tenant_id, request.subject_ref, request.as_of.astimezone(timezone.utc))
		if (previous is not None and (previous.period_days != request.period_days
				or previous.methodology_version != SCORE_METHODOLOGY_VERSION)):
			previous = None
		result = self.engine.calculate(request)
		result = replace(
			result,
			score_id=str(uuid.uuid4()),
			tenant_id=principal.tenant_id,
			previous_score_id=previous.score_id if previous else None,
			previous_overall_score=previous.overall_score if previous else None,
			overall_change=(result.overall_score - previous.overall_score)
			if result.overall_score is not None and previous and previous.overall_score is not None else None,
		)
		self.repository.save(principal.tenant_id, result)
		return result

	def history(self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
				consent_ref: str, limit: int = 100) -> tuple[WellbeingScoreResult, ...]:
		authorize_tenant(principal, tenant_id, SCORE_HISTORY_READ_SCOPE)
		if not subject_ref.strip():
			raise ValueError("subject_ref is required")
		if not verify_purpose_consent(
			self.consent_verifier,
			principal.tenant_id,
			subject_ref,
			consent_ref,
			DATA_PURPOSE_WELLBEING_SCORE,
		):
			raise PermissionError("Active consent for wellbeing score history is required")
		return self.repository.history(principal.tenant_id, subject_ref, limit)

	def delete_subject(self, principal: TenantPrincipal, tenant_id: str, subject_ref: str) -> int:
		authorize_tenant(principal, tenant_id, SCORE_HISTORY_DELETE_SCOPE)
		if not subject_ref.strip():
			raise ValueError("subject_ref is required")
		return self.repository.delete_subject(principal.tenant_id, subject_ref)