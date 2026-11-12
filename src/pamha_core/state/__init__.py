"""Provenance-preserving, in-memory longitudinal wellbeing state prototype."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Protocol

from ..integration import TenantPrincipal, authorize_tenant

DATA_PURPOSE_LONGITUDINAL_STATE = "pamha.longitudinal_state"
STATE_WRITE_SCOPE = "state:observations:write"
STATE_READ_SCOPE = "state:snapshot:read"
STATE_ERASE_SCOPE = "state:subject:erase"

_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_VALUE_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
_CLASSIFICATION_ORDER = {
	"direct_report": 0,
	"user_preference": 1,
	"platform_observed": 2,
	"model_inferred": 3,
	"professional_evidence": 4,
}


class EvidenceClass(str, Enum):
	DIRECT_REPORT = "direct_report"
	USER_PREFERENCE = "user_preference"
	PLATFORM_OBSERVED = "platform_observed"
	MODEL_INFERRED = "model_inferred"
	PROFESSIONAL_EVIDENCE = "professional_evidence"


class RetractionReason(str, Enum):
	CORRECTED = "corrected"
	WITHDRAWN = "withdrawn"
	REMOVED_BY_REQUEST = "removed_by_request"


class StateConsentVerifier(Protocol):
	def is_authorized(
		self, tenant_id: str, subject_ref: str, consent_ref: str, purpose: str,
	) -> bool:
		...


def _opaque(value: object, name: str, *, maximum: int = 160) -> str:
	if not isinstance(value, str) or not value.strip() or len(value) > maximum or not _CODE.fullmatch(value):
		raise ValueError(f"{name} must be a non-empty opaque reference")
	return value


def _aware(value: object, name: str) -> datetime:
	if (
		not isinstance(value, datetime) or value.tzinfo is None
		or value.utcoffset() is None
	):
		raise ValueError(f"{name} must be timezone-aware")
	return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class StateObservation:
	"""Minimized categorical observation; raw narratives are not accepted."""

	observation_id: str
	tenant_id: str
	subject_ref: str
	key: str
	value_code: str
	evidence_class: EvidenceClass
	source_ref: str
	observed_at: datetime
	recorded_at: datetime
	consent_ref: str
	methodology_version: str
	confidence: float | None = None
	confidence_method: str | None = None
	purpose: str = DATA_PURPOSE_LONGITUDINAL_STATE

	def __post_init__(self) -> None:
		for name in (
			"observation_id", "tenant_id", "subject_ref", "key", "source_ref",
			"consent_ref", "methodology_version",
		):
			_opaque(getattr(self, name), name)
		if not isinstance(self.value_code, str) or not _VALUE_CODE.fullmatch(self.value_code):
			raise ValueError("value_code must be a short categorical code, not free text")
		if not isinstance(self.evidence_class, EvidenceClass):
			raise ValueError("evidence_class must be an EvidenceClass")
		observed_at = _aware(self.observed_at, "observed_at")
		recorded_at = _aware(self.recorded_at, "recorded_at")
		if recorded_at < observed_at:
			raise ValueError("recorded_at must not precede observed_at")
		object.__setattr__(self, "observed_at", observed_at)
		object.__setattr__(self, "recorded_at", recorded_at)
		if self.purpose != DATA_PURPOSE_LONGITUDINAL_STATE:
			raise ValueError("Unsupported state purpose")
		if self.confidence is None:
			if self.confidence_method is not None:
				raise ValueError("confidence_method requires a numeric confidence value")
		else:
			if (
				self.evidence_class is not EvidenceClass.MODEL_INFERRED
				or isinstance(self.confidence, bool)
				or not isinstance(self.confidence, (int, float))
				or not math.isfinite(self.confidence)
				or not 0 <= self.confidence <= 1
			):
				raise ValueError("confidence must be finite in [0, 1] and only describe model-inferred evidence")
			_opaque(self.confidence_method, "confidence_method")


@dataclass(frozen=True)
class StateRetraction:
	event_id: str
	tenant_id: str
	subject_ref: str
	observation_id: str
	consent_ref: str
	reason: RetractionReason
	retracted_at: datetime

	def __post_init__(self) -> None:
		for name in ("event_id", "tenant_id", "subject_ref", "observation_id", "consent_ref"):
			_opaque(getattr(self, name), name)
		if not isinstance(self.reason, RetractionReason):
			raise ValueError("reason must be a RetractionReason")
		object.__setattr__(self, "retracted_at", _aware(self.retracted_at, "retracted_at"))


@dataclass(frozen=True)
class StateSnapshot:
	tenant_id: str
	subject_ref: str
	as_of: datetime
	history: tuple[StateObservation, ...]
	current: tuple[StateObservation, ...]
	retracted_observation_ids: tuple[str, ...]
	schema_version: str = "v1"
	confidence_semantics: str = (
		"Optional upstream model confidence only; it is not clinical certainty "
		"and is uncalibrated unless its method is independently validated."
	)

	def __post_init__(self) -> None:
		if self.schema_version != "v1":
			raise ValueError("Unsupported state snapshot schema_version")
		object.__setattr__(self, "as_of", _aware(self.as_of, "as_of"))


class LongitudinalStateModel:
	"""Small in-memory event store and deterministic projection.

	This implementation is a research prototype, not durable production storage.
	The caller supplies trusted tenant identity and a purpose-specific consent
	verifier. Reported and inferred evidence remain separate in all projections.
	"""

	def __init__(self, consent_verifier: StateConsentVerifier):
		if not callable(getattr(consent_verifier, "is_authorized", None)):
			raise ValueError("consent_verifier must implement is_authorized")
		self.consent_verifier = consent_verifier
		self._observations: dict[tuple[str, str], list[StateObservation]] = {}
		self._retractions: dict[tuple[str, str], list[StateRetraction]] = {}

	def record(self, principal: TenantPrincipal, observation: StateObservation) -> None:
		if not isinstance(observation, StateObservation):
			raise ValueError("observation must be a StateObservation")
		authorize_tenant(principal, observation.tenant_id, STATE_WRITE_SCOPE)
		self._require_consent(
			principal.tenant_id, observation.subject_ref, observation.consent_ref,
		)
		now = datetime.now(timezone.utc)
		if observation.observed_at > now or observation.recorded_at > now:
			raise ValueError("Observation timestamps must not be in the future")
		key = (principal.tenant_id, observation.subject_ref)
		records = self._observations.setdefault(key, [])
		existing = next((item for item in records if item.observation_id == observation.observation_id), None)
		if existing is not None:
			if existing != observation:
				raise ValueError("observation_id already exists with different content")
			return
		records.append(observation)

	def retract(
		self, principal: TenantPrincipal, event: StateRetraction,
	) -> None:
		if not isinstance(event, StateRetraction):
			raise ValueError("event must be a StateRetraction")
		authorize_tenant(principal, event.tenant_id, STATE_WRITE_SCOPE)
		self._require_consent(principal.tenant_id, event.subject_ref, event.consent_ref)
		if event.retracted_at > datetime.now(timezone.utc):
			raise ValueError("retracted_at must not be in the future")
		key = (principal.tenant_id, event.subject_ref)
		records = self._observations.get(key, [])
		observation = next(
			(item for item in records if item.observation_id == event.observation_id),
			None,
		)
		if observation is None or observation.consent_ref != event.consent_ref:
			raise ValueError("Retraction must reference an observation under the same consent")
		retractions = self._retractions.setdefault(key, [])
		if any(item.observation_id == event.observation_id for item in retractions):
			raise ValueError("Observation has already been retracted")
		if any(item.event_id == event.event_id for item in retractions):
			raise ValueError("Retraction event_id must be unique")
		if event.retracted_at < observation.recorded_at:
			raise ValueError("Retraction must not precede the observation record")
		retractions.append(event)

	def snapshot(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
		consent_ref: str, *, as_of: datetime | None = None,
	) -> StateSnapshot:
		authorize_tenant(principal, tenant_id, STATE_READ_SCOPE)
		subject_ref = _opaque(subject_ref, "subject_ref")
		consent_ref = _opaque(consent_ref, "consent_ref")
		self._require_consent(tenant_id, subject_ref, consent_ref)
		cutoff = _aware(as_of or datetime.now(timezone.utc), "as_of")
		if cutoff > datetime.now(timezone.utc):
			raise ValueError("as_of must not be in the future")
		key = (tenant_id, subject_ref)
		retracted = {
			event.observation_id for event in self._retractions.get(key, ())
			if event.consent_ref == consent_ref and event.retracted_at <= cutoff
		}
		history = tuple(sorted(
			(
				item for item in self._observations.get(key, ())
				if item.consent_ref == consent_ref
				and item.recorded_at <= cutoff
				and item.observed_at <= cutoff
				and item.observation_id not in retracted
			),
			key=lambda item: (
				item.key, _CLASSIFICATION_ORDER[item.evidence_class.value],
				item.observed_at, item.recorded_at, item.observation_id,
			),
		))
		latest: dict[tuple[str, EvidenceClass], StateObservation] = {}
		for item in history:
			bucket = (item.key, item.evidence_class)
			current = latest.get(bucket)
			if current is None or (
				item.observed_at, item.recorded_at, item.observation_id
			) > (
				current.observed_at, current.recorded_at, current.observation_id
			):
				latest[bucket] = item
		current_observations = tuple(sorted(
			latest.values(),
			key=lambda item: (
				item.key, _CLASSIFICATION_ORDER[item.evidence_class.value],
			),
		))
		return StateSnapshot(
			tenant_id=tenant_id,
			subject_ref=subject_ref,
			as_of=cutoff,
			history=history,
			current=current_observations,
			retracted_observation_ids=tuple(sorted(retracted)),
		)

	def delete_subject(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
	) -> int:
		authorize_tenant(principal, tenant_id, STATE_ERASE_SCOPE)
		key = (tenant_id, _opaque(subject_ref, "subject_ref"))
		deleted = len(self._observations.pop(key, ()))
		deleted += len(self._retractions.pop(key, ()))
		return deleted

	def _require_consent(
		self, tenant_id: str, subject_ref: str, consent_ref: str,
	) -> None:
		try:
			authorized = self.consent_verifier.is_authorized(
				tenant_id, subject_ref, consent_ref, DATA_PURPOSE_LONGITUDINAL_STATE,
			)
		except Exception as error:
			raise RuntimeError("Longitudinal state consent status could not be verified") from error
		if not authorized:
			raise PermissionError("Active longitudinal state consent is required")


__all__ = [
	"DATA_PURPOSE_LONGITUDINAL_STATE",
	"EvidenceClass",
	"LongitudinalStateModel",
	"RetractionReason",
	"STATE_ERASE_SCOPE",
	"STATE_READ_SCOPE",
	"STATE_WRITE_SCOPE",
	"StateObservation",
	"StateRetraction",
	"StateSnapshot",
]
