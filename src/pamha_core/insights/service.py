from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from typing import Any, Protocol

from ..consent import verify_purpose_consent
from ..integration import TenantPrincipal, authorize_tenant
from ..intelligence.api import EngineUnavailableError
from ..intelligence.contracts import EngineRequestContext
from ..score.service import ConsentVerifier
from .contracts import (
	DATA_PURPOSE_HABIT_ANALYSIS,
	DATA_PURPOSE_JOURNAL_ANALYSIS,
	DATA_PURPOSE_WELLBEING_INSIGHTS,
	JOURNAL_ANALYSIS_METHODOLOGY_VERSION,
	JOURNAL_PATTERN_CODES,
	HabitRecord,
	InsightClassification,
	InsightRecord,
	InsightReport,
	InsightRequest,
	JournalEntry,
)
from .engine import HABIT_ANALYSIS_METHODOLOGY_VERSION, WellbeingInsightEngine

INSIGHT_GENERATE_SCOPE = "insights:generate"
MAX_JOURNAL_ANALYSIS_ENTRIES = 20
MAX_JOURNAL_HISTORY_LOOKUP = 101
MAX_HABIT_ANALYSIS_RECORDS = 100


class InsightAnalysisUnavailableError(RuntimeError):
	"""A requested analysis backend or its source data is not available."""


class JournalAndHabitHistoryProvider(Protocol):
	def journal_history(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, limit: int = 100,
	) -> tuple[dict[str, Any], ...]: ...

	def habit_history(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, limit: int = 100,
	) -> tuple[dict[str, Any], ...]: ...


class JournalAnalysisProvider(Protocol):
	def analyze_with_context(
		self,
		context: EngineRequestContext,
		entries: tuple[JournalEntry, ...],
		period_start: datetime,
		period_end: datetime,
	) -> tuple[InsightRecord, ...]: ...


