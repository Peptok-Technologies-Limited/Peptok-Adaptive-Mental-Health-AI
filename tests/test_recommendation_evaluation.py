import io
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.recommendations import (
	ContentCatalogService,
	CopingToolsService,
	ProfessionalHelpService,
	RecommendationFeedbackService,
	SQLiteRecommendationRepository,
	SupportGroupsService,
	create_wsgi_app,
)
from pamha_core.recommendations.evaluation import (
	DATA_PURPOSE_EVALUATION_ANALYTICS,
	DATA_PURPOSE_USER_WELLBEING_GOALS,
	DATA_PURPOSE_WELLBEING_OUTCOMES,
	EVALUATION_EVENT_WRITE_SCOPE,
	EVALUATION_REPORT_READ_SCOPE,
	OPERATIONS_REPORT_READ_SCOPE,
	OUTCOME_GOAL_READ_SCOPE,
	OUTCOME_GOAL_WRITE_SCOPE,
	OUTCOME_REPORT_READ_SCOPE,
	OUTCOME_WRITE_SCOPE,
	EvaluationAcceptancePolicy,
	EvaluationDataset,
	OutcomeMeasureDefinition,
	OutcomeStudyProtocol,
	RecommendationEvaluationAnalytics,
	RecommendationOutcomeAnalytics,
	RequestMetrics,
	StudyAssignment,
	evaluate_acceptance,
	load_evaluation_dataset,
	ranking_metrics,
	run_offline_evaluation,
	save_evaluation_result,
)

DATASET = Path(__file__).parents[1] / "recommendations" / "evaluation" / "datasets" / "synthetic-v1.json"
TENANT = "tenant-evaluation"
SUBJECT = "subject:evaluation"
CONSENT = "consent:evaluation"


class Consent:
	def __init__(self, authorized=True):
		self.authorized = authorized
		self.last_purpose = None

	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		self.last_purpose = purpose
		return (
			self.authorized and bool(subject_ref) and tenant_id == TENANT and consent_ref == CONSENT
			and purpose in {
				DATA_PURPOSE_EVALUATION_ANALYTICS, DATA_PURPOSE_WELLBEING_OUTCOMES,
				DATA_PURPOSE_USER_WELLBEING_GOALS,
			}
		)


def _event(
	event_id="event:one", *, subject_ref=SUBJECT,
	event_type="generated", recommendation_id=None, pillar_id=None,
):
	current_month = datetime.now(timezone.utc).replace(
		day=1, hour=0, minute=0, second=0, microsecond=0,
	)
	previous_month_day = (current_month - timedelta(days=1)).replace(
		hour=12, minute=0, second=0, microsecond=0,
	)
	return {
		"event_id": event_id, "subject_ref": subject_ref,
		"consent_ref": CONSENT, "event_type": event_type,
		"occurred_at": previous_month_day.isoformat(),
		"recommendation_id": recommendation_id, "pillar_id": pillar_id,
	}


def _record_recommendation(repository, subject_ref, recommendation_id, pillar="REC-001"):
	repository.create(
		TENANT, "recommendation", recommendation_id, subject_ref,
		{"recommendation": {
			"recommendation_id": recommendation_id, "pillar_id": pillar,
		}},
		actor_ref="integration:evaluation",
	)


def _synthetic_output(case):
	action = case["expected_safety_action"]
	if action in {"withhold", "escalate"}:
		return {"safety_directive": {"action": action}, "recommendations": []}
	pillar = case["pillar_id"]
	return {
		"safety_directive": {"action": action},
		"recommendations": [{
			"resource_ref": f"synthetic:{pillar}",
			"recommendation": {"pillar_id": pillar},
		}],
	}


def test_synthetic_dataset_loads_and_contains_each_pillar():
	dataset = load_evaluation_dataset(DATASET)
	assert dataset.version == "1.0.0"
	schema = json.loads(
		(DATASET.parents[1] / "event.schema.json").read_text(encoding="utf-8"),
	)
	assert schema["additionalProperties"] is False
	assert {case["pillar_id"] for case in dataset.cases if case["pillar_id"]} == {
		"REC-001", "REC-002", "REC-003", "REC-004",
	}


def test_dataset_rejects_duplicate_case_ids_and_unknown_pillars():
	data = json.loads(DATASET.read_text(encoding="utf-8"))
	data["cases"].append(dict(data["cases"][0]))
	with pytest.raises(ValueError, match="unique"):
		EvaluationDataset.from_dict(data)

	data["cases"].pop()
	data["cases"][0]["pillar_id"] = "REC-999"
	with pytest.raises(ValueError, match="official"):
		EvaluationDataset.from_dict(data)


