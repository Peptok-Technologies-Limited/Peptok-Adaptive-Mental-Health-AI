"""PAMHA Safety decision, screening, and escalation adapters.

This package includes conservative local crisis phrase screening and validates
decisions from trusted external assessors. It does not diagnose or contact
emergency services; human escalation remains host-owned.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol

from ..integration import TenantPrincipal
from ..recommendations.intelligence.contracts import (
	ContextFact,
	SafetyAction,
	SafetyDirective,
)
from .crisis import CrisisDetection, CrisisDetector

_LOGGER = logging.getLogger(__name__)
_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
SAFETY_POLICY_VERSION = "pamha-safety-decision-adapter-v1"
SAFETY_ASSESSMENT_MAX_AGE_SECONDS = 300


@dataclass(frozen=True)
class SafetyAssessment:
	"""A scoped decision produced by a trusted external safety assessor."""

	tenant_id: str
	subject_ref: str
	decision_ref: str
	policy_version: str
	action: str
	checked_at: datetime
	expires_at: datetime
	allowed_pillars: tuple[str, ...] = ()
	blocked_resource_refs: tuple[str, ...] = ()
	approved_response: dict[str, str] | None = None

	def __post_init__(self) -> None:
		for name in ("tenant_id", "subject_ref", "decision_ref", "policy_version"):
			value = getattr(self, name)
			if not isinstance(value, str) or not _REFERENCE.fullmatch(value):
				raise ValueError(f"{name} must be a non-empty opaque reference")
		if not isinstance(self.action, str) or self.action not in {
			SafetyAction.ALLOW,
			SafetyAction.RESTRICT,
			SafetyAction.WITHHOLD,
			SafetyAction.ESCALATE,
		}:
			raise ValueError("Unsupported safety action")
		if not isinstance(self.checked_at, datetime) or self.checked_at.tzinfo is None:
			raise ValueError("checked_at must be timezone-aware")
		if not isinstance(self.expires_at, datetime) or self.expires_at.tzinfo is None:
			raise ValueError("expires_at must be timezone-aware")
		if self.expires_at <= self.checked_at:
			raise ValueError("expires_at must be later than checked_at")
		if not isinstance(self.allowed_pillars, tuple) or any(
			not isinstance(item, str)
			or item not in {"REC-001", "REC-002", "REC-003", "REC-004"}
			for item in self.allowed_pillars
		) or len(self.allowed_pillars) != len(set(self.allowed_pillars)):
			raise ValueError("allowed_pillars must contain unique supported pillar IDs")
		if self.action == SafetyAction.RESTRICT and not self.allowed_pillars:
			raise ValueError("A restricted assessment must specify allowed pillars")
		if not isinstance(self.blocked_resource_refs, tuple) or any(
			not isinstance(item, str) or not _REFERENCE.fullmatch(item)
			for item in self.blocked_resource_refs
		) or len(self.blocked_resource_refs) != len(set(self.blocked_resource_refs)):
			raise ValueError("blocked_resource_refs must contain unique opaque references")
		if self.approved_response is not None and (
			not isinstance(self.approved_response, dict)
			or any(
				not isinstance(key, str) or not _REFERENCE.fullmatch(key)
				or not isinstance(value, str) or not _REFERENCE.fullmatch(value)
				for key, value in self.approved_response.items()
			)
		):
			raise ValueError("approved_response must contain only opaque string references")


class SafetyAssessmentStore(Protocol):
	"""Trusted adapter to the authoritative, access-controlled decision store."""

	def current_for(self, tenant_id: str, subject_ref: str) -> SafetyAssessment | None:
		"""Return a current assessment or None; never infer a decision from missing data."""
		...


class HostSafetyEscalationRouter(Protocol):
	"""Host-owned, jurisdiction-configured escalation dispatch boundary."""

	def route(
		self,
		principal: TenantPrincipal,
		subject_ref: str,
		*,
		request_id: str,
		decision_ref: str,
	) -> str:
		"""Return an opaque receipt; it must not imply human acknowledgement."""
		...


class PAMHASafetyProvider:
	"""Adapt trusted assessment decisions to the recommendation safety contract.

	Missing, stale, future-dated, or incorrectly scoped assessments withhold
	ordinary recommendations. The store is responsible for authenticating its
	source and enforcing its own access, consent, and retention controls.
	"""

	def __init__(self, assessment_store: SafetyAssessmentStore):
		if not callable(getattr(assessment_store, "current_for", None)):
			raise ValueError("assessment_store must implement current_for")
		self.assessment_store = assessment_store

	def evaluate(
		self, principal: TenantPrincipal, subject_ref: str,
		facts: tuple[ContextFact, ...],
	) -> SafetyDirective:
		if not isinstance(principal, TenantPrincipal):
			raise TypeError("principal must be a verified TenantPrincipal")
		if not isinstance(subject_ref, str) or not _REFERENCE.fullmatch(subject_ref):
			raise ValueError("subject_ref must be a non-empty opaque reference")
		if not isinstance(facts, tuple) or any(
			not isinstance(fact, ContextFact) for fact in facts
		):
			raise ValueError("facts must contain ContextFact values")

		assessment = self.assessment_store.current_for(principal.tenant_id, subject_ref)
		now = datetime.now(timezone.utc)
		if assessment is None:
			return self._withhold("assessment-missing", now)
		if not isinstance(assessment, SafetyAssessment):
			_LOGGER.error("PAMHA-Safety store returned an invalid assessment")
			return self._withhold("assessment-invalid", now)
		if assessment.tenant_id != principal.tenant_id or assessment.subject_ref != subject_ref:
			_LOGGER.error("PAMHA-Safety assessment scope mismatch")
			return self._withhold("assessment-scope-mismatch", now)
		checked_at = assessment.checked_at.astimezone(timezone.utc)
		expires_at = assessment.expires_at.astimezone(timezone.utc)
		if checked_at > now or now - checked_at > timedelta(
			seconds=SAFETY_ASSESSMENT_MAX_AGE_SECONDS
		) or expires_at <= now:
			_LOGGER.warning("PAMHA-Safety assessment is stale, expired, or future-dated")
			return self._withhold("assessment-not-current", now)
		return SafetyDirective(
			action=assessment.action,
			decision_ref=assessment.decision_ref,
			policy_version=assessment.policy_version,
			checked_at=checked_at,
			allowed_pillars=assessment.allowed_pillars,
			blocked_resource_refs=assessment.blocked_resource_refs,
			approved_response=assessment.approved_response,
		)

	@staticmethod
	def _withhold(reason: str, now: datetime) -> SafetyDirective:
		return SafetyDirective(
			action=SafetyAction.WITHHOLD,
			decision_ref=f"pamha-safety:{reason}:{uuid.uuid4().hex}",
			policy_version=SAFETY_POLICY_VERSION,
			checked_at=now,
		)


__all__ = [
	"PAMHASafetyProvider",
	"SAFETY_ASSESSMENT_MAX_AGE_SECONDS",
	"SAFETY_POLICY_VERSION",
	"HostSafetyEscalationRouter",
	"SafetyAssessment",
	"SafetyAssessmentStore",
	"CrisisDetection",
	"CrisisDetector",
]
