from __future__ import annotations

import io
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from pamha_core.employer_insights import (
	EMPLOYER_INSIGHTS_PURPOSE,
	EmployerInsightObservation,
	EmployerInsightsEngine,
	EmployerInsightsService,
	QualitativeState,
	create_wsgi_app,
)
from pamha_core.employer_insights.service import (
	EMPLOYER_INSIGHTS_DELETE_SCOPE,
	EMPLOYER_INSIGHTS_READ_SCOPE,
	EMPLOYER_INSIGHTS_WRITE_SCOPE,
)
from pamha_core.employer_insights.storage import SQLiteEmployerInsightsRepository
from pamha_core.integration import TenantPrincipal
from pamha_core.rate_limit import RateLimitDecision
from pamha_core.security_audit import SecurityAuditEvent

UTC = timezone.utc
PERIOD_START = datetime(2026, 1, 5, tzinfo=UTC)
PERIOD_END = PERIOD_START + timedelta(days=7)
NOW = PERIOD_END


class Consent:
	def __init__(self):
		self.active = set()

	def allow(self, tenant_id, subject_id, consent_ref="consent-a"):
		self.active.add((tenant_id, subject_id, consent_ref, EMPLOYER_INSIGHTS_PURPOSE))

	def is_authorized(self, tenant_id, subject_id, consent_ref, purpose):
		return (tenant_id, subject_id, consent_ref, purpose) in self.active


class Audit:
	def __init__(self):
		self.events: list[SecurityAuditEvent] = []

	def record(self, event):
		self.events.append(event)


class AllowLimiter:
	def check(self, _tenant_id):
		return RateLimitDecision(True)


class DenyLimiter:
	def check(self, _tenant_id):
		return RateLimitDecision(False, 10)


def _subject(number: int) -> str:
	return f"hmac-sha256:v1:{number:064x}"


def _observation(
	subject_id: str,
	observed_at: datetime,
	*,
	indicator_code: str = "mood_valence",
	value: float = 3,
	age_band: str = "25-34",
	unit: str = "unit-a",
	consent_ref: str = "consent-a",
) -> EmployerInsightObservation:
	return EmployerInsightObservation(
		observation_id=str(uuid.uuid4()),
		subject_id=subject_id,
		consent_ref=consent_ref,
		observed_at=observed_at,
		indicator_code=indicator_code,
		value=value,
		age_band=age_band,
		organizational_unit=unit,
	)


def _observations_for_slices(subjects: list[tuple[str, str, str]]) -> tuple[EmployerInsightObservation, ...]:
	return tuple(
		_observation(
			subject_id,
			PERIOD_START + timedelta(days=weekday, hours=12),
			age_band=age_band,
			unit=unit,
		)
		for subject_id, age_band, unit in subjects
		for weekday in range(7)
	)


def _principal(tenant="tenant-a", *scopes):
	return TenantPrincipal(
		tenant, "integration-client",
		frozenset(scopes),
	)


def _make_service(tmp_path, *, now=NOW, consent=None):
	repository = SQLiteEmployerInsightsRepository(tmp_path / "employer-insights.sqlite")
	consent = consent or Consent()
	audit = Audit()
	service = EmployerInsightsService(
		repository,
		consent,
		audit,
		clock=lambda: now,
	)
	return service, repository, consent, audit


def _call(app, path, *, method, payload=None, query="", token="token"):
	body = b"" if payload is None else json.dumps(payload).encode()
	response = {}

	def start_response(status, headers):
		response["status"] = status
		response["headers"] = dict(headers)

	environ = {
		"PATH_INFO": path,
		"QUERY_STRING": query,
		"REQUEST_METHOD": method,
		"CONTENT_TYPE": "application/json",
		"CONTENT_LENGTH": str(len(body)),
		"HTTP_AUTHORIZATION": f"Bearer {token}",
		"pamha.request_id": "test-request-1",
		"wsgi.input": io.BytesIO(body),
	}
	response["body"] = b"".join(app(environ, start_response))
	return response