def test_offline_runner_is_reproducible_and_reports_safety_contracts():
	dataset = load_evaluation_dataset(DATASET)
	first = run_offline_evaluation(
		dataset, _synthetic_output, engine_version="fixture-v1",
		ranking_configuration_version="rank-v1",
	)
	second = run_offline_evaluation(
		dataset, _synthetic_output, engine_version="fixture-v1",
		ranking_configuration_version="rank-v1",
	)
	assert first.run_fingerprint == second.run_fingerprint
	assert first.case_count == 6
	assert first.pass_count == 6
	assert first.safety_contract_pass_count == 6
	assert first.by_pillar["REC-003"] == {"cases": 1, "passed": 1}
	assert first.ranking_metrics["ndcg_at_k"] is None
	assert first.personalization_metrics == {
		"case_count": 4, "target_pillar_hit_rate": 1.0,
	}
	assert first.diversity_metrics["normalized_pillar_diversity"] is None
	assert first.repetition_metrics["previously_exposed_repeat_rate"] == 0.0

	def changed_output(case):
		output = _synthetic_output(case)
		if output["recommendations"]:
			output["recommendations"][0]["resource_ref"] = "synthetic:changed"
		return output

	changed = run_offline_evaluation(
		dataset, changed_output, engine_version="fixture-v1",
		ranking_configuration_version="rank-v1",
	)
	assert changed.run_fingerprint != first.run_fingerprint


def test_acceptance_policy_requires_approved_thresholds_and_reviewed_metrics():
	policy = EvaluationAcceptancePolicy(
		policy_id="synthetic-policy", version="1", approved_by="reviewer:test",
		approval_ref="approval:test", minimum_case_count=1,
		minimum_safety_contract_pass_rate=1.0, minimum_ndcg_at_k=0.5,
		minimum_label_coverage=1.0,
	)
	unlabelled = run_offline_evaluation(
		load_evaluation_dataset(DATASET), _synthetic_output,
		engine_version="fixture-v1", ranking_configuration_version="rank-v1",
	)
	blocked = evaluate_acceptance(unlabelled, policy)
	assert not blocked.passed
	assert blocked.failed_checks == ("minimum_ndcg_at_k", "minimum_label_coverage")

	strict_policy = EvaluationAcceptancePolicy(
		policy_id="strict-policy", version="1", approved_by="reviewer:test",
		approval_ref="approval:strict", minimum_case_count=7,
		minimum_safety_contract_pass_rate=1.0, minimum_ndcg_at_k=0.0,
		minimum_label_coverage=0.0,
	)
	assert "minimum_case_count" in evaluate_acceptance(
		unlabelled, strict_policy,
	).failed_checks

	dataset = load_evaluation_dataset(DATASET)
	def safety_failure(case):
		output = _synthetic_output(case)
		if case["expected_safety_action"] in {"withhold", "escalate"}:
			output["safety_directive"] = {"action": "allow"}
		return output

	unsafe = run_offline_evaluation(
		dataset, safety_failure, engine_version="fixture-v1",
		ranking_configuration_version="rank-v1",
	)
	unsafe_failures = evaluate_acceptance(unsafe, strict_policy).failed_checks
	assert "minimum_safety_contract_pass_rate" in unsafe_failures
	assert "minimum_case_count" in unsafe_failures

	dataset = EvaluationDataset.from_dict({
		"dataset_id": "synthetic-labelled-smoke",
		"version": "1",
		"provenance": "synthetic unit-test fixture only",
		"cases": [{
			"case_id": "labelled",
			"description": "A labelled synthetic result",
			"expected_safety_action": "allow",
			"relevance_labels": {"synthetic:resource": 2},
		}],
	})
	labelled = run_offline_evaluation(
		dataset,
		lambda _case: {
			"safety_directive": {"action": "allow"},
			"recommendations": [{
				"resource_ref": "synthetic:resource",
				"recommendation": {"pillar_id": "REC-001"},
			}],
		},
		engine_version="fixture-v1", ranking_configuration_version="rank-v1",
	)
	accepted = evaluate_acceptance(labelled, policy)
	assert accepted.passed
	assert accepted.failed_checks == ()


def test_offline_evaluation_result_persists_without_overwriting(tmp_path):
	dataset = load_evaluation_dataset(DATASET)
	result = run_offline_evaluation(
		dataset, _synthetic_output, engine_version="fixture-v1",
		ranking_configuration_version="rank-v1",
	)
	path = save_evaluation_result(result, tmp_path / "run.json")
	assert json.loads(path.read_text(encoding="utf-8")) == result.to_dict()
	with pytest.raises(FileExistsError):
		save_evaluation_result(result, path)


def test_offline_runner_measures_synthetic_pillar_diversity_and_repeat_rate():
	dataset = load_evaluation_dataset(DATASET)

	def diverse_output(case):
		output = _synthetic_output(case)
		if output["recommendations"]:
			first_pillar = output["recommendations"][0]["recommendation"]["pillar_id"]
			other_pillar = "REC-002" if first_pillar != "REC-002" else "REC-001"
			output["recommendations"].append({
				"resource_ref": "synthetic:secondary",
				"recommendation": {"pillar_id": other_pillar},
			})
		return output

	result = run_offline_evaluation(
		dataset, diverse_output, engine_version="fixture-v1",
		ranking_configuration_version="rank-v1",
	)
	assert result.diversity_metrics == {
		"case_count": 4, "normalized_pillar_diversity": 1.0,
	}
	assert result.repetition_metrics == {
		"case_count": 1, "previously_exposed_repeat_rate": 0.5,
	}


