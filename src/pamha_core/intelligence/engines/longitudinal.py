from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from ...state import (
	DATA_PURPOSE_LONGITUDINAL_STATE,
	STATE_ERASE_SCOPE,
	STATE_WRITE_SCOPE,
	EvidenceClass,
	LongitudinalStateModel,
	RetractionReason,
	StateObservation,
	StateRetraction,
)
from ..api import EngineOperation
from ..contracts import (
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
)

ENGINE_ID = "longitudinal_intelligence"
OBSERVATION_ROUTE = "/v1/engines/longitudinal_intelligence/observations"
SNAPSHOT_ROUTE = "/v1/engines/longitudinal_intelligence/snapshots"
RETRACTION_ROUTE = "/v1/engines/longitudinal_intelligence/retractions"
ERASURE_ROUTE = "/v1/engines/longitudinal_intelligence/subjects/delete"
ERASURE_PURPOSE = "pamha.longitudinal_state.erase"


class LongitudinalIntelligenceEngine:
	"""Versioned service boundary over the provenance-preserving State Model."""

	def __init__(self, state_model: LongitudinalStateModel):
		self.state_model = state_model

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
		if set(data) - {"as_of"}:
			raise ValueError("Snapshot accepts only the optional as_of field")
		as_of = data.get("as_of")
		snapshot = self.state_model.snapshot(
			context.principal,
			context.tenant_id,
			context.subject_ref,
			context.consent_ref,
			as_of=_datetime(as_of, "as_of") if as_of is not None else None,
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
				"schema_version": snapshot.schema_version,
				"confidence_semantics": snapshot.confidence_semantics,
			},
			evidence_refs=tuple(item.observation_id for item in snapshot.history),
			limitations=(
				"Longitudinal patterns are not diagnoses or proof of causation.",
				"Inferred confidence is not clinical certainty.",
			),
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
		deleted = self.state_model.delete_subject(
			context.principal, context.tenant_id, data["subject_ref"],
		)
		return EngineResponse(
			engine_id=ENGINE_ID,
			request_id=context.request_id,
			status=EngineResponseStatus.COMPLETED,
			result={"deleted_state_records": deleted},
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
					"properties": {"as_of": {"type": "string", "format": "date-time"}},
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
	"ERASURE_PURPOSE",
	"ERASURE_ROUTE",
	"OBSERVATION_ROUTE",
	"RETRACTION_ROUTE",
	"SNAPSHOT_ROUTE",
	"LongitudinalIntelligenceEngine",
]
