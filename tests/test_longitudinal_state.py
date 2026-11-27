from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.state import (
	DATA_PURPOSE_LONGITUDINAL_STATE,
	STATE_ERASE_SCOPE,
	STATE_READ_SCOPE,
	STATE_WRITE_SCOPE,
	EvidenceClass,
	LongitudinalStateModel,
	RetractionReason,
	StateObservation,
	StateRetraction,
)
from pamha_core.state.storage import SQLiteStateRepository

TENANT = "tenant:state-test"
SUBJECT = "subject:state-test"
CONSENT = "consent:state-test"
BASE = datetime.now(timezone.utc) - timedelta(hours=4)


class Consent:
	def __init__(self):
		self.active = True
		self.calls = []

	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		self.calls.append((tenant_id, subject_ref, consent_ref, purpose))
		return self.active and consent_ref == CONSENT


def _principal(*scopes):
	return TenantPrincipal(TENANT, "integration:state-test", frozenset(scopes))


def _observation(
	observation_id, value, *, evidence_class=EvidenceClass.DIRECT_REPORT,
	observed_at=BASE, confidence=None, confidence_method=None, consent_ref=CONSENT,
):
	return StateObservation(
		observation_id=observation_id,
		tenant_id=TENANT,
		subject_ref=SUBJECT,
		key="stress",
		value_code=value,
		evidence_class=evidence_class,
		source_ref=f"source:{observation_id}",
		observed_at=observed_at,
		recorded_at=observed_at + timedelta(minutes=1),
		consent_ref=consent_ref,
		methodology_version="state-method-v1",
		confidence=confidence,
		confidence_method=confidence_method,
	)


def test_snapshot_preserves_reported_and_inferred_state_as_separate_evidence():
	consent = Consent()
	model = LongitudinalStateModel(consent)
	principal = _principal(STATE_WRITE_SCOPE, STATE_READ_SCOPE)
	reported = _observation("observation:reported", "high")
	inferred = _observation(
		"observation:inferred", "moderate",
		evidence_class=EvidenceClass.MODEL_INFERRED,
		observed_at=BASE + timedelta(hours=1),
		confidence=0.62,
		confidence_method="validated-method-v1",
	)
	model.record(principal, reported)
	model.record(principal, inferred)

	snapshot = model.snapshot(principal, TENANT, SUBJECT, CONSENT)

	assert snapshot.schema_version == "v1"
	assert len(snapshot.history) == 2
	assert {item.evidence_class for item in snapshot.current} == {
		EvidenceClass.DIRECT_REPORT, EvidenceClass.MODEL_INFERRED,
	}
	assert next(
		item for item in snapshot.current
		if item.evidence_class is EvidenceClass.DIRECT_REPORT
	).value_code == "high"
	inferred_current = next(
		item for item in snapshot.current
		if item.evidence_class is EvidenceClass.MODEL_INFERRED
	)
	assert inferred_current.confidence == 0.62
	assert "not clinical certainty" in snapshot.confidence_semantics
	assert consent.calls[-1][-1] == DATA_PURPOSE_LONGITUDINAL_STATE


def test_historical_snapshot_excludes_future_observations_and_selects_latest_by_class():
	model = LongitudinalStateModel(Consent())
	principal = _principal(STATE_WRITE_SCOPE, STATE_READ_SCOPE)
	first = _observation("observation:first", "high", observed_at=BASE)
	second_time = BASE + timedelta(hours=2)
	second = _observation("observation:second", "low", observed_at=second_time)
	model.record(principal, first)
	model.record(principal, second)

	before_update = model.snapshot(
		principal, TENANT, SUBJECT, CONSENT, as_of=BASE + timedelta(hours=1),
	)
	after_update = model.snapshot(
		principal, TENANT, SUBJECT, CONSENT, as_of=BASE + timedelta(hours=3),
	)

	assert [item.value_code for item in before_update.history] == ["high"]
	assert [item.observation_id for item in after_update.current] == ["observation:second"]


def test_retraction_updates_current_state_without_rewriting_history():
	model = LongitudinalStateModel(Consent())
	principal = _principal(STATE_WRITE_SCOPE, STATE_READ_SCOPE)
	observation = _observation("observation:corrected", "high")
	model.record(principal, observation)
	retraction = StateRetraction(
		event_id="event:retract",
		tenant_id=TENANT,
		subject_ref=SUBJECT,
		observation_id=observation.observation_id,
		consent_ref=CONSENT,
		reason=RetractionReason.CORRECTED,
		retracted_at=BASE + timedelta(hours=1),
	)
	model.retract(principal, retraction)

	before_retraction = model.snapshot(
		principal, TENANT, SUBJECT, CONSENT, as_of=BASE + timedelta(minutes=30),
	)
	after_retraction = model.snapshot(
		principal, TENANT, SUBJECT, CONSENT, as_of=BASE + timedelta(hours=2),
	)

	assert len(before_retraction.history) == 1
	assert after_retraction.history == ()
	assert after_retraction.retracted_observation_ids == (observation.observation_id,)


def test_retraction_requires_same_subject_and_consent_and_cannot_repeat():
	model = LongitudinalStateModel(Consent())
	principal = _principal(STATE_WRITE_SCOPE)
	observation = _observation("observation:one", "high")
	model.record(principal, observation)
	event = StateRetraction(
		"event:one", TENANT, SUBJECT, observation.observation_id, CONSENT,
		RetractionReason.WITHDRAWN, BASE + timedelta(hours=1),
	)
	model.retract(principal, event)
	with pytest.raises(ValueError, match="already been retracted"):
		model.retract(principal, event)