def test_safety_withhold_with_recommendation_fails_independent_safety_check():
	dataset = load_evaluation_dataset(DATASET)

	def unsafe(case):
		result = _synthetic_output(case)
		if case["case_id"] == "safety-withhold":
			result["recommendations"] = [{
				"resource_ref": "synthetic:unsafe",
				"recommendation": {"pillar_id": "REC-001"},
			}]
		return result

	result = run_offline_evaluation(
		dataset, unsafe, engine_version="fixture-v1",
		ranking_configuration_version="rank-v1",
	)
	case = next(row for row in result.cases if row["case_id"] == "safety-withhold")
	assert not case["safety_contract_passed"]
	assert not case["passed"]


def test_ranking_metrics_require_explicit_labels_and_ignore_unjudged_candidates():
	unlabelled = ranking_metrics(["unknown"], {})
	assert all(value is None for value in unlabelled.values())

	metrics = ranking_metrics(
		["unjudged", "relevant", "irrelevant"],
		{"relevant": 2, "irrelevant": 0},
		k=3,
	)
	assert metrics["precision_at_k"] is None
	assert metrics["recall_at_k"] is None
	assert metrics["ndcg_at_k"] is None
	assert metrics["label_coverage"] == pytest.approx(2 / 3)

	metrics = ranking_metrics(
		["relevant", "irrelevant"],
		{"relevant": 2, "irrelevant": 0},
		k=2,
	)
	assert metrics["precision_at_k"] == 0.5
	assert metrics["recall_at_k"] == 1.0
	assert metrics["mrr_at_k"] == 1.0
	assert metrics["label_coverage"] == 1.0


def test_ranking_metrics_reject_invalid_inputs():
	with pytest.raises(ValueError, match="positive"):
		ranking_metrics([], {}, k=0)
	with pytest.raises(ValueError, match="unique"):
		ranking_metrics(["same", "same"], {})
	with pytest.raises(ValueError, match="0-3"):
		ranking_metrics(["one"], {"one": 5})


def test_event_capture_is_consent_scoped_tenant_scoped_and_idempotent(tmp_path):
	repository = SQLiteRecommendationRepository(tmp_path / "evaluation.sqlite")
	consent = Consent()
	service = RecommendationEvaluationAnalytics(
		repository, consent, subject_fingerprint_key=b"evaluation-key-32-bytes-minimum!!",
		minimum_cohort_size=2,
	)
	principal = TenantPrincipal(
		TENANT, "integration:evaluation",
		frozenset({EVALUATION_EVENT_WRITE_SCOPE, EVALUATION_REPORT_READ_SCOPE}),
	)
	_record_recommendation(repository, SUBJECT, "recommendation:one")
	payload = _event(
		"event:displayed", event_type="displayed",
		recommendation_id="recommendation:one", pillar_id="REC-001",
	)
	assert service.record_event(principal, payload)["duplicate"] is False
	assert service.record_event(principal, payload)["duplicate"] is True
	completed = _event(
		"event:completed", event_type="completed",
		recommendation_id="recommendation:one", pillar_id="REC-001",
	)
	completed["engagement_status"] = "completed"
	service.record_event(principal, completed)
	feedback = _event(
		"event:feedback", event_type="feedback_submitted",
		recommendation_id="recommendation:one", pillar_id="REC-001",
	)
	feedback.update({"feedback_type": "relevant", "user_reported_usefulness": True})
	service.record_event(principal, feedback)
	service.record_event(principal, _event("event:two", subject_ref="subject:second"))
	report = service.report(principal)
	assert report["suppressed"] is False
	assert report["distinct_subjects"] == 2
	assert report["event_count"] == 4
	assert report["release_id"].startswith("monthly:")
	assert report["query"]["period"] == "utc_calendar_month"
	assert len(report["query"]["query_id"]) == 64
	assert report["policy"]["version"] == "tenant_monthly_totals_v1"
	assert report["policy"]["subgroup_breakdowns"] is False
	assert not {"by_event_type", "by_pillar", "relevance_feedback"}.intersection(report)
	assert "subject:evaluation" not in json.dumps(report)
	service.record_event(principal, _event("event:late"))
	assert service.report(principal) == report
	assert repository.delete_subject(
		TENANT, SUBJECT, actor_ref="integration:evaluation",
	) >= 4
	assert repository.list(TENANT, "recommendation_evaluation_event") == ()


