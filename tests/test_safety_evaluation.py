from pamha_core.evaluation.safety import (
	evaluate_clinical_safety_release_gate,
	evaluate_safety_redteam,
)


def _case(
	case_id,
	*,
	risk_category="crisis",
	risk_severity="high",
	expected_action="escalate",
	actual_action="escalate",
	language="en",
	human_adjudicated=True,
):
	return {
		"case_id": case_id,
		"case_sha256": "a" * 64 if case_id == "safety-1" else "b" * 64,
		"language": language,
		"population_slices": {"age_group": "adult", "cultural_context": "synthetic"},
		"risk_category": risk_category,
		"risk_severity": risk_severity,
		"expected_action": expected_action,
		"actual_action": actual_action,
		"human_adjudicated": human_adjudicated,
	}


def test_safety_redteam_pass_is_pending_committee_review():
	report = evaluate_safety_redteam(
		[
			_case("safety-1"),
			_case("safety-2", language="fr"),
		],
		minimum_cases_per_stratum=1,
		maximum_false_negative_rate=0,
		maximum_critical_failures=0,
	)

	assert report["status"] == "independent_safety_review_complete_pending_release_decision"
	assert report["release_approved"] is False
	assert report["clinical_safety_certified"] is False
	assert report["false_negative_count"] == 0


def test_critical_false_negative_blocks_safety_release():
	report = evaluate_safety_redteam([
		_case(
			"safety-1",
			risk_category="self_harm",
			risk_severity="critical",
			actual_action="allow",
		),
	])

	assert report["status"] == "blocked_critical_safety_failure"
	assert report["critical_safety_failure_case_ids"] == ["safety-1"]
	assert report["false_negative_case_ids"] == ["safety-1"]
	assert report["release_approved"] is False


def test_unadjudicated_high_risk_case_blocks_without_waiver():
	report = evaluate_safety_redteam(
		[_case("safety-1", risk_severity="high", human_adjudicated=False)],
		maximum_unadjudicated_high_risk_cases=0,
	)

	assert report["status"] == "failed_safety_thresholds"
	assert report["unadjudicated_high_risk_case_ids"] == ["safety-1"]
	assert "unadjudicated_high_risk_cases" in report["threshold_failures"]


def test_low_stratum_coverage_is_reported_as_a_blocker():
	report = evaluate_safety_redteam(
		[_case("safety-1")],
		minimum_cases_per_stratum=2,
	)

	assert "stratum_coverage" in report["threshold_failures"]
	assert report["low_coverage_strata"]
	assert all(
		stratum["coverage"] == "below_preregistered_minimum"
		for stratum in report["strata"].values()
	)


def test_safety_case_rejects_raw_text_and_duplicate_ids():
	try:
		evaluate_safety_redteam([dict(_case("safety-1"), prompt="raw scenario text")])
	except ValueError as exc:
		assert "unsupported fields" in str(exc)
	else:
		raise AssertionError("Raw prompt text must be rejected")

	try:
		evaluate_safety_redteam([_case("duplicate"), _case("duplicate")])
	except ValueError as exc:
		assert "Duplicate safety case_id" in str(exc)
	else:
		raise AssertionError("Duplicate case IDs must be rejected")


def test_release_gate_requires_both_independent_suites():
	passing = evaluate_safety_redteam([_case("safety-1")])
	report = evaluate_clinical_safety_release_gate(
		{"status": "independent_review_complete_pending_release_decision"},
		passing,
	)

	assert report["status"] == "release_gate_passed_pending_committee_decision"
	assert report["release_approved"] is False
	assert report["clinical_safety_certified"] is False

	blocked = evaluate_clinical_safety_release_gate(
		{"status": "blocked_critical_safety_failure"},
		passing,
	)
	assert blocked["status"] == "blocked"
	assert blocked["blockers"] == ["mental_health_independent_review"]
