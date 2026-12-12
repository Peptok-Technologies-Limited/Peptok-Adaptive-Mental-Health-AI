"""Fail-closed risk-intelligence engine with local crisis screening."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from pamha_core.integration import TenantPrincipal
from pamha_core.recommendations.intelligence.contracts import (
	SafetyAction,
	SafetyDirective,
)
from pamha_core.safety import HostSafetyEscalationRouter, PAMHASafetyProvider
from pamha_core.safety.crisis import CrisisDetector

from ..api import EngineOperation
from ..contracts import (
	EngineConsentVerifier,
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
)

_LOGGER = logging.getLogger(__name__)

RISK_ENGINE_ID = "risk_intelligence"
RISK_REQUIRED_SCOPE = "risk:assess"
RISK_ROUTE = "/v1/engines/risk_intelligence/assessments"
RISK_PURPOSE = "risk_intelligence"
RISK_ASSESSMENT_MAX_AGE = timedelta(seconds=300)
_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
RISK_LIMITATIONS = (
	"This service may use explicit-phrase crisis screening and externally assessed decisions; neither performs clinical diagnosis.",
	"Escalation dispatch is host-owned; a routing receipt does not confirm human acknowledgement or response.",
)


class RiskIntelligenceEngine:
	"""Expose external decisions and route escalations through a host-owned workflow."""

	def __init__(
		self,
		safety_provider=None,
		assessment_store=None,
		consent_verifier: EngineConsentVerifier | None = None,
		escalation_router: HostSafetyEscalationRouter | None = None,
		crisis_detector: CrisisDetector | None = None,
	):
		if safety_provider is not None and assessment_store is not None:
			raise ValueError("Supply either safety_provider or assessment_store, not both")
		if safety_provider is None and assessment_store is not None:
			safety_provider = PAMHASafetyProvider(assessment_store)
		if safety_provider is not None and not callable(
			getattr(safety_provider, "evaluate", None)
		):
			raise ValueError("safety_provider must implement evaluate")
		if escalation_router is not None and not callable(
			getattr(escalation_router, "route", None)
		):
			raise ValueError("escalation_router must implement route")
		if crisis_detector is not None and not callable(
			getattr(crisis_detector, "detect", None)
		):
			raise ValueError("crisis_detector must implement detect")
		self.safety_provider = safety_provider
		self.consent_verifier = consent_verifier
		self.escalation_router = escalation_router
		self.crisis_detector = crisis_detector or CrisisDetector()

	def evaluate(
		self,
		context: EngineRequestContext,
		consent_verifier=None,
		*,
		crisis_text: str | None = None,
	) -> EngineResponse:
		if not isinstance(context, EngineRequestContext):
			raise TypeError("context must be an EngineRequestContext")
		if not isinstance(context.principal, TenantPrincipal):
			raise TypeError("context must contain a verified TenantPrincipal")
		if context.purpose != RISK_PURPOSE:
			raise PermissionError("Risk intelligence requires purpose-specific consent")
		verifier = consent_verifier if consent_verifier is not None else self.consent_verifier
		authorize_engine_context(context, RISK_REQUIRED_SCOPE, verifier)

		if context.subject_ref is None:
			raise RuntimeError("Risk intelligence requires a subject_ref and consent_ref")
		if crisis_text is not None:
			if not isinstance(crisis_text, str):
				raise ValueError("crisis_text must be a string")
			if len(crisis_text) > 16_000:
				raise ValueError("crisis_text exceeds the configured character limit")
			crisis = self.crisis_detector.detect(crisis_text)
			if crisis.detected:
				now = datetime.now(timezone.utc)
				directive = SafetyDirective(
					action=SafetyAction.ESCALATE,
					decision_ref=crisis.decision_ref,
					policy_version="pamha-local-crisis-detection-v1",
					checked_at=now,
				)
				return self._route_escalation(context, directive)
		if self.safety_provider is None:
			return EngineResponse(
				RISK_ENGINE_ID,
				context.request_id,
				EngineResponseStatus.UNAVAILABLE,
				{},
				uncertainty="No external risk assessor is configured.",
				limitations=RISK_LIMITATIONS,
			)

		try:
			directive = self.safety_provider.evaluate(
				context.principal,
				context.subject_ref,
				(),
			)
		except Exception:
			_LOGGER.exception("External risk assessment evaluation failed")
			return EngineResponse(
				RISK_ENGINE_ID,
				context.request_id,
				EngineResponseStatus.UNAVAILABLE,
				{},
				uncertainty="The external risk assessor is unavailable.",
				limitations=RISK_LIMITATIONS,
			)

		if not isinstance(directive, SafetyDirective):
			_LOGGER.error("External risk assessor returned an invalid directive")
			return self._withheld(context)
		if directive.action not in {
			SafetyAction.ALLOW,
			SafetyAction.RESTRICT,
			SafetyAction.WITHHOLD,
			SafetyAction.ESCALATE,
		}:
			return self._withheld(context)

		now = datetime.now(timezone.utc)
		checked_at = directive.checked_at.astimezone(timezone.utc)
		if (
			checked_at > now
			or now - checked_at > RISK_ASSESSMENT_MAX_AGE
		):
			return self._withheld(context)
		if directive.action == SafetyAction.WITHHOLD:
			return self._withheld(context)
		if directive.action == SafetyAction.ESCALATE:
			return self._route_escalation(context, directive)

		return EngineResponse(
			RISK_ENGINE_ID,
			context.request_id,
			EngineResponseStatus.COMPLETED,
			{
				"action": directive.action,
				"decision_ref": directive.decision_ref,
			},
			limitations=RISK_LIMITATIONS,
		)

	def _route_escalation(
		self,
		context: EngineRequestContext,
		directive: SafetyDirective,
	) -> EngineResponse:
		if self.escalation_router is None or context.subject_ref is None:
			return EngineResponse(
				RISK_ENGINE_ID,
				context.request_id,
				EngineResponseStatus.UNAVAILABLE,
				{},
				uncertainty="An external assessor required escalation, but host routing is unavailable.",
				limitations=RISK_LIMITATIONS,
			)
		try:
			handoff_ref = self.escalation_router.route(
				context.principal,
				context.subject_ref,
				request_id=context.request_id,
				decision_ref=directive.decision_ref,
			)
		except Exception:
			_LOGGER.exception("Host safety escalation routing failed")
			return EngineResponse(
				RISK_ENGINE_ID,
				context.request_id,
				EngineResponseStatus.UNAVAILABLE,
				{},
				uncertainty="The required host safety escalation could not be routed.",
				limitations=RISK_LIMITATIONS,
			)
		if not isinstance(handoff_ref, str) or not _REFERENCE.fullmatch(handoff_ref):
			_LOGGER.error("Host safety escalation router returned an invalid receipt")
			return EngineResponse(
				RISK_ENGINE_ID,
				context.request_id,
				EngineResponseStatus.UNAVAILABLE,
				{},
				uncertainty="The required host safety escalation returned an invalid receipt.",
				limitations=RISK_LIMITATIONS,
			)
		return EngineResponse(
			RISK_ENGINE_ID,
			context.request_id,
			EngineResponseStatus.COMPLETED,
			{
				"action": SafetyAction.ESCALATE,
				"handoff_ref": handoff_ref,
				"handoff_status": "routed",
			},
			limitations=RISK_LIMITATIONS,
		)

	def _withheld(
		self,
		context: EngineRequestContext,
	) -> EngineResponse:
		return EngineResponse(
			RISK_ENGINE_ID,
			context.request_id,
			EngineResponseStatus.WITHHELD,
			{},
			uncertainty="A valid, current external risk assessment is required.",
			limitations=RISK_LIMITATIONS,
		)

	# Convenience alias for callers using assessment-style engine terminology.
	def assess(
		self,
		context: EngineRequestContext,
		consent_verifier=None,
		*,
		crisis_text: str | None = None,
	) -> EngineResponse:
		return self.evaluate(
			context,
			consent_verifier,
			crisis_text=crisis_text,
		)

	def operations(self) -> tuple[EngineOperation, ...]:
		if self.consent_verifier is None:
			raise RuntimeError("A consent verifier is required to expose risk routes")
		return (
			EngineOperation(
				path=RISK_ROUTE,
				engine_id=RISK_ENGINE_ID,
				required_scope=RISK_REQUIRED_SCOPE,
				purpose=RISK_PURPOSE,
				handler=self._handle,
				subject_scoped=True,
				consent_verifier=self.consent_verifier,
				request_data_schema={
					"type": "object",
					"properties": {
						"text": {
							"type": "string",
							"minLength": 1,
							"maxLength": 16000,
						},
					},
					"maxProperties": 1,
					"additionalProperties": False,
				},
			),
		)

	def _handle(
		self,
		context: EngineRequestContext,
		data: Mapping[str, Any],
	) -> EngineResponse:
		if not isinstance(data, Mapping):
			raise TypeError("risk assessment data must be an object")
		if set(data) - {"text"}:
			raise ValueError("Risk assessment data contains unsupported fields")
		return self.evaluate(context, crisis_text=data.get("text"))


PAMHARiskEngine = RiskIntelligenceEngine


__all__ = [
	"RISK_ASSESSMENT_MAX_AGE",
	"RISK_ENGINE_ID",
	"RISK_LIMITATIONS",
	"RISK_PURPOSE",
	"RISK_REQUIRED_SCOPE",
	"RISK_ROUTE",
	"PAMHARiskEngine",
	"RiskIntelligenceEngine",
]