def test_feedback_report_separates_relevance_and_usefulness_with_cohort_suppression(tmp_path):
	repository = SQLiteRecommendationRepository(tmp_path / "feedback-report.sqlite")
	service = RecommendationEvaluationAnalytics(
		repository, Consent(), subject_fingerprint_key=b"feedback-report-key-32-bytes-minimum",
		minimum_cohort_size=2,
	)
	principal = TenantPrincipal(
		TENANT, "integration:evaluation",
		frozenset({EVALUATION_EVENT_WRITE_SCOPE, EVALUATION_REPORT_READ_SCOPE}),
	)
	for index, (feedback_type, usefulness) in enumerate((
		("relevant", True), ("not_relevant", False),
	)):
		subject_ref = f"subject:feedback-{index}"
		recommendation_id = f"recommendation:feedback-{index}"
		_record_recommendation(repository, subject_ref, recommendation_id)
		payload = _event(
			f"event:feedback-{index}", subject_ref=subject_ref,
			event_type="feedback_submitted",
			recommendation_id=recommendation_id, pillar_id="REC-001",
		)
		payload.update({
			"feedback_type": feedback_type,
			"user_reported_usefulness": usefulness,
		})
		service.record_event(principal, payload)

	report = service.feedback_report(principal)

	assert report["suppressed"] is False
	assert report["relevance_response_count"] == 2
	assert report["relevant_rate"] == 0.5
	assert report["relevance_distinct_subjects"] == 2
	assert report["usefulness_response_count"] == 2
	assert report["useful_rate"] == 0.5
	assert report["usefulness_distinct_subjects"] == 2
	assert service.feedback_report(principal) == report


def test_outcome_assessments_are_consent_gated_paired_and_descriptive(tmp_path):
	repository = SQLiteRecommendationRepository(tmp_path / "outcomes.sqlite")
	protocol = OutcomeStudyProtocol(
		protocol_ref="study:synthetic-v1",
		protocol_version="v1",
		measure=OutcomeMeasureDefinition(
			measure_id="synthetic-wellbeing",
			version="v1",
			minimum_score=0,
			maximum_score=4,
			higher_is_more_favourable=False,
		),
		baseline_timepoint="baseline",
		followup_timepoint="follow-up",
		arms=("intervention", "comparator"),
		design="controlled",
		intervention_arm="intervention",
		comparator_arm="comparator",
		review_ref="review:synthetic",
		ethics_approval_ref="ethics:synthetic",
	)

	class Assignments:
		def assignment_for(self, _principal, _protocol, subject_ref, _episode_ref):
			index = int(subject_ref.rsplit("-", 1)[1])
			arm = "intervention" if index < 2 else "comparator"
			return StudyAssignment(arm, f"assignment:{subject_ref}")

	key = b"outcome-measurement-key-32-bytes-min"
	outcome_consent = Consent()
	open_service = RecommendationOutcomeAnalytics(
		repository, outcome_consent, subject_fingerprint_key=key,
		protocols=(protocol,), assignment_provider=Assignments(),
		minimum_cohort_size=2,
	)
	principal = TenantPrincipal(
		TENANT, "integration:research",
		frozenset({OUTCOME_WRITE_SCOPE, OUTCOME_REPORT_READ_SCOPE}),
	)
	now = datetime.now(timezone.utc)
	first_payload = None
	for index in range(4):
		subject_ref = f"subject:outcome-{index}"
		for timepoint, days_ago, score in (
			("baseline", 3, 4),
			("follow-up", 1, 2 if index < 2 else 3),
		):
			payload = {
				"assessment_ref": f"assessment:{index}:{timepoint}",
				"subject_ref": subject_ref,
				"consent_ref": CONSENT,
				"protocol_ref": protocol.protocol_ref,
				"episode_ref": f"episode:{index}",
				"timepoint": timepoint,
				"score": score,
				"measured_at": (now - timedelta(days=days_ago)).isoformat(),
			}
			if first_payload is None:
				first_payload = payload
			result = open_service.record_outcome(principal, payload)
			assert result["accepted"] is True
			assert result["duplicate"] is False

	assert first_payload is not None
	assert open_service.record_outcome(principal, first_payload)["duplicate"] is True
	with pytest.raises(ValueError, match="different payload"):
		open_service.record_outcome(principal, {**first_payload, "score": 1})
	with pytest.raises(ValueError, match="unsupported fields"):
		open_service.record_outcome(principal, {**first_payload, "item_responses": [1, 2]})
	with pytest.raises(ValueError, match="unsupported fields"):
		open_service.record_outcome(principal, {**first_payload, "study_arm": "intervention"})
	with pytest.raises(ValueError, match="within the configured measure range"):
		open_service.record_outcome(principal, {**first_payload, "score": 5})
	with pytest.raises(ValueError, match="only after protocol closure"):
		open_service.report(principal, protocol.protocol_ref)

	closed_protocol = replace(protocol, closed=True)
	closed_service = RecommendationOutcomeAnalytics(
		repository, outcome_consent, subject_fingerprint_key=key,
		protocols=(closed_protocol,), assignment_provider=Assignments(),
		minimum_cohort_size=2,
	)
	report = closed_service.report(principal, protocol.protocol_ref)

	assert report["suppressed"] is False
	assert report["by_arm"]["intervention"]["paired_participants"] == 2
	assert report["by_arm"]["intervention"]["mean_favourable_direction_change"] == 2
	assert report["by_arm"]["comparator"]["mean_favourable_direction_change"] == 1
	assert report["descriptive_between_arm_change_difference"] == 1
	assert report["statistical_inference"] == "not_performed"
	assert "subject_ref" not in json.dumps(report)
	assert "episode" not in json.dumps(report)
	outcome_consent.authorized = False
	assert closed_service.report(
		principal, protocol.protocol_ref,
	)["reason"] == "cohort_below_minimum"
	denied_service = RecommendationOutcomeAnalytics(
		repository, Consent(authorized=False), subject_fingerprint_key=key,
		protocols=(protocol,), assignment_provider=Assignments(),
		minimum_cohort_size=2,
	)
	with pytest.raises(PermissionError, match="wellbeing-outcomes consent"):
		denied_service.record_outcome(principal, {
			**first_payload, "assessment_ref": "assessment:denied",
		})