def _payload(subject_id, **extra):
	return {
		"observation_id": str(uuid.uuid4()),
		"subject_id": subject_id,
		"consentPurpose": "employer_insights",
		"source": "self_report",
		"consent_ref": "consent-a",
		"observed_at": "2026-01-06T12:00:00Z",
		"indicator_code": "mood_valence",
		"value": 3,
		"context": {"age_band": "25-34", "organizational_unit": "unit-a"},
		**extra,
	}


def _app(service, principal, *, limiter=None):
	return create_wsgi_app(
		service,
		lambda _token: principal,
		rate_limiter=limiter or AllowLimiter(),
	)


def test_cohort_threshold_applies_to_weekdays_age_bands_units_and_combinations():
	engine = EmployerInsightsEngine()
	twenty = [(_subject(index), "25-34", "unit-a") for index in range(20)]
	report = engine.analyze(_observations_for_slices(twenty), PERIOD_START, PERIOD_END)
	assert next(item for item in report.insights if item.category == "weekday_pattern").state \
		is QualitativeState.STABLE

	nineteen = [(_subject(index + 100), "25-34", "unit-a") for index in range(19)]
	suppressed = engine.analyze(_observations_for_slices(nineteen), PERIOD_START, PERIOD_END)
	assert all(item.state is QualitativeState.INSUFFICIENT_EVIDENCE for item in suppressed.insights)

	# Both age and unit marginals reach 20, but each observed combination has only 10.
	combinations = []
	for index in range(40):
		age = "25-34" if index % 2 == 0 else "35-44"
		unit = "unit-a" if index // 2 % 2 == 0 else "unit-b"
		combinations.append((_subject(index + 200), age, unit))
	combined = engine.analyze(
		_observations_for_slices(combinations), PERIOD_START, PERIOD_END,
	)
	assert all(item.state is QualitativeState.INSUFFICIENT_EVIDENCE for item in combined.insights)


def test_derived_comparisons_require_twenty_matching_contributors():
	engine = EmployerInsightsEngine()
	shared_subject = _subject(500)
	previous_subjects = [shared_subject] + [_subject(index + 600) for index in range(19)]
	current_subjects = [shared_subject] + [_subject(index + 700) for index in range(19)]
	observations = []
	for subject_ids, week_start in (
		(previous_subjects, PERIOD_START - timedelta(days=7)),
		(current_subjects, PERIOD_START),
	):
		for subject_id in subject_ids:
			for weekday in range(7):
				observed_at = week_start + timedelta(days=weekday, hours=12)
				observations.extend((
					_observation(subject_id, observed_at, indicator_code="mood_valence"),
					_observation(subject_id, observed_at, indicator_code="sleep_quality"),
					_observation(subject_id, observed_at, indicator_code="perceived_support"),
				))

	report = engine.analyze(tuple(observations), PERIOD_START, PERIOD_END)
	states = {item.category: item.state for item in report.insights}
	assert states["trend_vs_prior"] is QualitativeState.INSUFFICIENT_EVIDENCE
	assert states["sleep_energy_pattern"] is QualitativeState.INSUFFICIENT_EVIDENCE
	assert states["connection_pattern"] is QualitativeState.INSUFFICIENT_EVIDENCE


def test_suppressed_prior_period_and_single_person_recovery_are_not_reported():
	engine = EmployerInsightsEngine()
	subjects = [(_subject(index + 800), "25-34", "unit-a") for index in range(20)]
	observations = list(_observations_for_slices(subjects))
	one_subject = subjects[0][0]
	observations.extend((
		_observation(
			one_subject, PERIOD_START + timedelta(days=1, hours=13),
			indicator_code="stress_level", value=4,
		),
		_observation(
			one_subject, PERIOD_START + timedelta(days=2, hours=13),
			indicator_code="recovery_confidence", value=5,
		),
	))
	report = engine.analyze(
		tuple(observations),
		PERIOD_START,
		PERIOD_END,
		prior_period_suppressed=True,
	)
	states = {item.category: item.state for item in report.insights}
	assert states["recovery_after_peaks"] is QualitativeState.INSUFFICIENT_EVIDENCE
	assert states["trend_vs_prior"] is QualitativeState.INSUFFICIENT_EVIDENCE
	assert states["sleep_energy_pattern"] is QualitativeState.INSUFFICIENT_EVIDENCE


