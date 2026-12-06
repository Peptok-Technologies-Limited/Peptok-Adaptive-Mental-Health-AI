from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.contracts import EngineRequestContext, EngineResponseStatus
from pamha_core.intelligence.engines.longitudinal import (
	ANALYSIS_ROUTE,
	CONSENT_REVOCATION_PURPOSE,
	CONSENT_REVOCATION_ROUTE,
	OBSERVATION_BATCH_ROUTE,
	LongitudinalIntelligenceEngine,
)
from pamha_core.state import (
	DATA_PURPOSE_LONGITUDINAL_STATE,
	STATE_READ_SCOPE,
	STATE_REVOKE_SCOPE,
	STATE_WRITE_SCOPE,
	EvidenceClass,
	LongitudinalAnalyzer,
	LongitudinalStateModel,
	MappedHostObservationAdapter,
	ObservationAdapterRegistry,
	StateObservation,
)
from pamha_core.state.storage import SQLiteStateRepository

TENANT = "tenant:ingestion-test"
SUBJECT = "subject:ingestion-test"
CONSENT_REF = "consent:ingestion-test"


class Consent:
	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		return (
			tenant_id == TENANT and subject_ref == SUBJECT
			and consent_ref == CONSENT_REF
			and purpose == DATA_PURPOSE_LONGITUDINAL_STATE
		)


def _principal(*scopes):
	return TenantPrincipal(TENANT, "integration:ingestion-test", frozenset(scopes))


def _context(*scopes):
	return EngineRequestContext(
		_principal(*scopes),
		"request:ingestion-test",
		DATA_PURPOSE_LONGITUDINAL_STATE,
		SUBJECT,
		CONSENT_REF,
	)


def _adapter(clock=None):
	return MappedHostObservationAdapter(
		platform_id="peptok",
		observation_id_field="id",
		kind_field="type",
		value_field="value",
		source_ref_field="source_id",
		observed_at_field="occurred_at",
		kind_to_key={"mood": "mood"},
		values_by_kind={"mood": {"sad": "low", "okay": "moderate"}},
		evidence_class_by_kind={"mood": EvidenceClass.DIRECT_REPORT},
		methodology_version="peptok-mapping-v1",
		clock=clock,
	)


def _observation(
	observation_id, key, value, observed_at, *, evidence_class=EvidenceClass.DIRECT_REPORT,
):
	return StateObservation(
		observation_id=observation_id,
		tenant_id=TENANT,
		subject_ref=SUBJECT,
		key=key,
		value_code=value,
		evidence_class=evidence_class,
		source_ref=f"source:{observation_id}",
		observed_at=observed_at,
		recorded_at=observed_at + timedelta(minutes=1),
		consent_ref=CONSENT_REF,
		methodology_version="test-method-v1",
	)


def test_host_adapter_maps_only_allowlisted_categorical_fields():
	now = datetime.now(timezone.utc)
	local_time = now.astimezone(timezone(timedelta(hours=5)))
	adapter = _adapter(clock=lambda: now)
	observation = adapter.adapt(
		{
			"id": "entry:1",
			"type": "mood",
			"value": "sad",
			"source_id": "journal:1",
			"occurred_at": local_time.isoformat(),
			"narrative": "This field is deliberately ignored",
		},
		tenant_id=TENANT,
		subject_ref=SUBJECT,
		consent_ref=CONSENT_REF,
	)

	assert observation.observation_id == "peptok:entry:1"
	assert observation.source_ref == "peptok:journal:1"
	assert observation.key == "mood"
	assert observation.value_code == "low"
	assert observation.observed_at == now
	assert not hasattr(observation, "narrative")
	with pytest.raises(ValueError, match="not mapped"):
		adapter.adapt(
			{
				"id": "entry:2",
				"type": "mood",
				"value": "unknown",
				"source_id": "journal:1",
				"occurred_at": now.isoformat(),
			},
			tenant_id=TENANT,
			subject_ref=SUBJECT,
			consent_ref=CONSENT_REF,
		)


def test_batch_recording_is_atomic_and_consent_revocation_blocks_reingestion():
	model = LongitudinalStateModel(Consent())
	principal = _principal(STATE_WRITE_SCOPE, STATE_READ_SCOPE, STATE_REVOKE_SCOPE)
	now = datetime.now(timezone.utc)
	valid = _observation(
		"observation:valid", "mood", "low", now - timedelta(minutes=2),
	)
	future = _observation(
		"observation:future", "mood", "moderate",
		now + timedelta(days=1),
	)

	with pytest.raises(ValueError, match="timestamps"):
		model.record_many(principal, (valid, future))
	assert model.snapshot(
		_principal(STATE_READ_SCOPE), TENANT, SUBJECT, CONSENT_REF,
	).history == ()

	assert model.record_many(principal, (valid,)) == 1
	assert model.revoke_consent(
		_principal(STATE_REVOKE_SCOPE), TENANT, SUBJECT, CONSENT_REF,
	) == 1
	assert model.repository.observations(TENANT, SUBJECT) == ()
	with pytest.raises(PermissionError, match="revoked"):
		model.record(principal, valid)


def test_bounded_snapshot_reports_truncation_and_since_filter():
	model = LongitudinalStateModel(Consent())
	principal = _principal(STATE_WRITE_SCOPE, STATE_READ_SCOPE)
	start = datetime.now(timezone.utc) - timedelta(days=5)
	for index in range(4):
		observed_at = start + timedelta(days=index)
		model.record(
			principal,
			_observation(f"observation:{index}", "mood", "low", observed_at),
		)

	snapshot = model.snapshot(
		principal,
		TENANT,
		SUBJECT,
		CONSENT_REF,
		since=start + timedelta(days=2),
		limit=1,
	)

	assert snapshot.truncated is True
	assert [item.observation_id for item in snapshot.history] == ["observation:3"]