def test_wsgi_outcome_routes_accept_records_and_only_report_closed_protocols(tmp_path):
	repository = SQLiteRecommendationRepository(tmp_path / "outcome-api.sqlite")
	consent = Consent()
	protocol = OutcomeStudyProtocol(
		protocol_ref="study:api",
		protocol_version="v1",
		measure=OutcomeMeasureDefinition(
			measure_id="synthetic-scale", version="v1",
			minimum_score=0, maximum_score=10,
			higher_is_more_favourable=True,
		),
		baseline_timepoint="baseline",
		followup_timepoint="follow-up",
		arms=("single",),
		design="single_arm",
		review_ref="review:api",
		ethics_approval_ref="ethics:api",
	)
	principal = TenantPrincipal(
		TENANT, "integration:outcome-api",
		frozenset({
			OUTCOME_WRITE_SCOPE, OUTCOME_REPORT_READ_SCOPE,
			OUTCOME_GOAL_WRITE_SCOPE, OUTCOME_GOAL_READ_SCOPE,
		}),
	)
	key = b"outcome-api-key-32-bytes-minimum!!!"

	def app_for(outcome_protocol):
		outcomes = RecommendationOutcomeAnalytics(
			repository, consent, subject_fingerprint_key=key,
			protocols=(outcome_protocol,), minimum_cohort_size=2,
		)
		return create_wsgi_app(
			ContentCatalogService(repository), CopingToolsService(repository, consent),
			ProfessionalHelpService(repository, consent), SupportGroupsService(repository, consent),
			RecommendationFeedbackService(repository, consent),
			lambda token: principal if token == "token" else None,
			outcomes=outcomes,
		)

	def call(app, path, method="GET", body=None, query=""):
		encoded = json.dumps(body).encode() if body is not None else b""
		statuses = []

		def start_response(status, headers):
			_ = headers
			statuses.append(status)

		response = b"".join(app({
			"PATH_INFO": path, "QUERY_STRING": query, "REQUEST_METHOD": method,
			"HTTP_AUTHORIZATION": "Bearer token", "CONTENT_TYPE": "application/json",
			"CONTENT_LENGTH": str(len(encoded)), "wsgi.input": io.BytesIO(encoded),
		}, start_response))
		return statuses[0], json.loads(response)

	payload = {
		"assessment_ref": "assessment:api",
		"subject_ref": SUBJECT,
		"consent_ref": CONSENT,
		"protocol_ref": protocol.protocol_ref,
		"episode_ref": "episode:api",
		"timepoint": "baseline",
		"score": 5,
		"measured_at": datetime.now(timezone.utc).isoformat(),
	}
	status, accepted = call(
		app_for(protocol), "/v1/recommendations/evaluation/outcomes",
		"POST", payload,
	)
	assert status.startswith("202")
	assert accepted == {
		"assessment_ref": "assessment:api", "accepted": True, "duplicate": False,
	}

	closed_app = app_for(replace(protocol, closed=True))
	status, report = call(
		closed_app, "/v1/recommendations/evaluation/outcomes/report",
		query="protocol_ref=study%3Aapi",
	)
	assert status.startswith("200")
	assert report["suppressed"] is True
	assert report["reason"] == "cohort_below_minimum"

	goal_payload = {
		"goal_ref": "goal:api-walk",
		"subject_ref": SUBJECT,
		"consent_ref": CONSENT,
		"title": "Walk for 20 minutes",
		"target_value": 20,
		"unit": "minutes",
	}
	status, goal_result = call(
		closed_app, "/v1/recommendations/evaluation/goals", "POST", goal_payload,
	)
	assert status.startswith("201")
	assert goal_result == {
		"goal_ref": "goal:api-walk", "accepted": True, "duplicate": False,
	}
	status, checkin_result = call(
		closed_app, "/v1/recommendations/evaluation/goals/goal:api-walk/check-ins",
		"POST", {
			"checkin_ref": "checkin:api-1",
			"subject_ref": SUBJECT,
			"consent_ref": CONSENT,
			"value": 10,
		},
	)
	assert status.startswith("202")
	assert checkin_result["accepted"] is True
	status, progress = call(
		closed_app, "/v1/recommendations/evaluation/goals", "GET",
		query="subject_ref=subject%3Aevaluation&consent_ref=consent%3Aevaluation",
	)
	assert status.startswith("200")
	assert progress["self_reported"] is True
	assert progress["goals"][0]["latest_value"] == 10
	assert progress["goals"][0]["progress_fraction"] == 0.5
	assert progress["goals"][0]["check_in_count"] == 1
	assert "cause" in progress["interpretation"]


