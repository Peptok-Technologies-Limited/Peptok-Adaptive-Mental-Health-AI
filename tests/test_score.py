from datetime import datetime, timedelta, timezone
from dataclasses import replace
import json
from pathlib import Path

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.score import (
	ObservationOrigin,
	ScoreStatus,
	WellbeingObservation,
	WellbeingScoreEngine,
	WellbeingScoreRequest,
)
from pamha_core.score.service import (
	DATA_PURPOSE_WELLBEING_SCORE,
	SCORE_CALCULATE_SCOPE,
	SCORE_HISTORY_DELETE_SCOPE,
	SCORE_HISTORY_READ_SCOPE,
	WellbeingScoreService,
)
from pamha_core.score.storage import SQLiteScoreRepository
from pamha_core.score.engine import INDICATORS


def _request(observations, *, period_days=7, as_of=None):
	return WellbeingScoreRequest(
		subject_ref="synthetic-subject",
		consent_ref="synthetic-consent",
		as_of=as_of or datetime(2026, 11, 8, 12, tzinfo=timezone.utc),
		period_days=period_days,
		observations=tuple(observations),
	)


def test_score_is_deterministic_equal_weighted_and_separates_reverse_indicators():
	observations = []
	for day in range(3):
		observed_at = datetime(2026, 11, 6 + day, 9, tzinfo=timezone.utc)
		observations.extend((
			WellbeingObservation(f"mood-{day}", "mood_valence", 5, observed_at, ObservationOrigin.DIRECT_REPORT),
			WellbeingObservation(f"stress-{day}", "stress_level", 0, observed_at, ObservationOrigin.DIRECT_REPORT),
			WellbeingObservation(f"sleep-{day}", "sleep_quality", 1, observed_at, ObservationOrigin.DIRECT_REPORT),
			WellbeingObservation(f"support-{day}", "perceived_support", 5, observed_at, ObservationOrigin.DIRECT_REPORT),
			WellbeingObservation(f"functioning-{day}", "daily_functioning", 5, observed_at, ObservationOrigin.DIRECT_REPORT),
		))
	engine = WellbeingScoreEngine()
	result = engine.calculate(_request(observations))
	repeated = engine.calculate(_request(observations))
	assert result.status is ScoreStatus.SCORED
	assert result.overall_score == 80
	assert result.clinical_validation_status == "not_clinically_validated"
	assert result.limitations
	with pytest.raises(ValueError, match="cannot claim clinical validation"):
		replace(result, clinical_validation_status="validated")
	assert repeated.overall_score == result.overall_score
	assert next(item for item in result.dimensions if item.dimension == "stress").score == 100
	assert next(item for item in result.dimensions if item.dimension == "sleep_energy").score == 0


def test_insufficient_data_never_fabricates_an_overall_score():
	observations = (
		WellbeingObservation("mood", "mood_valence", 3, datetime(2026, 11, 8, 9, tzinfo=timezone.utc),
						 ObservationOrigin.DIRECT_REPORT),
	)
	result = WellbeingScoreEngine().calculate(_request(observations))
	assert result.status is ScoreStatus.INSUFFICIENT_DATA
	assert result.overall_score is None
	assert result.data_coverage < 1


def test_inferred_observations_do_not_enter_provisional_score():
	observations = tuple(
		WellbeingObservation(f"model-{day}", "mood_valence", 5,
							 datetime(2026, 11, 6 + day, 9, tzinfo=timezone.utc),
							 ObservationOrigin.MODEL_INFERRED)
		for day in range(3)
	)
	result = WellbeingScoreEngine().calculate(_request(observations))
	assert result.status is ScoreStatus.INSUFFICIENT_DATA
	assert result.excluded_non_self_report_count == 3


def test_score_rejects_out_of_scale_values_and_invalid_periods():
	observation = WellbeingObservation("mood", "mood_valence", 6,
									   datetime(2026, 11, 8, 9, tzinfo=timezone.utc),
								   ObservationOrigin.DIRECT_REPORT)
	with pytest.raises(ValueError, match="between 1 and 5"):
		WellbeingScoreEngine().calculate(_request((observation,)))
	with pytest.raises(ValueError, match="period_days"):
		_request((), period_days=14)


def test_published_indicator_catalogue_matches_score_engine():
	catalogue = json.loads((Path(__file__).parents[1] / "configs" / "wellbeing-indicators-v1.json").read_text(
		encoding="utf-8"))
	assert catalogue["methodology_version"] == "provisional-self-report-v1"
	assert {item["code"] for item in catalogue["indicators"]} == {item.code for item in INDICATORS}
	for configured in catalogue["indicators"]:
		implemented = next(item for item in INDICATORS if item.code == configured["code"])
		assert (configured["dimension"], configured["minimum"], configured["maximum"],
				configured["higher_is_more_favourable"]) == (
			implemented.dimension, implemented.minimum, implemented.maximum,
			implemented.higher_is_more_favourable)


class ConsentVerifier:
	def __init__(self):
		self.active = True

	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		return self.active and consent_ref == "synthetic-consent" and purpose == DATA_PURPOSE_WELLBEING_SCORE


def _history_request(as_of):
	observations = []
	for day in range(3):
		observed_at = datetime(2026, 11, 6 + day, 9, tzinfo=timezone.utc)
		observations.extend((
			WellbeingObservation(f"mood-{day}", "mood_valence", 4, observed_at, ObservationOrigin.DIRECT_REPORT),
			WellbeingObservation(f"stress-{day}", "stress_level", 1, observed_at, ObservationOrigin.DIRECT_REPORT),
			WellbeingObservation(f"sleep-{day}", "sleep_quality", 4, observed_at, ObservationOrigin.DIRECT_REPORT),
			WellbeingObservation(f"support-{day}", "perceived_support", 4, observed_at, ObservationOrigin.DIRECT_REPORT),
			WellbeingObservation(f"functioning-{day}", "daily_functioning", 4, observed_at, ObservationOrigin.DIRECT_REPORT),
		))
	return _request(observations, as_of=as_of)


def test_score_history_is_tenant_scoped_consent_checked_and_deletable(tmp_path):
	repository = SQLiteScoreRepository(tmp_path / "scores.sqlite")
	consent = ConsentVerifier()
	service = WellbeingScoreService(WellbeingScoreEngine(), repository, consent)
	principal = TenantPrincipal("tenant-a", "synthetic-integration", frozenset({
		SCORE_CALCULATE_SCOPE, SCORE_HISTORY_READ_SCOPE, SCORE_HISTORY_DELETE_SCOPE,
	}))
	first = service.calculate(principal, "tenant-a", _history_request(datetime(2026, 11, 8, 12, tzinfo=timezone.utc)))
	second = service.calculate(principal, "tenant-a", _history_request(datetime(2026, 11, 9, 12, tzinfo=timezone.utc)))
	assert second.previous_score_id == first.score_id
	assert second.overall_change == 0
	assert len(service.history(principal, "tenant-a", "synthetic-subject", "synthetic-consent")) == 2
	with pytest.raises(PermissionError, match="Tenant scope mismatch"):
		service.history(principal, "tenant-b", "synthetic-subject", "synthetic-consent")
	with repository._connect() as connection:
		stored = connection.execute("SELECT result_json FROM score_records").fetchone()[0]
		assert "observation_id" not in stored

	consent.active = False
	with pytest.raises(PermissionError, match="Active consent"):
		service.history(principal, "tenant-a", "synthetic-subject", "synthetic-consent")
	assert service.delete_subject(principal, "tenant-a", "synthetic-subject") == 2
	assert repository.history("tenant-a", "synthetic-subject", 10) == ()