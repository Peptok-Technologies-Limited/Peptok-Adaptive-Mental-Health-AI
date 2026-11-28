from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timezone
from hashlib import sha256
from typing import Protocol

from . import EvidenceClass, StateObservation, _opaque

_PLATFORM_ID = re.compile(r"^[a-z][a-z0-9._-]{0,47}$")


class ObservationAdapter(Protocol):
	def adapt(
		self,
		record: Mapping[str, object],
		*,
		tenant_id: str,
		subject_ref: str,
		consent_ref: str,
	) -> StateObservation: ...


class MappedHostObservationAdapter:
	"""Normalize one host's structured records to the canonical observation schema.

	Only allowlisted categorical fields are copied. Narrative text is never
	persisted, and unmapped values are rejected rather than guessed.
	"""

	def __init__(
		self,
		*,
		platform_id: str,
		observation_id_field: str,
		kind_field: str,
		value_field: str,
		source_ref_field: str,
		observed_at_field: str,
		kind_to_key: Mapping[str, str],
		values_by_kind: Mapping[str, Mapping[str, str]],
		evidence_class_by_kind: Mapping[str, EvidenceClass],
		methodology_version: str,
		clock: Callable[[], datetime] | None = None,
	):
		if not isinstance(platform_id, str) or not _PLATFORM_ID.fullmatch(platform_id):
			raise ValueError("platform_id must be a stable lowercase identifier")
		for name, value in (
			("observation_id_field", observation_id_field),
			("kind_field", kind_field),
			("value_field", value_field),
			("source_ref_field", source_ref_field),
			("observed_at_field", observed_at_field),
		):
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{name} must be a non-empty field name")
		if not isinstance(kind_to_key, Mapping) or not kind_to_key:
			raise ValueError("kind_to_key must map host observation kinds")
		if not isinstance(values_by_kind, Mapping) or set(values_by_kind) != set(kind_to_key):
			raise ValueError("values_by_kind must map every configured host kind")
		if not isinstance(evidence_class_by_kind, Mapping) or (
			set(evidence_class_by_kind) != set(kind_to_key)
		):
			raise ValueError("evidence_class_by_kind must map every configured host kind")
		for host_kind, canonical_key in kind_to_key.items():
			_opaque(host_kind, "host observation kind")
			_opaque(canonical_key, "canonical observation key")
			values = values_by_kind[host_kind]
			if not isinstance(values, Mapping) or not values:
				raise ValueError(f"Value mapping for {host_kind!r} must not be empty")
			for host_value, canonical_value in values.items():
				_opaque(host_value, "host categorical value")
				_opaque(canonical_value, "canonical categorical value")
			if not isinstance(evidence_class_by_kind[host_kind], EvidenceClass):
				raise TypeError("evidence_class_by_kind values must be EvidenceClass members")
		_opaque(methodology_version, "methodology_version")
		if clock is not None and not callable(clock):
			raise TypeError("clock must be callable")
		self.platform_id = platform_id
		self.observation_id_field = observation_id_field
		self.kind_field = kind_field
		self.value_field = value_field
		self.source_ref_field = source_ref_field
		self.observed_at_field = observed_at_field
		self.kind_to_key = dict(kind_to_key)
		self.values_by_kind = {
			kind: dict(values) for kind, values in values_by_kind.items()
		}
		self.evidence_class_by_kind = dict(evidence_class_by_kind)
		self.methodology_version = methodology_version
		self.clock = clock or (lambda: datetime.now(timezone.utc))

	def adapt(
		self,
		record: Mapping[str, object],
		*,
		tenant_id: str,
		subject_ref: str,
		consent_ref: str,
	) -> StateObservation:
		if not isinstance(record, Mapping):
			raise TypeError("host observation must be a mapping")
		host_id = _opaque(record.get(self.observation_id_field), "host observation ID")
		host_kind = _opaque(record.get(self.kind_field), "host observation kind")
		if host_kind not in self.kind_to_key:
			raise ValueError("Host observation kind is not mapped")
		host_value = _opaque(record.get(self.value_field), "host categorical value")
		canonical_value = self.values_by_kind[host_kind].get(host_value)
		if canonical_value is None:
			raise ValueError("Host categorical value is not mapped")
		host_source = _opaque(record.get(self.source_ref_field), "host source reference")
		observed_at = _parse_timestamp(record.get(self.observed_at_field))
		recorded_at = self.clock()
		if (
			not isinstance(recorded_at, datetime) or recorded_at.tzinfo is None
			or recorded_at.utcoffset() is None
		):
			raise ValueError("Adapter clock must return a timezone-aware timestamp")
		return StateObservation(
			observation_id=_host_reference(self.platform_id, host_id),
			tenant_id=tenant_id,
			subject_ref=subject_ref,
			key=self.kind_to_key[host_kind],
			value_code=canonical_value,
			evidence_class=self.evidence_class_by_kind[host_kind],
			source_ref=_host_reference(self.platform_id, host_source),
			observed_at=observed_at,
			recorded_at=recorded_at.astimezone(timezone.utc),
			consent_ref=consent_ref,
			methodology_version=self.methodology_version,
		)

	def adapt_many(
		self,
		records: Iterable[Mapping[str, object]],
		*,
		tenant_id: str,
		subject_ref: str,
		consent_ref: str,
	) -> tuple[StateObservation, ...]:
		if isinstance(records, (str, bytes, Mapping)):
			raise TypeError("records must be an iterable of host observation mappings")
		adapted = tuple(
			self.adapt(
				record,
				tenant_id=tenant_id,
				subject_ref=subject_ref,
				consent_ref=consent_ref,
			)
			for record in records
		)
		if not adapted or len(adapted) > 100:
			raise ValueError("A host observation batch must contain between 1 and 100 records")
		return adapted