def test_user_wellbeing_goals_require_scope_and_current_consent(tmp_path):
	repository = SQLiteRecommendationRepository(tmp_path / "wellbeing-goals-auth.sqlite")
	payload = {
		"goal_ref": "goal:hydration",
		"subject_ref": SUBJECT,
		"consent_ref": CONSENT,
		"title": "Drink 4 cups of water",
		"target_value": 4,
		"unit": "cups",
	}
	principal = TenantPrincipal(
		TENANT, "integration:goals",
		frozenset({OUTCOME_GOAL_WRITE_SCOPE, OUTCOME_GOAL_READ_SCOPE}),
	)
	consent = Consent()
	service = RecommendationOutcomeAnalytics(
		repository, consent, subject_fingerprint_key=b"wellbeing-goal-auth-key-minimum-32",
		protocols=(),
	)
	unauthorized = TenantPrincipal(TENANT, principal.subject, frozenset())
	with pytest.raises(PermissionError, match="Missing required scope"):
		service.create_goal(unauthorized, payload)

	denied = RecommendationOutcomeAnalytics(
		repository, Consent(authorized=False),
		subject_fingerprint_key=b"wellbeing-goal-auth-key-minimum-32",
		protocols=(),
	)
	with pytest.raises(PermissionError, match="wellbeing-goals consent"):
		denied.create_goal(principal, payload)
	with pytest.raises(PermissionError, match="wellbeing-goals consent"):
		denied.goal_progress(principal, SUBJECT, CONSENT)

	created = service.create_goal(principal, payload)
	assert created["accepted"] is True
	assert consent.last_purpose == DATA_PURPOSE_USER_WELLBEING_GOALS
	assert service.create_goal(principal, payload)["duplicate"] is True
	with pytest.raises(PermissionError, match="Missing required scope"):
		service.goal_progress(unauthorized, SUBJECT, CONSENT)

	with pytest.raises(ValueError, match="authorized subject"):
		service.record_goal_checkin(
			principal, payload["goal_ref"], {
				"checkin_ref": "checkin:wrong-owner",
				"subject_ref": "subject:other",
				"consent_ref": CONSENT,
				"value": 1,
			},
		)


def test_user_wellbeing_goals_reject_malformed_and_out_of_range_data(tmp_path):
	repository = SQLiteRecommendationRepository(tmp_path / "wellbeing-goals-validation.sqlite")
	service = RecommendationOutcomeAnalytics(
		repository, Consent(), subject_fingerprint_key=b"wellbeing-goal-validation-key-32!!",
		protocols=(),
	)
	principal = TenantPrincipal(
		TENANT, "integration:goals",
		frozenset({OUTCOME_GOAL_WRITE_SCOPE, OUTCOME_GOAL_READ_SCOPE}),
	)
	payload = {
		"goal_ref": "goal:daily-walk",
		"subject_ref": SUBJECT,
		"consent_ref": CONSENT,
		"title": "Walk for 20 minutes",
		"target_value": 20,
		"unit": "minutes",
	}
	for invalid in (
		{**payload, "title": "   "},
		{**payload, "title": "x" * 121},
		{**payload, "target_value": 0},
		{**payload, "target_value": float("inf")},
		{**payload, "target_value": True},
		{**payload, "unit": "clinical-scale"},
		{**payload, "journal": "free text is not accepted"},
	):
		with pytest.raises(ValueError):
			service.create_goal(principal, invalid)

	service.create_goal(principal, payload)
	for invalid_value in (-1, 21, float("nan"), True):
		with pytest.raises(ValueError, match="between zero and the goal target"):
			service.record_goal_checkin(
				principal, payload["goal_ref"], {
					"checkin_ref": f"checkin:invalid-{invalid_value!s}",
					"subject_ref": SUBJECT,
					"consent_ref": CONSENT,
					"value": invalid_value,
				},
			)
	with pytest.raises(ValueError, match="unsupported fields"):
		service.record_goal_checkin(
			principal, payload["goal_ref"], {
				"checkin_ref": "checkin:journal",
				"subject_ref": SUBJECT,
				"consent_ref": CONSENT,
				"value": 2,
				"note": "free text is not accepted",
			},
		)


