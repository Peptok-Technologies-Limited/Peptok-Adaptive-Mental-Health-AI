from __future__ import annotations

from dataclasses import replace
from typing import Protocol

from ..integration import TenantPrincipal, authorize_tenant
from ..score.service import ConsentVerifier
from .contracts import DATA_PURPOSE_WELLBEING_INSIGHTS, InsightReport, InsightRequest
from .engine import WellbeingInsightEngine

INSIGHT_GENERATE_SCOPE = "insights:generate"


class WellbeingInsightService:
	def __init__(self, engine: WellbeingInsightEngine, consent_verifier: ConsentVerifier):
		self.engine = engine
		self.consent_verifier = consent_verifier

	def generate(self, principal: TenantPrincipal, tenant_id: str,
				 request: InsightRequest) -> InsightReport:
		authorize_tenant(principal, tenant_id, INSIGHT_GENERATE_SCOPE)
		if not self.consent_verifier.is_authorized(
			principal.tenant_id, request.subject_ref, request.consent_ref, DATA_PURPOSE_WELLBEING_INSIGHTS):
			raise PermissionError("Active consent for wellbeing insights is required")
		return replace(self.engine.analyze(request), tenant_id=principal.tenant_id)