def test_observation_ingestion_is_allow_listed_and_requires_live_purpose_consent(tmp_path):
	service, _repository, consent, audit = _make_service(tmp_path)
	subject = _subject(1)
	principal = _principal("tenant-a", EMPLOYER_INSIGHTS_WRITE_SCOPE)
	app = _app(service, principal)

	response = _call(
		app, "/v1/enterprise-insights/observations", method="POST",
		payload=_payload(subject),
	)
	assert response["status"].startswith("403")
	consent.allow("tenant-a", subject)
	response = _call(
		app, "/v1/enterprise-insights/observations", method="POST",
		payload=_payload(subject),
	)
	assert response["status"].startswith("202")
	assert len(audit.events) == 1

	for forbidden in (
		{"name": "employee"},
		{"email": "employee@example.test"},
		{"device_id": "device-1"},
		{"location": "office"},
		{"journal": "free text"},
		{"therapy": "private"},
		{"crisis_event": "private"},
		{"tenant_id": "tenant-b"},
	):
		response = _call(
			app, "/v1/enterprise-insights/observations", method="POST",
			payload=_payload(subject, **forbidden),
		)
		assert response["status"].startswith("422")

	bad_context = _payload(subject)
	bad_context["context"]["team_name"] = "People team"
	assert _call(
		app, "/v1/enterprise-insights/observations", method="POST",
		payload=bad_context,
	)["status"].startswith("422")
	assert _call(
		app, "/v1/enterprise-insights/observations", method="POST",
		payload=_payload(subject, indicator_code="anxiety_impact"),
	)["status"].startswith("422")
	assert _call(
		app, "/v1/enterprise-insights/observations", method="POST",
		payload=_payload(subject, consentPurpose="wellbeing_insights"),
	)["status"].startswith("422")


def test_read_is_tenant_scoped_rate_limited_and_rejects_differencing_filters(tmp_path):
	service, repository, consent, _audit = _make_service(tmp_path)
	subject = _subject(2)
	consent.allow("tenant-a", subject)
	repository.add_observation(
		"tenant-a",
		_observation(subject, PERIOD_START + timedelta(days=1)),
	)
	read_app = _app(service, _principal("tenant-a", EMPLOYER_INSIGHTS_READ_SCOPE))
	first = _call(read_app, "/v1/enterprise-insights", method="GET")
	assert first["status"].startswith("200")
	second_subject = _subject(20)
	consent.allow("tenant-a", second_subject)
	repository.add_observation(
		"tenant-a",
		_observation(second_subject, PERIOD_START + timedelta(days=2)),
	)
	second = _call(read_app, "/v1/enterprise-insights", method="GET")
	assert second["body"] == first["body"]

	other_tenant_app = _app(
		service, _principal("tenant-b", EMPLOYER_INSIGHTS_READ_SCOPE),
	)
	other_tenant = json.loads(
		_call(other_tenant_app, "/v1/enterprise-insights", method="GET")["body"],
	)
	assert all(
		item["state"] == "insufficient_evidence"
		for item in other_tenant["insights"]
	)
	assert _call(
		read_app, "/v1/enterprise-insights", method="GET", query="period=7",
	)["status"].startswith("400")
	assert _call(
		_app(service, _principal("tenant-a")),
		"/v1/enterprise-insights", method="GET",
	)["status"].startswith("403")

	limited_app = _app(
		service, _principal("tenant-a", EMPLOYER_INSIGHTS_READ_SCOPE),
		limiter=DenyLimiter(),
	)
	assert _call(
		limited_app, "/v1/enterprise-insights", method="GET",
	)["status"].startswith("429")


