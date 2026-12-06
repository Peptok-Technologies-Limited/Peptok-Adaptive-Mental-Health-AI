import io
import json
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
	EVALUATION_EVENT_WRITE_SCOPE,
	EVALUATION_REPORT_READ_SCOPE,
	OPERATIONS_REPORT_READ_SCOPE,
	EvaluationAcceptancePolicy,
	EvaluationDataset,
	RecommendationEvaluationAnalytics,
	RequestMetrics,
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

	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		return (
			self.authorized and bool(subject_ref) and tenant_id == TENANT and consent_ref == CONSENT
			and purpose == DATA_PURPOSE_EVALUATION_ANALYTICS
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