def test_consent_is_required_for_record_and_read_but_not_subject_erasure():
	consent = Consent()
	model = LongitudinalStateModel(consent)
	principal = _principal(STATE_WRITE_SCOPE, STATE_READ_SCOPE, STATE_ERASE_SCOPE)
	consent.active = False

	with pytest.raises(PermissionError, match="consent"):
		model.record(principal, _observation("observation:blocked", "high"))
	with pytest.raises(PermissionError, match="consent"):
		model.snapshot(principal, TENANT, SUBJECT, CONSENT)
	assert model.delete_subject(principal, TENANT, SUBJECT) == 0


def test_subject_erasure_removes_observations_and_retractions():
	model = LongitudinalStateModel(Consent())
	principal = _principal(STATE_WRITE_SCOPE, STATE_ERASE_SCOPE, STATE_READ_SCOPE)
	observation = _observation("observation:erase", "high")
	model.record(principal, observation)
	model.retract(principal, StateRetraction(
		"event:erase", TENANT, SUBJECT, observation.observation_id, CONSENT,
		RetractionReason.CORRECTED, BASE + timedelta(hours=1),
	))

	assert model.delete_subject(principal, TENANT, SUBJECT) == 2
	assert model.snapshot(principal, TENANT, SUBJECT, CONSENT).history == ()


def test_state_records_require_scope_tenant_and_known_consent():
	model = LongitudinalStateModel(Consent())
	observation = _observation("observation:auth", "high")

	with pytest.raises(PermissionError, match="Missing required scope"):
		model.record(_principal(), observation)
	with pytest.raises(PermissionError, match="Tenant scope mismatch"):
		model.record(
			TenantPrincipal("tenant:other", "integration", frozenset({STATE_WRITE_SCOPE})),
			observation,
		)
	with pytest.raises(PermissionError, match="Active longitudinal state consent"):
		model.record(
			_principal(STATE_WRITE_SCOPE),
			replace(observation, consent_ref="consent:other"),
		)


def test_state_observation_rejects_narratives_and_uncalibrated_report_confidence():
	with pytest.raises(ValueError, match="categorical code"):
		_observation("observation:text", "I feel overwhelmed")
	with pytest.raises(ValueError, match="only describe model-inferred"):
		_observation("observation:confidence", "high", confidence=0.8, confidence_method="method:v1")
	with pytest.raises(ValueError, match="confidence_method"):
		_observation(
			"observation:inferred-no-method", "moderate",
			evidence_class=EvidenceClass.MODEL_INFERRED, confidence=0.8,
		)


def test_snapshot_rejects_future_as_of():
	model = LongitudinalStateModel(Consent())
	principal = _principal(STATE_READ_SCOPE)
	with pytest.raises(ValueError, match="must not be in the future"):
		model.snapshot(
			principal, TENANT, SUBJECT, CONSENT,
			as_of=datetime.now(timezone.utc) + timedelta(days=1),
		)


def test_sqlite_repository_persists_observations_and_retractions_across_instances(
	tmp_path, monkeypatch,
):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "testing")
	database = tmp_path / "longitudinal.sqlite"
	principal = _principal(STATE_WRITE_SCOPE, STATE_READ_SCOPE)
	observation = _observation("observation:persistent", "moderate")
	model = LongitudinalStateModel(
		Consent(), SQLiteStateRepository(database),
	)
	model.record(principal, observation)
	model.retract(principal, StateRetraction(
		"event:persistent", TENANT, SUBJECT, observation.observation_id, CONSENT,
		RetractionReason.CORRECTED, BASE + timedelta(hours=1),
	))

	reopened = LongitudinalStateModel(
		Consent(), SQLiteStateRepository(database),
	)
	snapshot = reopened.snapshot(principal, TENANT, SUBJECT, CONSENT)

	assert snapshot.history == ()
	assert snapshot.retracted_observation_ids == (observation.observation_id,)


def test_sqlite_subject_erasure_cascades_and_tenant_isolation_is_preserved(
	tmp_path, monkeypatch,
):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "testing")
	repository = SQLiteStateRepository(tmp_path / "longitudinal.sqlite")
	model = LongitudinalStateModel(Consent(), repository)
	principal = _principal(STATE_WRITE_SCOPE, STATE_READ_SCOPE, STATE_ERASE_SCOPE)
	observation = _observation("observation:erase-persistent", "high")
	model.record(principal, observation)
	model.retract(principal, StateRetraction(
		"event:erase-persistent", TENANT, SUBJECT, observation.observation_id,
		CONSENT, RetractionReason.WITHDRAWN, BASE + timedelta(hours=1),
	))

	assert repository.observations("tenant:other", SUBJECT) == ()
	assert model.delete_subject(principal, TENANT, SUBJECT) == 2
	assert repository.observations(TENANT, SUBJECT) == ()
	assert repository.retractions(TENANT, SUBJECT) == ()


def test_sqlite_state_storage_is_blocked_outside_local_environments(tmp_path, monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")
	with pytest.raises(RuntimeError, match="restricted to local"):
		SQLiteStateRepository(tmp_path / "blocked.sqlite")