def test_snapshot_limits_only_the_requested_consent_history():
	model = LongitudinalStateModel(Consent())
	principal = _principal(STATE_WRITE_SCOPE, STATE_READ_SCOPE)
	start = datetime.now(timezone.utc) - timedelta(days=2)
	requested = _observation("observation:requested", "mood", "low", start)
	model.record(principal, requested)
	other_consent = _observation(
		"observation:other-consent", "mood", "moderate",
		start + timedelta(days=1),
	)
	model.repository.add_observation(
		replace(other_consent, consent_ref="consent:other-ingestion-test"),
	)

	snapshot = model.snapshot(
		principal, TENANT, SUBJECT, CONSENT_REF, limit=1,
	)

	assert snapshot.truncated is False
	assert [item.observation_id for item in snapshot.history] == [
		"observation:requested",
	]


def test_sqlite_batch_and_consent_tombstone_survive_repository_reopen(
	tmp_path, monkeypatch,
):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "testing")
	database = tmp_path / "longitudinal.sqlite"
	repository = SQLiteStateRepository(database)
	now = datetime.now(timezone.utc)
	observations = (
		_observation("observation:sqlite-1", "mood", "low", now),
		_observation(
			"observation:sqlite-2", "mood", "moderate",
			now + timedelta(seconds=1),
		),
	)
	repository.add_observations(observations)

	assert repository.revoke_consent(TENANT, SUBJECT, CONSENT_REF) == 2
	reopened = SQLiteStateRepository(database)
	assert reopened.observations(TENANT, SUBJECT) == ()
	with pytest.raises(PermissionError, match="revoked"):
		reopened.add_observation(observations[0])


def test_deterministic_analysis_requires_thirty_paired_days_and_returns_evidence():
	start = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0)
	scales = {
		"sleep": {f"level-{index}": index / 4 for index in range(5)},
		"mood": {f"level-{index}": index / 4 for index in range(5)},
	}
	analyzer = LongitudinalAnalyzer(
		value_scales=scales,
		protective_factor_pairs=(("sleep", "mood"),),
	)
	twenty_nine_days = []
	for index in range(29):
		day = start - timedelta(days=29 - index)
		twenty_nine_days.extend((
			_observation(f"sleep:{index}", "sleep", f"level-{index % 5}", day),
			_observation(f"mood:{index}", "mood", f"level-{index % 5}", day),
		))

	insufficient = analyzer.analyze(
		tuple(twenty_nine_days),
		as_of=start + timedelta(days=1),
		window_days=40,
	)
	assert insufficient.associations == ()

	thirtieth_day = start
	observations = tuple(twenty_nine_days) + (
		_observation("sleep:29", "sleep", "level-4", thirtieth_day),
		_observation("mood:29", "mood", "level-4", thirtieth_day),
	)
	report = analyzer.analyze(
		observations,
		as_of=start + timedelta(days=1),
		window_days=40,
	)

	assert len(report.associations) == 1
	assert report.associations[0]["relationship"] == "positive_correlation"
	assert report.associations[0]["correlation"] == 1.0
	assert set(report.evidence_refs) >= {"sleep:0", "mood:0", "sleep:29", "mood:29"}
	assert "not diagnoses or proof of causation" in report.limitations[0]
	assert any("not clinically validated" in item for item in report.limitations)


def test_engine_registers_batch_analysis_and_service_revocation_routes():
	registry = ObservationAdapterRegistry()
	registry.register("peptok", _adapter())
	model = LongitudinalStateModel(Consent())
	engine = LongitudinalIntelligenceEngine(model, adapter_registry=registry)
	operations = {operation.path: operation for operation in engine.operations()}

	assert OBSERVATION_BATCH_ROUTE in operations
	assert ANALYSIS_ROUTE in operations
	assert CONSENT_REVOCATION_ROUTE in operations
	revocation = operations[CONSENT_REVOCATION_ROUTE]
	assert revocation.subject_scoped is False
	assert revocation.purpose == CONSENT_REVOCATION_PURPOSE

	now = datetime.now(timezone.utc)
	batch = engine.record_many(
		_context(STATE_WRITE_SCOPE),
		{
			"platform_id": "peptok",
			"observations": [{
				"id": "entry:api",
				"type": "mood",
				"value": "sad",
				"source_id": "journal:api",
				"occurred_at": now.isoformat(),
			}],
		},
	)
	assert batch.result["recorded"] == 1
	assert batch.result["observation_ids"] == ["peptok:entry:api"]
	assert batch.status is EngineResponseStatus.COMPLETED
	revocation_context = EngineRequestContext(
		_principal(STATE_REVOKE_SCOPE),
		"request:revoke-ingestion-test",
		CONSENT_REVOCATION_PURPOSE,
	)
	revoked = engine.revoke_consent(
		revocation_context,
		{"subject_ref": SUBJECT, "consent_ref": CONSENT_REF},
	)
	assert revoked.result == {"revoked": True, "deleted_records": 1}


def test_hosted_consent_revocation_requires_pseudonymous_subject_reference(monkeypatch):
	engine = LongitudinalIntelligenceEngine(LongitudinalStateModel(Consent()))
	context = EngineRequestContext(
		_principal(STATE_REVOKE_SCOPE),
		"request:hosted-revoke-test",
		CONSENT_REVOCATION_PURPOSE,
	)
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "staging")

	with pytest.raises(ValueError, match="pseudonymous"):
		engine.revoke_consent(
			context,
			{"subject_ref": SUBJECT, "consent_ref": CONSENT_REF},
		)