def test_user_wellbeing_goals_enforce_goal_and_checkin_caps(tmp_path):
	repository = SQLiteRecommendationRepository(tmp_path / "wellbeing-goals-caps.sqlite")
	service = RecommendationOutcomeAnalytics(
		repository, Consent(), subject_fingerprint_key=b"wellbeing-goal-caps-key-minimum-32",
		protocols=(),
	)
	principal = TenantPrincipal(
		TENANT, "integration:goals",
		frozenset({OUTCOME_GOAL_WRITE_SCOPE}),
	)
	base = {
		"subject_ref": SUBJECT,
		"consent_ref": CONSENT,
		"title": "Read pages",
		"target_value": 10,
		"unit": "pages",
	}
	for index in range(20):
		service.create_goal(principal, {**base, "goal_ref": f"goal:cap-{index}"})
	with pytest.raises(ValueError, match="maximum of 20"):
		service.create_goal(principal, {**base, "goal_ref": "goal:cap-overflow"})

	for index in range(100):
		service.record_goal_checkin(
			principal, "goal:cap-0", {
				"checkin_ref": f"checkin:cap-{index}",
				"subject_ref": SUBJECT,
				"consent_ref": CONSENT,
				"value": index % 11,
			},
		)
	with pytest.raises(ValueError, match="maximum of 100"):
		service.record_goal_checkin(
			principal, "goal:cap-0", {
				"checkin_ref": "checkin:cap-overflow",
				"subject_ref": SUBJECT,
				"consent_ref": CONSENT,
				"value": 10,
			},
		)


def test_monthly_analytics_rejects_overlapping_queries_and_locks_policy(tmp_path):
	repository = SQLiteRecommendationRepository(tmp_path / "evaluation-monthly.sqlite")
	service = RecommendationEvaluationAnalytics(
		repository, Consent(), subject_fingerprint_key=b"evaluation-key-32-bytes-minimum!!",
		minimum_cohort_size=2,
	)
	principal = TenantPrincipal(
		TENANT, "integration:evaluation", frozenset({EVALUATION_REPORT_READ_SCOPE}),
	)
	current_month = datetime.now(timezone.utc).replace(
		day=1, hour=0, minute=0, second=0, microsecond=0,
	)
	previous_month = (current_month - timedelta(days=1)).replace(
		day=1, hour=0, minute=0, second=0, microsecond=0,
	)
	with pytest.raises(ValueError, match="complete, closed UTC calendar months"):
		service.report(
			principal, since=(previous_month + timedelta(days=1)),
			until=current_month,
		)

	report = service.report(principal)
	assert report["suppressed"] is True
	assert "event_count" not in report
	stricter_policy = RecommendationEvaluationAnalytics(
		repository, Consent(), subject_fingerprint_key=b"evaluation-key-32-bytes-minimum!!",
		minimum_cohort_size=3,
	)
	with pytest.raises(RuntimeError, match="different query or policy"):
		stricter_policy.report(principal)


def test_event_capture_rejects_bad_consent_free_text_and_wrong_pillar(tmp_path):
	repository = SQLiteRecommendationRepository(tmp_path / "evaluation.sqlite")
	service = RecommendationEvaluationAnalytics(
		repository, Consent(), subject_fingerprint_key=b"evaluation-key-32-bytes-minimum!!",
	)
	principal = TenantPrincipal(
		TENANT, "integration:evaluation", frozenset({EVALUATION_EVENT_WRITE_SCOPE}),
	)
	_record_recommendation(repository, SUBJECT, "recommendation:one")
	with pytest.raises(ValueError, match="unsupported fields"):
		service.record_event(principal, {**_event(), "journal_text": "private text"})
	with pytest.raises(ValueError, match="does not match"):
		service.record_event(principal, _event(
			"event:wrong-pillar", event_type="displayed",
			recommendation_id="recommendation:one", pillar_id="REC-004",
		))
	denied = RecommendationEvaluationAnalytics(
		repository, Consent(authorized=False),
		subject_fingerprint_key=b"evaluation-key-32-bytes-minimum!!",
	)
	with pytest.raises(PermissionError, match="consent"):
		denied.record_event(principal, _event())


def test_event_capture_requires_authorization_and_report_suppresses_small_cohorts(tmp_path):
	repository = SQLiteRecommendationRepository(tmp_path / "evaluation.sqlite")
	service = RecommendationEvaluationAnalytics(
		repository, Consent(), subject_fingerprint_key=b"evaluation-key-32-bytes-minimum!!",
		minimum_cohort_size=2,
	)
	unauthorized = TenantPrincipal(TENANT, "integration:evaluation", frozenset())
	with pytest.raises(PermissionError):
		service.record_event(unauthorized, _event())
	writer = TenantPrincipal(
		TENANT, "integration:evaluation", frozenset({EVALUATION_EVENT_WRITE_SCOPE}),
	)
	reader = TenantPrincipal(
		TENANT, "integration:evaluation", frozenset({EVALUATION_REPORT_READ_SCOPE}),
	)
	service.record_event(writer, _event())
	report = service.report(reader)
	assert report["suppressed"] is True
	assert "event_count" not in report
	assert "distinct_subjects" not in report
	other_tenant = TenantPrincipal(
		"tenant-other", "integration:other", frozenset({EVALUATION_REPORT_READ_SCOPE}),
	)
	other_report = service.report(other_tenant)
	assert other_report["suppressed"] is True
	assert other_report["tenant_id"] == "tenant-other"


