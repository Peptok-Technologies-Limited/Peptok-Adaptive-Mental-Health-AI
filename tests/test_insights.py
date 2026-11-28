from datetime import date, datetime, timezone

from pamha_core.insights import (
	HabitRecord,
	InsightClassification,
	InsightObservation,
	InsightRequest,
	WellbeingInsightEngine,
)
from pamha_core.score import ObservationOrigin


def test_insights_compare_sustained_periods_with_traceable_evidence():
	observations = []
	for offset in range(14):
		day = datetime(2026, 10, 26, 9, tzinfo=timezone.utc) + __import__("datetime").timedelta(days=offset)
		observations.append(InsightObservation(
			observation_id=f"stress-{offset}", indicator_code="stress_level",
			value=4 if offset < 7 else 1, observed_at=day,
			origin=ObservationOrigin.DIRECT_REPORT,
			evidence_ref=f"vault://synthetic/stress-{offset}",
		))
	request = InsightRequest("synthetic-subject", "synthetic-consent",
							  datetime(2026, 11, 8, 12, tzinfo=timezone.utc), 7, tuple(observations))
	report = WellbeingInsightEngine().analyze(request)
	trend = next(item for item in report.insights if item.category == "trend_change")
	assert "improving" in trend.observation
	assert "self-reported stress" in trend.observation
	assert "reported reported" not in trend.observation
	assert len(trend.evidence_refs) == 14
	assert trend.classification is InsightClassification.DIRECTLY_REPORTED
	assert "does not establish cause" in " ".join(trend.limitations)


def test_insights_do_not_overreact_to_fewer_than_three_days():
	observations = tuple(InsightObservation(
		observation_id=f"stress-{index}", indicator_code="stress_level", value=4,
		observed_at=datetime(2026, 11, 6 + index, 9, tzinfo=timezone.utc),
		origin=ObservationOrigin.DIRECT_REPORT,
	) for index in range(3))
	request = InsightRequest("subject", "consent", datetime(2026, 11, 8, 12, tzinfo=timezone.utc),
							  7, observations)
	assert WellbeingInsightEngine().analyze(request).insights == ()


def test_recurring_topic_needs_three_separate_days_and_reports_inference():
	observations = tuple(InsightObservation(
		observation_id=f"journal-{index}", indicator_code="mood_valence", value=3,
		observed_at=datetime(2026, 11, 3 + index, 9, tzinfo=timezone.utc),
		origin=ObservationOrigin.MODEL_INFERRED, evidence_ref=f"vault://journal/{index}",
		topic_codes=("work",),
	) for index in range(3))
	request = InsightRequest("subject", "consent", datetime(2026, 11, 8, 12, tzinfo=timezone.utc),
							  7, observations)
	report = WellbeingInsightEngine().analyze(request)
	topic = next(item for item in report.insights if item.category == "recurring_topic")
	assert topic.classification is InsightClassification.INFERRED
	assert len(topic.evidence_refs) == 3
	assert "may be inaccurate" in " ".join(topic.limitations)


def test_habit_analysis_reports_only_logged_completions_in_the_selected_period():
	as_of = datetime(2026, 11, 8, 12, tzinfo=timezone.utc)
	request = InsightRequest("subject", "consent", as_of, 7, ())
	habit = HabitRecord(
		"habit-1",
		target_per_week=4,
		completion_dates=(
			date(2026, 11, 7),
			date(2026, 10, 1),
			date(2026, 11, 9),
		),
	)

	report = WellbeingInsightEngine().analyze(request, (habit,))

	insight, = report.insights
	assert insight.category == "habit_activity"
	assert insight.classification is InsightClassification.DIRECTLY_REPORTED
	assert insight.evidence_refs == ("habit-1",)
	assert "1 logged completion" in insight.observation
	assert "4.0 completions" in insight.observation
	assert "not independently verified" in insight.confidence_basis


def test_habit_analysis_does_not_infer_zero_completions_from_empty_logs():
	request = InsightRequest(
		"subject", "consent", datetime(2026, 11, 8, 12, tzinfo=timezone.utc), 7, (),
	)
	habit = HabitRecord("habit-1", target_per_week=3, completion_dates=())

	assert WellbeingInsightEngine().analyze(request, (habit,)).insights == ()