class ObservationAdapterRegistry:
	def __init__(self) -> None:
		self._adapters: dict[str, ObservationAdapter] = {}

	def register(self, platform_id: str, adapter: ObservationAdapter) -> None:
		if not isinstance(platform_id, str) or not _PLATFORM_ID.fullmatch(platform_id):
			raise ValueError("platform_id must be a stable lowercase identifier")
		if not callable(getattr(adapter, "adapt", None)):
			raise TypeError("adapter must implement adapt()")
		if platform_id in self._adapters:
			raise ValueError(f"Observation adapter {platform_id!r} is already registered")
		adapter_platform_id = getattr(adapter, "platform_id", platform_id)
		if adapter_platform_id != platform_id:
			raise ValueError("Registered platform_id must match the adapter's configured platform")
		self._adapters[platform_id] = adapter

	def adapt(
		self,
		platform_id: str,
		record: Mapping[str, object],
		*,
		tenant_id: str,
		subject_ref: str,
		consent_ref: str,
	) -> StateObservation:
		if not isinstance(platform_id, str) or not _PLATFORM_ID.fullmatch(platform_id):
			raise ValueError("platform_id must be a stable lowercase identifier")
		try:
			adapter = self._adapters[platform_id]
		except KeyError as error:
			raise ValueError("No observation adapter is registered for this platform") from error
		return adapter.adapt(
			record,
			tenant_id=tenant_id,
			subject_ref=subject_ref,
			consent_ref=consent_ref,
		)


def _parse_timestamp(value: object) -> datetime:
	if isinstance(value, str):
		try:
			value = datetime.fromisoformat(value.replace("Z", "+00:00"))
		except ValueError as error:
			raise ValueError("observed_at must be an ISO 8601 timestamp") from error
	if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
		raise ValueError("observed_at must include a timezone")
	return value.astimezone(timezone.utc)


def _host_reference(platform_id: str, host_reference: str) -> str:
	reference = f"{platform_id}:{host_reference}"
	if len(reference) > 160:
		reference = f"{platform_id}:sha256:{sha256(host_reference.encode()).hexdigest()}"
	return _opaque(reference, "host reference")


__all__ = [
	"MappedHostObservationAdapter",
	"ObservationAdapter",
	"ObservationAdapterRegistry",
]