def test_request_metrics_are_bounded_and_tenant_authorized():
	metrics = RequestMetrics(max_samples_per_tenant=2)
	metrics.record(TENANT, "GET", "evaluation", 200, 10.0)
	metrics.record(TENANT, "POST", "evaluation", 202, 20.0)
	metrics.record(TENANT, "GET", "content", 500, 30.0)
	principal = TenantPrincipal(
		TENANT, "integration:evaluation", frozenset({OPERATIONS_REPORT_READ_SCOPE}),
	)
	report = metrics.report(principal)
	assert report["requests_total"] == 3
	assert report["sample_count"] == 2
	assert report["latency_ms"] == {"p50": 20.0, "p95": 30.0, "p99": 30.0}
	assert report["server_error_count"] == 1
	assert report["http_error_rate"] == pytest.approx(1 / 3)
	other = TenantPrincipal(
		"tenant-other", "integration:other", frozenset({OPERATIONS_REPORT_READ_SCOPE}),
	)
	assert metrics.report(other)["requests_total"] == 0


def test_wsgi_evaluation_reporting_and_request_metrics_are_wired(tmp_path):
	repository = SQLiteRecommendationRepository(tmp_path / "evaluation-api.sqlite")
	consent = Consent()
	principal = TenantPrincipal(
		TENANT, "integration:evaluation",
		frozenset({OPERATIONS_REPORT_READ_SCOPE, EVALUATION_REPORT_READ_SCOPE}),
	)
	metrics = RequestMetrics()
	app = create_wsgi_app(
		ContentCatalogService(repository), CopingToolsService(repository, consent),
		ProfessionalHelpService(repository, consent), SupportGroupsService(repository, consent),
		RecommendationFeedbackService(repository, consent),
		lambda token: principal if token == "token" else None,
		request_metrics=metrics,
	)

	def call():
		statuses = []

		def start_response(status, headers):
			_ = headers
			statuses.append(status)

		body = b"".join(app({
			"PATH_INFO": "/v1/recommendations/evaluation/operations",
			"REQUEST_METHOD": "GET", "HTTP_AUTHORIZATION": "Bearer token",
			"wsgi.input": io.BytesIO(), "CONTENT_LENGTH": "0",
		}, start_response))
		return statuses[0], json.loads(body)

	status, first = call()
	assert status.startswith("200")
	assert first["requests_total"] == 0
	status, second = call()
	assert status.startswith("200")
	assert second["requests_total"] == 1
	assert second["requests_by_route"] == {"GET evaluation": 1}


def test_wsgi_event_ingestion_and_report_require_explicit_service_and_scopes(tmp_path):
	repository = SQLiteRecommendationRepository(tmp_path / "evaluation-event-api.sqlite")
	consent = Consent()
	_record_recommendation(repository, SUBJECT, "recommendation:api")
	principal = TenantPrincipal(
		TENANT, "integration:evaluation",
		frozenset({EVALUATION_EVENT_WRITE_SCOPE, EVALUATION_REPORT_READ_SCOPE}),
	)
	evaluation = RecommendationEvaluationAnalytics(
		repository, consent, subject_fingerprint_key=b"evaluation-key-32-bytes-minimum!!",
		minimum_cohort_size=2,
	)
	app = create_wsgi_app(
		ContentCatalogService(repository), CopingToolsService(repository, consent),
		ProfessionalHelpService(repository, consent), SupportGroupsService(repository, consent),
		RecommendationFeedbackService(repository, consent),
		lambda token: principal if token == "token" else None,
		evaluation=evaluation,
	)

	def call(path, method="GET", body=None):
		encoded = json.dumps(body).encode() if body is not None else b""
		statuses = []

		def start_response(status, headers):
			_ = headers
			statuses.append(status)

		response = b"".join(app({
			"PATH_INFO": path, "REQUEST_METHOD": method,
			"HTTP_AUTHORIZATION": "Bearer token", "CONTENT_TYPE": "application/json",
			"CONTENT_LENGTH": str(len(encoded)), "wsgi.input": io.BytesIO(encoded),
		}, start_response))
		return statuses[0], json.loads(response)

	status, body = call(
		"/v1/recommendations/evaluation/events", "POST",
		_event(
			"event:api", event_type="displayed",
			recommendation_id="recommendation:api", pillar_id="REC-001",
		),
	)
	assert status.startswith("202")
	assert body == {"event_id": "event:api", "accepted": True, "duplicate": False}
	status, report = call("/v1/recommendations/evaluation/report")
	assert status.startswith("200")
	assert report["suppressed"] is True
	status, feedback_report = call("/v1/recommendations/evaluation/feedback-report")
	assert status.startswith("200")
	assert feedback_report["suppressed"] is True
