"""Provenance-preserving longitudinal wellbeing state services."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from typing import Protocol

from ..integration import TenantPrincipal, authorize_tenant
from ..intelligence.contracts import EngineConsentVerifier as StateConsentVerifier
from ..data.governance.retention import (
	DataRetentionPolicy,
	retention_expiry,
	validate_retention_policy,
)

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
	recorded_by: str | None = None
	expires_at: datetime | None = None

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
		if self.recorded_by is not None:
			_opaque(self.recorded_by, "recorded_by")
		if self.expires_at is not None:
			object.__setattr__(self, "expires_at", _aware(self.expires_at, "expires_at"))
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
	retracted_by: str | None = None

	def __post_init__(self) -> None:
		for name in ("event_id", "tenant_id", "subject_ref", "observation_id", "consent_ref"):
			_opaque(getattr(self, name), name)
		if not isinstance(self.reason, RetractionReason):
			raise ValueError("reason must be a RetractionReason")
		object.__setattr__(self, "retracted_at", _aware(self.retracted_at, "retracted_at"))
		if self.retracted_by is not None:
			_opaque(self.retracted_by, "retracted_by")


@dataclass(frozen=True)
class StateSnapshot:
	tenant_id: str
	subject_ref: str
	as_of: datetime
	history: tuple[StateObservation, ...]
	current: tuple[StateObservation, ...]
	retracted_observation_ids: tuple[str, ...]
	retractions: tuple[StateRetraction, ...] = ()
	schema_version: str = "v1"
	confidence_semantics: str = (
		"Optional upstream model confidence only; it is not clinical certainty "
		"and is uncalibrated unless its method is independently validated."
	)

	def __post_init__(self) -> None:
		if self.schema_version != "v1":
			raise ValueError("Unsupported state snapshot schema_version")
		object.__setattr__(self, "as_of", _aware(self.as_of, "as_of"))


class StateRepository(Protocol):
	def add_observation(self, observation: StateObservation) -> None: ...
	def observation(
		self, tenant_id: str, subject_ref: str, observation_id: str,
	) -> StateObservation | None: ...
	def observations(self, tenant_id: str, subject_ref: str) -> tuple[StateObservation, ...]: ...
	def add_retraction(self, event: StateRetraction) -> None: ...
	def retractions(self, tenant_id: str, subject_ref: str) -> tuple[StateRetraction, ...]: ...
	def delete_subject(self, tenant_id: str, subject_ref: str) -> int: ...
	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool: ...


class InMemoryStateRepository:
	"""Default process-local repository retained for compatibility and tests."""

	def __init__(self) -> None:
		self._observations: dict[tuple[str, str], list[StateObservation]] = {}
		self._retractions: dict[tuple[str, str], list[StateRetraction]] = {}

	def add_observation(self, observation: StateObservation) -> None:
		key = (observation.tenant_id, observation.subject_ref)
		records = self._observations.setdefault(key, [])
		existing = next(
			(item for item in records if item.observation_id == observation.observation_id),
			None,
		)
		if existing is not None:
			if existing != observation:
				raise ValueError("observation_id already exists with different content")
			return
		records.append(observation)

	def observation(
		self, tenant_id: str, subject_ref: str, observation_id: str,
	) -> StateObservation | None:
		return next(
			(
				item for item in self._observations.get((tenant_id, subject_ref), ())
				if item.observation_id == observation_id
			),
			None,
		)

	def observations(self, tenant_id: str, subject_ref: str) -> tuple[StateObservation, ...]:
		return tuple(self._observations.get((tenant_id, subject_ref), ()))

	def add_retraction(self, event: StateRetraction) -> None:
		key = (event.tenant_id, event.subject_ref)
		records = self._retractions.setdefault(key, [])
		if any(item.observation_id == event.observation_id for item in records):
			raise ValueError("Observation has already been retracted")
		if any(
			item.event_id == event.event_id
			for (tenant_id, _), tenant_records in self._retractions.items()
			if tenant_id == event.tenant_id
			for item in tenant_records
		):
			raise ValueError("Retraction event_id must be unique within the tenant")
		records.append(event)

	def retractions(self, tenant_id: str, subject_ref: str) -> tuple[StateRetraction, ...]:
		return tuple(self._retractions.get((tenant_id, subject_ref), ()))

	def delete_subject(self, tenant_id: str, subject_ref: str) -> int:
		key = (tenant_id, subject_ref)
		deleted = len(self._observations.pop(key, ()))
		deleted += len(self._retractions.pop(key, ()))
		return deleted

	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool:
		key = (tenant_id, subject_ref)
		return bool(self._observations.get(key) or self._retractions.get(key))

	def purge_expired(
		self, now: datetime | None = None, *, tenant_id: str | None = None,
	) -> int:
		cutoff = now or datetime.now(timezone.utc)
		if cutoff.tzinfo is None or cutoff.utcoffset() is None:
			raise ValueError("now must include a timezone")
		deleted = 0
		keys = tuple(self._observations)
		for key in keys:
			if tenant_id is not None and key[0] != tenant_id:
				continue
			records = self._observations[key]
			expired_ids = {
				item.observation_id for item in records
				if item.expires_at is not None and item.expires_at <= cutoff
			}
			if expired_ids:
				self._observations[key] = [
					item for item in records if item.observation_id not in expired_ids
				]
				retractions = self._retractions.get(key, [])
				self._retractions[key] = [
					item for item in retractions
					if item.observation_id not in expired_ids
				]
				deleted += len(expired_ids)
				if not self._observations[key]:
					del self._observations[key]
		return deleted


class LongitudinalStateModel:
	"""Consent-gated event service and deterministic projection.

	The default is process-local for backwards compatibility. Supply a durable
	repository for persistence; production requires an encrypted, access-isolated
	database backend. Reported and inferred evidence remain separate.
	"""

	def __init__(
		self,
		consent_verifier: StateConsentVerifier,
		repository: StateRepository | None = None,
		*,
		retention_policy: DataRetentionPolicy | None = None,
	):
		if not callable(getattr(consent_verifier, "is_authorized", None)):
			raise ValueError("consent_verifier must implement is_authorized")
		self.consent_verifier = consent_verifier
		validate_retention_policy(retention_policy)
		self.retention_policy = retention_policy
		if repository is None:
			repository = InMemoryStateRepository()
		if not all(callable(getattr(repository, name, None)) for name in (
			"add_observation", "observation", "observations",
			"add_retraction", "retractions", "delete_subject",
			"contains_subject",
		)):
			raise ValueError("repository must implement the StateRepository contract")
		self.repository = repository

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
		expires_at = retention_expiry(
			self.retention_policy, "longitudinal_state",
			created_at=observation.recorded_at,
		)
		self.repository.add_observation(replace(
			observation, recorded_by=principal.subject, expires_at=expires_at,
		))

	def retract(
		self, principal: TenantPrincipal, event: StateRetraction,
	) -> None:
		if not isinstance(event, StateRetraction):
			raise ValueError("event must be a StateRetraction")
		authorize_tenant(principal, event.tenant_id, STATE_WRITE_SCOPE)
		self._require_consent(principal.tenant_id, event.subject_ref, event.consent_ref)
		if event.retracted_at > datetime.now(timezone.utc):
			raise ValueError("retracted_at must not be in the future")
		observation = self.repository.observation(
			principal.tenant_id, event.subject_ref, event.observation_id,
		)
		if observation is None or observation.consent_ref != event.consent_ref:
			raise ValueError("Retraction must reference an observation under the same consent")
		if event.retracted_at < observation.recorded_at:
			raise ValueError("Retraction must not precede the observation record")
		self.repository.add_retraction(replace(event, retracted_by=principal.subject))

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
		observations = self.repository.observations(tenant_id, subject_ref)
		retractions = self.repository.retractions(tenant_id, subject_ref)
		as_of_retractions = tuple(
			sorted(
				(
					event for event in retractions
					if event.consent_ref == consent_ref
					and event.retracted_at <= cutoff
				),
				key=lambda event: (event.retracted_at, event.event_id),
			)
		)
		retracted = {
			event.observation_id for event in as_of_retractions
		}
		history = tuple(sorted(
			(
				item for item in observations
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
			retractions=as_of_retractions,
		)

	def delete_subject(
		self, principal: TenantPrincipal, tenant_id: str, subject_ref: str,
	) -> int:
		authorize_tenant(principal, tenant_id, STATE_ERASE_SCOPE)
		return self.repository.delete_subject(
			tenant_id, _opaque(subject_ref, "subject_ref"),
		)

	def purge_expired(
		self, principal: TenantPrincipal, tenant_id: str,
		now: datetime | None = None,
	) -> int:
		authorize_tenant(principal, tenant_id, STATE_ERASE_SCOPE)
		purge = getattr(self.repository, "purge_expired", None)
		if not callable(purge):
			raise RuntimeError("Configured state repository cannot purge expired observations")
		return int(purge(now, tenant_id=tenant_id))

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
	"STATE_ERASE_SCOPE",
	"STATE_READ_SCOPE",
	"STATE_WRITE_SCOPE",
	"EvidenceClass",
	"InMemoryStateRepository",
	"LongitudinalStateModel",
	"RetractionReason",
	"StateObservation",
	"StateRepository",
	"StateRetraction",
	"StateSnapshot",
]