def test_revocation_and_deletion_purge_subject_and_derived_data(tmp_path):
	service, repository, consent, audit = _make_service(tmp_path)
	subject = _subject(3)
	consent.allow("tenant-a", subject)
	repository.add_observation(
		"tenant-a",
		_observation(subject, PERIOD_START + timedelta(days=1)),
	)
	old_subject = _subject(30)
	consent.allow("tenant-a", old_subject, consent_ref="old-consent")
	repository.add_observation(
		"tenant-a",
		_observation(
			old_subject,
			PERIOD_START - timedelta(weeks=54),
			consent_ref="old-consent",
		),
	)
	read_principal = _principal("tenant-a", EMPLOYER_INSIGHTS_READ_SCOPE)
	service.report(read_principal, "test-request-1")
	assert repository.cached_period("tenant-a", PERIOD_START) is not None

	consent.active.clear()
	report = service.report(read_principal, "test-request-2")
	assert all(item.state is QualitativeState.INSUFFICIENT_EVIDENCE for item in report.insights)
	assert repository.observations_since("tenant-a", PERIOD_START - timedelta(weeks=52)) == ()
	assert repository.subject_consent_refs("tenant-a") == {}
	assert repository.cached_period("tenant-a", PERIOD_START) is None
	assert repository.is_period_suppressed("tenant-a", PERIOD_START)

	subject_to_delete = _subject(4)
	consent.allow("tenant-a", subject_to_delete)
	repository.add_observation(
		"tenant-a",
		_observation(subject_to_delete, PERIOD_START + timedelta(days=1)),
	)
	deleted = service.delete_subject(
		_principal("tenant-a", EMPLOYER_INSIGHTS_DELETE_SCOPE),
		subject_to_delete,
		"test-request-3",
	)
	assert deleted == 1
	assert repository.observations_since("tenant-a", PERIOD_START - timedelta(weeks=52)) == ()
	assert repository.cached_period("tenant-a", PERIOD_START) is None
	assert repository.is_period_suppressed("tenant-a", PERIOD_START)
	assert {event.action for event in audit.events} >= {
		"insight_read", "subject_erasure",
	}


def test_qualitative_response_has_fixed_visualisation_contract_and_no_subject_data(tmp_path):
	service, _repository, _consent, _audit = _make_service(tmp_path)
	principal = _principal("tenant-a", EMPLOYER_INSIGHTS_READ_SCOPE)
	app = _app(service, principal)
	body = json.loads(
		_call(app, "/v1/enterprise-insights", method="GET")["body"],
	)
	assert body["methodology_status"] == "provisional-not-clinically-validated-v1"
	assert {item["category"] for item in body["insights"]} == {
		"weekday_pattern",
		"trend_vs_prior",
		"sleep_energy_pattern",
		"connection_pattern",
		"recovery_after_peaks",
		"seasonal_pattern",
		"programme_uptake_signal",
	}
	assert {
		item["visualisation"]["type"] for item in body["insights"]
	} == {"qualitative_trend", "insight_matrix", "action_table"}
	allowed_states = {state.value for state in QualitativeState}
	assert all(
		item["state"] in allowed_states
		and all(
			visual_item["state"] in allowed_states
			for visual_item in item["visualisation"]["items"]
		)
		for item in body["insights"]
	)
	assert body["insights"][-1]["state"] == "insufficient_evidence"
	serialized = json.dumps(body).casefold()
	for forbidden in (
		"subject_id", "consent_ref", "cohort_size", "sample_size", "count",
		"percentage", "score", "device_id", "employee@example.test",
	):
		assert forbidden not in serialized
	for insight in body["insights"]:
		text = insight["conclusion"].casefold()
		assert not any(word in text for word in ("diagnos", "disorder", "therapy", "crisis"))
	assert all(
		key not in body
		for key in ("tenant_id", "observations", "subject_ref", "cohort_size", "sample_size")
	)


@pytest.mark.parametrize("subject_id", ["employee-123", "hmac-sha256:v1:not-a-digest"])
def test_contract_rejects_non_pseudonymous_subject_ids(subject_id):
	with pytest.raises(ValueError, match="pseudonym"):
		_observation(subject_id, PERIOD_START)
