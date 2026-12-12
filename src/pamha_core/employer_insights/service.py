from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from ..consent import verify_purpose_consent
from ..integration import TenantPrincipal, authorize_tenant
from ..security_audit import SecurityAuditEvent, SecurityAuditSink
from .contracts import (
	EMPLOYER_INSIGHTS_PURPOSE,
	EmployerInsightObservation,
	EmployerInsightReport,
)
from .engine import EmployerInsightsEngine
from .storage import EmployerInsightsRepository

EMPLOYER_INSIGHTS_READ_SCOPE = "enterprise_insights:read"
EMPLOYER_INSIGHTS_WRITE_SCOPE = "enterprise_insights:observations:write"
EMPLOYER_INSIGHTS_DELETE_SCOPE = "enterprise_insights:subjects:delete"


class EmployerInsightsUnavailableError(RuntimeError):
	"""A consent, storage, or audit dependency could not be verified."""


class EmployerInsightsService:
	def __init__(
		self,
		repository: EmployerInsightsRepository,
		consent_verifier,
		audit_sink: SecurityAuditSink,
		engine: EmployerInsightsEngine | None = None,
		*,
		clock=None,
	):
		if not callable(getattr(repository, "add_observation", None)):
			raise TypeError("repository must implement the employer insights contract")
		if not callable(getattr(consent_verifier, "is_authorized", None)):
			raise TypeError("a purpose-specific consent verifier is required")
		if not callable(getattr(audit_sink, "record", None)):
			raise TypeError("a security audit sink is required")
		if engine is not None and not isinstance(engine, EmployerInsightsEngine):
			raise TypeError("engine must be an EmployerInsightsEngine")
		if clock is not None and not callable(clock):
			raise TypeError("clock must be callable")
		self.repository = repository
		self.consent_verifier = consent_verifier
		self.audit_sink = audit_sink
		self.engine = engine or EmployerInsightsEngine()
		self.clock = clock or (lambda: datetime.now(timezone.utc))

	def ingest(
		self,
		principal: TenantPrincipal,
		observation: EmployerInsightObservation,
		request_id: str,
	) -> None:
		authorize_tenant(principal, principal.tenant_id, EMPLOYER_INSIGHTS_WRITE_SCOPE)
		self._require_live_consent(principal.tenant_id, observation)
		self._audit(principal, request_id, "observation_ingest", "allow")
		self.repository.add_observation(principal.tenant_id, observation)

	def report(
		self, principal: TenantPrincipal, request_id: str,
	) -> EmployerInsightReport:
		authorize_tenant(principal, principal.tenant_id, EMPLOYER_INSIGHTS_READ_SCOPE)
		now = self._now()
		current_week_start = now.replace(
			hour=0, minute=0, second=0, microsecond=0,
		) - timedelta(days=now.weekday())
		period_end = current_week_start
		period_start = period_end - timedelta(days=7)
		self._audit(principal, request_id, "insight_read", "allow")
		revoked_subjects = self._revoked_subjects(
			principal.tenant_id,
			self.repository.subject_consent_refs(principal.tenant_id),
		)
		if revoked_subjects:
			for subject_id in revoked_subjects:
				self._audit(
					principal, request_id, "consent_revocation_cleanup", "allow",
				)
				self.repository.erase_subject(
					principal.tenant_id, subject_id, period_start,
				)
			return self.engine.analyze((), period_start, period_end)

		cached = self.repository.cached_period(principal.tenant_id, period_start)
		if cached is not None:
			return cached
		if self.repository.is_period_suppressed(principal.tenant_id, period_start):
			return self.engine.analyze((), period_start, period_end)
		observations = self.repository.observations_since(
			principal.tenant_id,
			period_start - timedelta(weeks=52),
		)
		previous_period_start = period_start - timedelta(days=7)
		seasonal_period_start = period_start - timedelta(weeks=52)
		report = self.engine.analyze(
			observations,
			period_start,
			period_end,
			prior_period_suppressed=self.repository.is_period_suppressed(
				principal.tenant_id, previous_period_start,
			),
			seasonal_period_suppressed=self.repository.is_period_suppressed(
				principal.tenant_id, seasonal_period_start,
			),
		)
		stored = self.repository.save_period_if_absent(principal.tenant_id, report)
		return stored if stored is not None else self.engine.analyze((), period_start, period_end)

	def delete_subject(
		self,
		principal: TenantPrincipal,
		subject_id: str,
		request_id: str,
	) -> int:
		authorize_tenant(principal, principal.tenant_id, EMPLOYER_INSIGHTS_DELETE_SCOPE)
		now = self._now()
		week_start = now.replace(
			hour=0, minute=0, second=0, microsecond=0,
		) - timedelta(days=now.weekday() + 7)
		self._audit(principal, request_id, "subject_erasure", "allow")
		return self.repository.erase_subject(
			principal.tenant_id, subject_id, week_start,
		)

	def _require_live_consent(
		self, tenant_id: str, observation: EmployerInsightObservation,
	) -> None:
		try:
			authorized = verify_purpose_consent(
				self.consent_verifier,
				tenant_id,
				observation.subject_id,
				observation.consent_ref,
				EMPLOYER_INSIGHTS_PURPOSE,
			)
		except RuntimeError as error:
			raise EmployerInsightsUnavailableError(
				"Consent status could not be verified",
			) from error
		if not authorized:
			raise PermissionError("Active employer insights consent is required")

	def _revoked_subjects(
		self,
		tenant_id: str,
		consent_refs_by_subject: dict[str, tuple[str, ...]],
	) -> frozenset[str]:
		revoked = set()
		for subject_id, consent_refs in consent_refs_by_subject.items():
			for consent_ref in consent_refs:
				try:
					authorized = verify_purpose_consent(
						self.consent_verifier,
						tenant_id,
						subject_id,
						consent_ref,
						EMPLOYER_INSIGHTS_PURPOSE,
					)
				except RuntimeError as error:
					raise EmployerInsightsUnavailableError(
						"Consent status could not be verified",
					) from error
				if not authorized:
					revoked.add(subject_id)
					break
		return frozenset(revoked)

	def _audit(
		self,
		principal: TenantPrincipal,
		request_id: str,
		action: str,
		decision: str,
	) -> None:
		try:
			self.audit_sink.record(SecurityAuditEvent(
				event_id=str(uuid.uuid4()),
				request_id=request_id,
				tenant_id=principal.tenant_id,
				actor_ref=principal.subject,
				engine_id="employer_insights",
				purpose=EMPLOYER_INSIGHTS_PURPOSE,
				action=action,
				decision=decision,
				occurred_at=self._now(),
			))
		except Exception as error:
			raise EmployerInsightsUnavailableError(
				"Employer insight audit event could not be persisted",
			) from error

	def _now(self) -> datetime:
		now = self.clock()
		if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
			raise EmployerInsightsUnavailableError("Employer insight clock is unavailable")
		return now.astimezone(timezone.utc)