class WellbeingInsightService:
	def __init__(
		self,
		engine: WellbeingInsightEngine,
		consent_verifier: ConsentVerifier,
		activity_provider: JournalAndHabitHistoryProvider | None = None,
		journal_analysis_provider: JournalAnalysisProvider | None = None,
	):
		self.engine = engine
		self.consent_verifier = consent_verifier
		self.activity_provider = activity_provider
		self.journal_analysis_provider = journal_analysis_provider

	def generate(self, principal: TenantPrincipal, tenant_id: str,
				 request: InsightRequest) -> InsightReport:
		authorize_tenant(principal, tenant_id, INSIGHT_GENERATE_SCOPE)
		self._require_consent(
			principal, request, DATA_PURPOSE_WELLBEING_INSIGHTS,
			"Active consent for wellbeing insights is required",
		)
		if request.include_journal_analysis:
			self._require_consent(
				principal, request, DATA_PURPOSE_JOURNAL_ANALYSIS,
				"Active consent for journal analysis is required",
			)
			if (
				self.activity_provider is None
				or not callable(getattr(self.activity_provider, "journal_history", None))
			):
				raise InsightAnalysisUnavailableError(
					"Journal and habit history is not configured"
				)
			if not callable(getattr(self.journal_analysis_provider, "analyze_with_context", None)):
				raise InsightAnalysisUnavailableError(
					"A journal analysis model is not configured"
				)
		if request.include_habit_analysis:
			self._require_consent(
				principal, request, DATA_PURPOSE_HABIT_ANALYSIS,
				"Active consent for habit analysis is required",
			)
			if (
				self.activity_provider is None
				or not callable(getattr(self.activity_provider, "habit_history", None))
			):
				raise InsightAnalysisUnavailableError(
					"Journal and habit history is not configured"
				)

		period_end = request.as_of.astimezone(timezone.utc)
		period_start = period_end - timedelta(days=request.period_days)
		entries = self._journal_entries(
			principal, tenant_id, request, period_start, period_end,
		) if request.include_journal_analysis else ()
		habits = self._habits(
			principal, tenant_id, request,
		) if request.include_habit_analysis else ()
		report = self.engine.analyze(request, habits)
		methodology_versions = {report.methodology_version}
		if request.include_habit_analysis:
			methodology_versions.add(HABIT_ANALYSIS_METHODOLOGY_VERSION)
		if entries:
			context = EngineRequestContext(
				principal=principal,
				request_id=uuid.uuid4().hex,
				purpose=DATA_PURPOSE_JOURNAL_ANALYSIS,
				subject_ref=request.subject_ref,
				consent_ref=request.consent_ref,
			)
			try:
				journal_insights = self.journal_analysis_provider.analyze_with_context(
					context, entries, period_start, period_end,
				)
			except EngineUnavailableError as error:
				raise InsightAnalysisUnavailableError(
					"Configured journal analysis inference is unavailable"
				) from error
			allowed_refs = {item.evidence_ref for item in entries}
			if (
				not isinstance(journal_insights, tuple)
				or len(journal_insights) > 10
				or any(
					not isinstance(item, InsightRecord)
					or item.classification is not InsightClassification.INFERRED
					or not isinstance(item.category, str)
					or item.category not in {
						f"journal_{code}" for code in JOURNAL_PATTERN_CODES
					}
					or not isinstance(item.observation, str)
					or not item.observation.strip()
					or len(item.observation) > 500
					or item.methodology_version != JOURNAL_ANALYSIS_METHODOLOGY_VERSION
					or not isinstance(item.evidence_refs, tuple)
					or not item.evidence_refs
					or any(not isinstance(ref, str) for ref in item.evidence_refs)
					or len(item.evidence_refs) != len(set(item.evidence_refs))
					or not set(item.evidence_refs).issubset(allowed_refs)
					or item.period_start != period_start
					or item.period_end != period_end
					or item.confidence is not None
					or item.suggested_next_steps != ()
					for item in journal_insights
				)
			):
				raise InsightAnalysisUnavailableError(
					"Journal analysis returned an invalid or unsupported result"
				)
			report = replace(report, insights=report.insights + journal_insights)
			methodology_versions.add(JOURNAL_ANALYSIS_METHODOLOGY_VERSION)
		return replace(
			report,
			tenant_id=principal.tenant_id,
			methodology_version="+".join(sorted(methodology_versions)),
		)

	def _journal_entries(
		self,
		principal: TenantPrincipal,
		tenant_id: str,
		request: InsightRequest,
		period_start: datetime,
		period_end: datetime,
	) -> tuple[JournalEntry, ...]:
		if self.activity_provider is None:
			raise InsightAnalysisUnavailableError("Journal history is not configured")
		try:
			records = self.activity_provider.journal_history(
				principal, tenant_id, request.subject_ref, request.consent_ref,
				limit=MAX_JOURNAL_HISTORY_LOOKUP,
			)
		except PermissionError:
			raise
		except (ConnectionError, OSError, RuntimeError, TimeoutError) as error:
			raise InsightAnalysisUnavailableError("Journal history is unavailable") from error
		if not isinstance(records, (tuple, list)):
			raise InsightAnalysisUnavailableError("Journal history returned an invalid response")
		if len(records) > MAX_JOURNAL_HISTORY_LOOKUP - 1:
			raise InsightAnalysisUnavailableError(
				"Journal history exceeded the configured lookup limit"
			)
		entries = []
		try:
			for record in records:
				if not isinstance(record, dict):
					raise TypeError("Journal records must be objects")
				created_at = _aware_datetime(record["created_at"])
				if period_start <= created_at <= period_end:
					entries.append(JournalEntry(
						evidence_ref=record["entry_id"],
						text=record["text"],
						created_at=created_at,
					))
			if len({item.evidence_ref for item in entries}) != len(entries):
				raise ValueError("Journal entry references must be unique")
			if len(entries) > MAX_JOURNAL_ANALYSIS_ENTRIES:
				raise ValueError("Journal analysis is limited to 20 entries per request")
			if sum(len(item.text) for item in entries) > 12_000:
				raise ValueError("Selected journal text exceeds the analysis input limit")
		except (KeyError, TypeError, ValueError) as error:
			raise InsightAnalysisUnavailableError(
				"Journal history contains an invalid entry"
			) from error
		return tuple(sorted(entries, key=lambda item: item.created_at))

	def _habits(
		self,
		principal: TenantPrincipal,
		tenant_id: str,
		request: InsightRequest,
	) -> tuple[HabitRecord, ...]:
		if self.activity_provider is None:
			raise InsightAnalysisUnavailableError("Habit history is not configured")
		try:
			records = self.activity_provider.habit_history(
				principal, tenant_id, request.subject_ref, request.consent_ref,
				limit=MAX_HABIT_ANALYSIS_RECORDS + 1,
			)
		except PermissionError:
			raise
		except (ConnectionError, OSError, RuntimeError, TimeoutError) as error:
			raise InsightAnalysisUnavailableError("Habit history is unavailable") from error
		if not isinstance(records, (tuple, list)):
			raise InsightAnalysisUnavailableError("Habit history returned an invalid response")
		if len(records) > MAX_HABIT_ANALYSIS_RECORDS:
			raise InsightAnalysisUnavailableError(
				"Habit analysis is limited to 100 records per request"
			)
		habits = []
		try:
			for record in records:
				if not isinstance(record, dict) or not isinstance(record["completion_dates"], list):
					raise TypeError("Habit records must contain completion date arrays")
				habits.append(HabitRecord(
					evidence_ref=record["habit_id"],
					target_per_week=record["target_per_week"],
					completion_dates=tuple(
						date.fromisoformat(item) if isinstance(item, str) else item
						for item in record["completion_dates"]
					),
				))
			if len({item.evidence_ref for item in habits}) != len(habits):
				raise ValueError("Habit references must be unique")
		except (KeyError, TypeError, ValueError) as error:
			raise InsightAnalysisUnavailableError(
				"Habit history contains an invalid record"
			) from error
		return tuple(habits)

	def _require_consent(
		self,
		principal: TenantPrincipal,
		request: InsightRequest,
		purpose: str,
		message: str,
	) -> None:
		try:
			authorized = verify_purpose_consent(
				self.consent_verifier,
				principal.tenant_id,
				request.subject_ref,
				request.consent_ref,
				purpose,
			)
		except RuntimeError as error:
			raise InsightAnalysisUnavailableError(
				"Consent status could not be verified"
			) from error
		if not authorized:
			raise PermissionError(message)


def _aware_datetime(value: object) -> datetime:
	if isinstance(value, str):
		value = datetime.fromisoformat(value.replace("Z", "+00:00"))
	if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
		raise ValueError("created_at must be timezone-aware")
	return value.astimezone(timezone.utc)