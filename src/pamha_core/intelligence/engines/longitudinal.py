from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from ...data.deletion import DeletionOutcome
from ...state import (
	DATA_PURPOSE_LONGITUDINAL_STATE,
	STATE_ERASE_SCOPE,
	STATE_REVOKE_SCOPE,
	STATE_WRITE_SCOPE,
	EvidenceClass,
	LongitudinalAnalyzer,
	LongitudinalStateModel,
	ObservationAdapterRegistry,
	RetractionReason,
	StateObservation,
	StateRetraction,
)
from ..api import EngineOperation, EngineUnavailableError
from ..contracts import (
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
	is_pseudonymous_subject_reference,
)

ENGINE_ID = "longitudinal_intelligence"
OBSERVATION_ROUTE = "/v1/engines/longitudinal_intelligence/observations"
SNAPSHOT_ROUTE = "/v1/engines/longitudinal_intelligence/snapshots"
OBSERVATION_BATCH_ROUTE = "/v1/engines/longitudinal_intelligence/observations/batch"
ANALYSIS_ROUTE = "/v1/engines/longitudinal_intelligence/analysis"
RETRACTION_ROUTE = "/v1/engines/longitudinal_intelligence/retractions"
ERASURE_ROUTE = "/v1/engines/longitudinal_intelligence/subjects/delete"
CONSENT_REVOCATION_ROUTE = "/v1/engines/longitudinal_intelligence/consents/revoke"
ERASURE_PURPOSE = "pamha.longitudinal_state.erase"
CONSENT_REVOCATION_PURPOSE = "pamha.longitudinal_state.revoke_consent"


class SubjectDeletionCoordinator(Protocol):
	def erase_subject(
		self, tenant_id: str, subject_ref: str, *, actor_ref: str,
	) -> DeletionOutcome: ...


class LongitudinalIntelligenceEngine:
	"""Versioned service boundary over the provenance-preserving State Model."""

	def __init__(
		self,
		state_model: LongitudinalStateModel,
		deletion_coordinator: SubjectDeletionCoordinator | None = None,
		*,
		adapter_registry: ObservationAdapterRegistry | None = None,
		analyzer: LongitudinalAnalyzer | None = None,
	):
		if (
			os.environ.get("PAMHA_ENVIRONMENT") in {"staging", "production"}
			and deletion_coordinator is None
		):
			raise RuntimeError(
				"Hosted longitudinal APIs require a coordinated deletion service",
			)
		if deletion_coordinator is not None and not callable(
			getattr(deletion_coordinator, "erase_subject", None)
		):
			raise TypeError("deletion_coordinator must implement erase_subject()")
		if adapter_registry is not None and not callable(
			getattr(adapter_registry, "adapt", None)
		):
			raise TypeError("adapter_registry must implement adapt()")
		if analyzer is not None and not callable(getattr(analyzer, "analyze", None)):
			raise TypeError("analyzer must implement analyze()")
		self.state_model = state_model
		self.deletion_coordinator = deletion_coordinator
		self.adapter_registry = adapter_registry
		self.analyzer = analyzer or LongitudinalAnalyzer()

	def record(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		if context.purpose != DATA_PURPOSE_LONGITUDINAL_STATE:
			raise PermissionError("Longitudinal writes require purpose-specific consent")
		authorize_engine_context(
			context, "state:observations:write", self.state_model.consent_verifier,
		)
		if context.subject_ref is None or context.consent_ref is None:
			raise ValueError("Longitudinal writes require a subject and consent reference")
		allowed = {
			"observation_id", "key", "value_code", "evidence_class", "source_ref",
			"observed_at", "recorded_at", "methodology_version", "confidence",
			"confidence_method",
		}
		if set(data) - allowed or not {
			"observation_id", "key", "value_code", "evidence_class", "source_ref",
			"observed_at", "recorded_at", "methodology_version",
		}.issubset(data):
			raise ValueError("Observation data fields do not match contract v1")
		observation = StateObservation(
			observation_id=data["observation_id"],
			tenant_id=context.tenant_id,
			subject_ref=context.subject_ref,
			key=data["key"],
			value_code=data["value_code"],
			evidence_class=EvidenceClass(data["evidence_class"]),
			source_ref=data["source_ref"],
			observed_at=_datetime(data["observed_at"], "observed_at"),
			recorded_at=_datetime(data["recorded_at"], "recorded_at"),
			consent_ref=context.consent_ref,
			methodology_version=data["methodology_version"],
			confidence=data.get("confidence"),
			confidence_method=data.get("confidence_method"),
		)
		self.state_model.record(context.principal, observation)
		return EngineResponse(
			engine_id=ENGINE_ID,
			request_id=context.request_id,
			status=EngineResponseStatus.COMPLETED,
			result={"recorded": True, "observation_id": observation.observation_id},
		)

	def record_many(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		if context.purpose != DATA_PURPOSE_LONGITUDINAL_STATE:
			raise PermissionError("Longitudinal writes require purpose-specific consent")
		authorize_engine_context(
			context, STATE_WRITE_SCOPE, self.state_model.consent_verifier,
		)
		if context.subject_ref is None or context.consent_ref is None:
			raise ValueError("Longitudinal writes require a subject and consent reference")
		if set(data) != {"platform_id", "observations"}:
			raise ValueError("Batch observation data fields do not match contract v1")
		if self.adapter_registry is None:
			raise EngineUnavailableError("No host observation adapters are configured")
		records = data["observations"]
		if not isinstance(records, list) or not 1 <= len(records) <= 100:
			raise ValueError("A batch must contain between 1 and 100 observations")
		observations = tuple(
			self.adapter_registry.adapt(
				data["platform_id"],
				record,
				tenant_id=context.tenant_id,
				subject_ref=context.subject_ref,
				consent_ref=context.consent_ref,
			)
			for record in records
		)
		recorded = self.state_model.record_many(context.principal, observations)
		return EngineResponse(
			engine_id=ENGINE_ID,
			request_id=context.request_id,
			status=EngineResponseStatus.COMPLETED,
			result={"recorded": recorded, "observation_ids": [
				item.observation_id for item in observations
			]},
		)

	def snapshot(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		if context.purpose != DATA_PURPOSE_LONGITUDINAL_STATE:
			raise PermissionError("Longitudinal reads require purpose-specific consent")
		authorize_engine_context(
			context, "state:snapshot:read", self.state_model.consent_verifier,
		)
		if context.subject_ref is None or context.consent_ref is None:
			raise ValueError("Longitudinal reads require a subject and consent reference")
		if set(data) - {"as_of", "since", "limit"}:
			raise ValueError("Snapshot fields do not match contract v1")
		as_of = data.get("as_of")
		since = data.get("since")
		limit = data.get("limit", 1000)
		snapshot = self.state_model.snapshot(
			context.principal,
			context.tenant_id,
			context.subject_ref,
			context.consent_ref,
			as_of=_datetime(as_of, "as_of") if as_of is not None else None,
			since=_datetime(since, "since") if since is not None else None,
			limit=limit,
		)
		return EngineResponse(
			engine_id=ENGINE_ID,
			request_id=context.request_id,
			status=(
				EngineResponseStatus.COMPLETED if snapshot.history
				else EngineResponseStatus.INSUFFICIENT_EVIDENCE
			),
			result={
				"as_of": snapshot.as_of.isoformat(),
				"history": [_serialize_observation(item) for item in snapshot.history],
				"current": [_serialize_observation(item) for item in snapshot.current],
				"retracted_observation_ids": list(snapshot.retracted_observation_ids),
				"retractions": [
					{
						"event_id": item.event_id,
						"observation_id": item.observation_id,
						"reason": item.reason.value,
						"retracted_at": item.retracted_at.isoformat(),
						"retracted_by": item.retracted_by,
					}
					for item in snapshot.retractions
				],
				"truncated": snapshot.truncated,
				"schema_version": snapshot.schema_version,
				"confidence_semantics": snapshot.confidence_semantics,
			},
			evidence_refs=tuple(
				item.observation_id for item in snapshot.history[:100]
			),
			limitations=(
				"Longitudinal patterns are not diagnoses or proof of causation.",
				"Inferred confidence is not clinical certainty.",
			),
		)

	def analyze(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		if context.purpose != DATA_PURPOSE_LONGITUDINAL_STATE:
			raise PermissionError("Longitudinal analysis requires purpose-specific consent")
		authorize_engine_context(
			context, "state:snapshot:read", self.state_model.consent_verifier,
		)
		if context.subject_ref is None or context.consent_ref is None:
			raise ValueError("Longitudinal analysis requires a subject and consent reference")
		if set(data) - {"as_of", "window_days", "timezone"}:
			raise ValueError("Analysis fields do not match contract v1")
		as_of = _datetime(data["as_of"], "as_of") if "as_of" in data else datetime.now(timezone.utc)
		window_days = data.get("window_days", 30)
		timezone_name = data.get("timezone", "UTC")
		if isinstance(window_days, bool) or not isinstance(window_days, int) or not 1 <= window_days <= 365:
			raise ValueError("window_days must be between 1 and 365")
		snapshot = self.state_model.snapshot(
			context.principal,
			context.tenant_id,
			context.subject_ref,
			context.consent_ref,
			as_of=as_of,
			since=as_of - timedelta(days=window_days),
			limit=5000,
		)
		report = self.analyzer.analyze(
			snapshot.history,
			as_of=snapshot.as_of,
			window_days=window_days,
			timezone_name=timezone_name,
		)
		result = report.as_dict()
		result["truncated"] = snapshot.truncated or report.truncated
		limitations = list(report.limitations)
		if snapshot.truncated:
			limitations.append(
				"Analysis used the most recent 5,000 observations in the requested window."
			)
		if report.truncated:
			limitations.append("Analysis results were capped at 100 groups.")
		has_findings = bool(
			report.changes or report.temporal_patterns or report.associations
		)
		return EngineResponse(
			engine_id=ENGINE_ID,
			request_id=context.request_id,
			status=(
				EngineResponseStatus.COMPLETED
				if has_findings else EngineResponseStatus.INSUFFICIENT_EVIDENCE
			),
			result=result,
			evidence_refs=report.evidence_refs,
			limitations=tuple(limitations),
		)

	def retract(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		if context.purpose != DATA_PURPOSE_LONGITUDINAL_STATE:
			raise PermissionError("Longitudinal retractions require purpose-specific consent")
		authorize_engine_context(
			context, STATE_WRITE_SCOPE, self.state_model.consent_verifier,
		)
		if context.subject_ref is None or context.consent_ref is None:
			raise ValueError("Retractions require a subject and consent reference")
		if set(data) != {"event_id", "observation_id", "reason", "retracted_at"}:
			raise ValueError("Retraction fields do not match contract v1")
		event = StateRetraction(
			event_id=data["event_id"],
			tenant_id=context.tenant_id,
			subject_ref=context.subject_ref,
			observation_id=data["observation_id"],
			consent_ref=context.consent_ref,
			reason=RetractionReason(data["reason"]),
			retracted_at=_datetime(data["retracted_at"], "retracted_at"),
		)
		self.state_model.retract(context.principal, event)
		return EngineResponse(
			engine_id=ENGINE_ID,
			request_id=context.request_id,
			status=EngineResponseStatus.COMPLETED,
			result={"retracted": True, "observation_id": event.observation_id},
		)

	def erase_subject(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		if context.purpose != ERASURE_PURPOSE:
			raise PermissionError("Subject erasure requires its designated purpose")
		authorize_engine_context(context, STATE_ERASE_SCOPE)
		if set(data) != {"subject_ref"}:
			raise ValueError("Subject erasure accepts subject_ref only")
		if self.deletion_coordinator is None:
			raise EngineUnavailableError("Coordinated subject deletion is not configured")
		subject_ref = data["subject_ref"]
		outcome = self.deletion_coordinator.erase_subject(
			context.tenant_id,
			subject_ref,
			actor_ref=context.principal.subject,
		)
		if not isinstance(outcome, DeletionOutcome):
			raise RuntimeError("Deletion coordinator returned an invalid outcome")
		return EngineResponse(
			engine_id=ENGINE_ID,
			request_id=context.request_id,
			status=EngineResponseStatus.COMPLETED,
			result={
				"deletion_request_id": outcome.request_id,
				"deletion_status": outcome.status,
				"complete": outcome.complete,
				"deleted_records": outcome.deleted_records,
				"targets": [
					{
						"target": receipt.target,
						"status": receipt.status,
						"deleted_count": receipt.deleted_count,
						"error_code": receipt.error_code,
					}
					for receipt in outcome.targets
				],
			},
		)

	def revoke_consent(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		if context.purpose != CONSENT_REVOCATION_PURPOSE:
			raise PermissionError("Consent revocation requires its designated purpose")
		authorize_engine_context(context, STATE_REVOKE_SCOPE)
		if set(data) != {"subject_ref", "consent_ref"}:
			raise ValueError("Consent revocation accepts subject_ref and consent_ref only")
		if (
			os.environ.get("PAMHA_ENVIRONMENT") in {"staging", "production"}
			and not is_pseudonymous_subject_reference(data["subject_ref"])
		):
			raise ValueError("Subject references must be pseudonymous in hosted environments")
		deleted = self.state_model.revoke_consent(
			context.principal,
			context.tenant_id,
			data["subject_ref"],
			data["consent_ref"],
		)
		return EngineResponse(
			engine_id=ENGINE_ID,
			request_id=context.request_id,
			status=EngineResponseStatus.COMPLETED,
			result={"revoked": True, "deleted_records": deleted},
		)

	def operations(self) -> tuple[EngineOperation, ...]:
		verifier = self.state_model.consent_verifier
		return (
			EngineOperation(
				path=OBSERVATION_ROUTE,
				engine_id=ENGINE_ID,
				required_scope="state:observations:write",
				purpose=DATA_PURPOSE_LONGITUDINAL_STATE,
				handler=self.record,
				consent_verifier=verifier,
				request_data_schema={
					"type": "object",
					"required": [
						"observation_id", "key", "value_code", "evidence_class",
						"source_ref", "observed_at", "recorded_at", "methodology_version",
					],
					"properties": {
						"observation_id": {"type": "string"},
						"key": {"type": "string"},
						"value_code": {"type": "string"},
						"evidence_class": {
							"type": "string",
							"enum": [
								"direct_report", "user_preference", "platform_observed",
								"model_inferred", "professional_evidence",
							],
						},
						"source_ref": {"type": "string"},
						"observed_at": {"type": "string", "format": "date-time"},
						"recorded_at": {"type": "string", "format": "date-time"},
						"methodology_version": {"type": "string"},
						"confidence": {"type": ["number", "null"], "minimum": 0, "maximum": 1},
						"confidence_method": {"type": ["string", "null"]},
					},
					"additionalProperties": False,
				},
			),
			EngineOperation(
				path=OBSERVATION_BATCH_ROUTE,
				engine_id=ENGINE_ID,
				required_scope=STATE_WRITE_SCOPE,
				purpose=DATA_PURPOSE_LONGITUDINAL_STATE,
				handler=self.record_many,
				consent_verifier=verifier,
				request_data_schema={
					"type": "object",
					"required": ["platform_id", "observations"],
					"properties": {
						"platform_id": {
							"type": "string", "pattern": "^[a-z][a-z0-9._-]{0,47}$",
						},
						"observations": {
							"type": "array", "minItems": 1, "maxItems": 100,
							"items": {"type": "object", "maxProperties": 32},
						},
					},
					"additionalProperties": False,
				},
			),
			EngineOperation(
				path=RETRACTION_ROUTE,
				engine_id=ENGINE_ID,
				required_scope=STATE_WRITE_SCOPE,
				purpose=DATA_PURPOSE_LONGITUDINAL_STATE,
				handler=self.retract,
				consent_verifier=verifier,
				request_data_schema={
					"type": "object",
					"required": ["event_id", "observation_id", "reason", "retracted_at"],
					"properties": {
						"event_id": {"type": "string"},
						"observation_id": {"type": "string"},
						"reason": {
							"type": "string",
							"enum": ["corrected", "withdrawn", "removed_by_request"],
						},
						"retracted_at": {"type": "string", "format": "date-time"},
					},
					"additionalProperties": False,
				},
			),
			EngineOperation(
				path=SNAPSHOT_ROUTE,
				engine_id=ENGINE_ID,
				required_scope="state:snapshot:read",
				purpose=DATA_PURPOSE_LONGITUDINAL_STATE,
				handler=self.snapshot,
				consent_verifier=verifier,
				request_data_schema={
					"type": "object",
					"properties": {
						"as_of": {"type": "string", "format": "date-time"},
						"since": {"type": "string", "format": "date-time"},
						"limit": {"type": "integer", "minimum": 1, "maximum": 5000},
					},
					"additionalProperties": False,
				},
			),
			EngineOperation(
				path=ANALYSIS_ROUTE,
				engine_id=ENGINE_ID,
				required_scope="state:snapshot:read",
				purpose=DATA_PURPOSE_LONGITUDINAL_STATE,
				handler=self.analyze,
				consent_verifier=verifier,
				request_data_schema={
					"type": "object",
					"properties": {
						"as_of": {"type": "string", "format": "date-time"},
						"window_days": {"type": "integer", "minimum": 1, "maximum": 365},
						"timezone": {"type": "string", "minLength": 1, "maxLength": 64},
					},
					"additionalProperties": False,
				},
			),
			EngineOperation(
				path=ERASURE_ROUTE,
				engine_id=ENGINE_ID,
				required_scope=STATE_ERASE_SCOPE,
				purpose=ERASURE_PURPOSE,
				handler=self.erase_subject,
				subject_scoped=False,
				request_data_schema={
					"type": "object",
					"required": ["subject_ref"],
					"properties": {"subject_ref": {"type": "string", "minLength": 1}},
					"additionalProperties": False,
				},
			),
			EngineOperation(
				path=CONSENT_REVOCATION_ROUTE,
				engine_id=ENGINE_ID,
				required_scope=STATE_REVOKE_SCOPE,
				purpose=CONSENT_REVOCATION_PURPOSE,
				handler=self.revoke_consent,
				subject_scoped=False,
				request_data_schema={
					"type": "object",
					"required": ["subject_ref", "consent_ref"],
					"properties": {
						"subject_ref": {"type": "string", "minLength": 1, "maxLength": 160},
						"consent_ref": {"type": "string", "minLength": 1, "maxLength": 160},
					},
					"additionalProperties": False,
				},
			),
		)


def _datetime(value: Any, name: str) -> datetime:
	if isinstance(value, str):
		try:
			value = datetime.fromisoformat(value.replace("Z", "+00:00"))
		except ValueError as error:
			raise ValueError(f"{name} must be a timezone-aware timestamp") from error
	if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
		raise ValueError(f"{name} must be a timezone-aware timestamp")
	return value


def _serialize_observation(observation: StateObservation) -> dict[str, Any]:
	return {
		"observation_id": observation.observation_id,
		"key": observation.key,
		"value_code": observation.value_code,
		"evidence_class": observation.evidence_class.value,
		"source_ref": observation.source_ref,
		"observed_at": observation.observed_at.isoformat(),
		"recorded_at": observation.recorded_at.isoformat(),
		"methodology_version": observation.methodology_version,
		"confidence": observation.confidence,
		"confidence_method": observation.confidence_method,
		"recorded_by": observation.recorded_by,
		"expires_at": observation.expires_at.isoformat() if observation.expires_at else None,
	}


__all__ = [
	"ENGINE_ID",
	"ANALYSIS_ROUTE",
	"CONSENT_REVOCATION_PURPOSE",
	"CONSENT_REVOCATION_ROUTE",
	"ERASURE_PURPOSE",
	"ERASURE_ROUTE",
	"OBSERVATION_BATCH_ROUTE",
	"OBSERVATION_ROUTE",
	"RETRACTION_ROUTE",
	"SNAPSHOT_ROUTE",
	"LongitudinalIntelligenceEngine",
]
