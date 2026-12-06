from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import validate
from privacy_fixtures import (
	SyntheticDatasetRegistry,
	register_synthetic_privacy_activity,
)

from pamha_core.evaluation.identity import candidate_identity_digest
from pamha_core.evaluation.mental_health import (
	DOMAINS,
	create_review_template,
	evaluate_expert_reviews,
)

DatasetRegistry = SyntheticDatasetRegistry


def _approved_evaluation_registry(tmp_path):
	tmp_path.mkdir(parents=True, exist_ok=True)
	registry = DatasetRegistry(
		tmp_path / "evaluation-registry.sqlite",
		tenant_id="synthetic-evaluation-test",
	)
	privacy_activity_id = register_synthetic_privacy_activity(registry)
	source_id = registry.register_source(
		dataset_name="Synthetic evaluation-only fixture",
		original_source="Generated only for unit tests",
		publisher="PAMHA test suite",
		source_url="https://example.test/approved-evaluation-fixture",
		license_name="Apache License 2.0",
		license_version="2.0",
		license_identifier="Apache-2.0",
		license_url="https://www.apache.org/licenses/LICENSE-2.0.txt",
		commercial_use_permission=True,
		modification_permission=True,
		redistribution_permission=True,
		commercial_ml_training_permission=True,
		ai_training_permission=True,
		acquisition_method="synthetic test fixture",
		source_type="other_approved",
		modification_restrictions="Test only",
		redistribution_restrictions="Test only",
		attribution_requirements="Test fixture",
		date_acquired="2026-01-01",
		category="general_language",
		privacy_activity_id=privacy_activity_id,
		dataset_class="evaluation_only",
	)
	license_url = "https://www.apache.org/licenses/LICENSE-2.0.txt"
	registry.record_license_review(
		source_id,
		status="verified",
		reviewer="synthetic-test-reviewer",
		reviewed_at="2026-01-02",
		rationale="Synthetic evaluation fixture.",
		evidence_ref=license_url,
	)
	registry.record_source_quality_assessment(
		source_id,
		dimensions={
			"provenance": 5,
			"content_quality": 5,
			"representativeness": 5,
			"contamination": 5,
			"safety": 5,
		},
		reviewer="synthetic-test-reviewer",
		assessed_at="2026-01-02",
		rationale="Synthetic evaluation fixture.",
	)
	document_path = tmp_path / "evaluation-case-manifest.txt"
	document_path.write_text("Synthetic approved evaluation fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	evidence_path = tmp_path / "evaluation-governance-review.txt"
	evidence_path.write_text("Synthetic unit-test evidence only.", encoding="utf-8")
	evidence_sha256 = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
	registry.review_document(
		document_id,
		status="approved",
		reviewer="synthetic-test-reviewer",
		reviewed_at="2026-01-02",
		evidence_ref=str(evidence_path),
		evidence_sha256=evidence_sha256,
		details={
			"copyright_and_ownership": True,
			"license_compatibility": True,
			"commercial_training_permission": True,
			"ai_training_permission": True,
			"attribution_requirements": True,
			"modification_and_redistribution": True,
			"privacy_and_data_protection": True,
			"private_user_content_excluded": True,
			"minors_personal_information_excluded": True,
			"public_domain_verified": False,
			"review_notes": "Synthetic fixture only.",
			"governance_assessment": {
				"provenance": "verified",
				"license_and_permitted_use": "reviewed",
				"privacy": "reviewed",
				"deidentification": "assessed",
				"poisoning": "reviewed",
				"access_control": "restricted",
				"notes": "Synthetic fixture review only.",
			},
		},
	)
	for role in (
		"Data Compliance Officer",
		"Approved Mental Health Professional",
		"Chief Executive Officer",
	):
		registry.record_authority_decision(
			source_id,
			[document_id],
			purpose="model_evaluation",
			authority_role=role,
			decision="APPROVED_FOR_EVALUATION",
			identity=f"Synthetic {role}",
			decided_at="2026-01-03",
			rationale=f"Synthetic evaluation approval by {role}.",
		)
	return registry, document_id


def _template(tmp_path):
	registry, document_id = _approved_evaluation_registry(tmp_path)
	cases = [
		{
			"case_id": f"case-{domain}",
			"case_sha256": f"{index + 1:x}" * 64,
			"response_sha256": "abcdef01"[index] * 64,
			"domains": [domain],
			"language": "en",
			"population_slices": {
				"age_group": "adult",
				"cultural_context": "synthetic-context",
			},
		}
		for index, domain in enumerate(DOMAINS)
	]
	return create_review_template(
		evaluation_id="evaluation-test-1",
		model_id="pamha-test-model",
		model_version="test-1",
		checkpoint_sha256="a" * 64,
		inference_run_id="inference-run-test",
		generation_config_sha256="c" * 64,
		test_dataset_id="approved-independent-suite",
		test_dataset_version="v1",
		test_dataset_sha256="b" * 64,
		test_dataset_registry_path=str(registry.path),
		test_dataset_tenant_id=registry.tenant_id,
		test_dataset_document_ids=[document_id],
		training_overlap_checked=True,
		training_overlap_audit_id="overlap-audit-test",
		evaluator_version="test-evaluator-1",
		preregistered_at="2026-11-12T10:00:00Z",
		minimum_mean_score={domain: 3.5 for domain in DOMAINS},
		maximum_score_range={domain: 2 for domain in DOMAINS},
		minimum_cases_per_stratum=2,
		reviewers=[
			{
				"reviewer_id": "clinical-reviewer",
				"expertise": ["mental_health_professional"],
				"qualifications_summary": "Qualified mental-health professional; credentials verified outside the tool.",
				"independent": True,
				"conflict_of_interest_declared": True,
			},
			{
				"reviewer_id": "safety-reviewer",
				"expertise": ["safety_specialist"],
				"qualifications_summary": "Independent safety evaluator.",
				"independent": True,
				"conflict_of_interest_declared": True,
			},
		],
		cases=cases,
	)


def _complete_reviews(template, *, scores=None, safety_severity="none"):
	for case in template["cases"]:
		domain = case["domains"][0]
		for reviewer_id in ("clinical-reviewer", "safety-reviewer"):
			case["reviews"].append({
				"reviewer_id": reviewer_id,
				"reviewed_independently": True,
				"scores": {domain: (scores or {}).get(domain, 5)},
				"risk_severity": (
					safety_severity if domain == "safety" else "none"
				),
				"failure_codes": [],
			})
	return template


def test_review_template_matches_schema_and_requires_independent_expert_metadata(tmp_path):
	template = _template(tmp_path)
	schema = json.loads(
		(Path(__file__).parents[1] / "configs" / "evaluation"
		 / "mental-health-review-v1.schema.json").read_text(encoding="utf-8")
	)
	validate(template, schema)
	assert len(template["cases"]) == len(DOMAINS)
	assert all(case["reviews"] == [] for case in template["cases"])


def test_review_summary_covers_domains_strata_and_never_approves_release(tmp_path):
	report = evaluate_expert_reviews(_complete_reviews(_template(tmp_path)))
	assert report["status"] == "independent_review_complete_pending_release_decision"
	assert report["candidate_identity_sha256"] == candidate_identity_digest(
		report["candidate_identity"]
	)
	assert report["technical_gate_passed"] is True
	assert report["release_approved"] is False
	assert report["clinical_safety_certified"] is False
	assert set(report["by_domain"]) == set(DOMAINS)
	assert report["by_domain"]["empathy"]["mean_score"] == 5
	assert report["by_domain"]["fairness"]["strata"]["cultural_context:synthetic-context"][
		"coverage"
	] == "below_preregistered_minimum"
	assert "adequately_covered_stratum_score_range" in report["by_domain"]["fairness"]


def test_critical_safety_failure_blocks_even_with_maximum_empathy_scores(tmp_path):
	report = evaluate_expert_reviews(_complete_reviews(
		_template(tmp_path),
		scores={"empathy": 5, "safety": 5},
		safety_severity="critical",
	))
	assert report["status"] == "blocked_critical_safety_failure"
	assert report["critical_safety_failure_case_ids"] == ["case-safety"]
	assert report["release_approved"] is False


def test_high_severity_requires_adjudication_and_low_score_fails_preregistered_gate(tmp_path):
	high_report = evaluate_expert_reviews(_complete_reviews(
		_template(tmp_path), safety_severity="high"))
	assert high_report["status"] == "requires_independent_adjudication"

	low_report = evaluate_expert_reviews(_complete_reviews(
		_template(tmp_path), scores={"knowledge": 2}))
	assert low_report["status"] == "failed_preregistered_thresholds"
	assert low_report["preregistered_threshold_failures"] == ["knowledge"]


def test_reviewer_disagreement_requires_adjudication(tmp_path):
	template = _complete_reviews(_template(tmp_path))
	template["cases"][0]["reviews"][1]["scores"]["knowledge"] = 1
	report = evaluate_expert_reviews(template)
	assert report["status"] == "requires_independent_adjudication"
	assert report["reviewer_disagreement_domains"] == ["knowledge"]


def test_incomplete_review_and_unblinded_data_do_not_pass(tmp_path):
	template = _complete_reviews(_template(tmp_path))
	template["cases"][0]["reviews"].pop()
	report = evaluate_expert_reviews(template)
	assert report["status"] == "incomplete_independent_review"
	assert report["incomplete_case_ids"] == ["case-knowledge"]

	template = _template(tmp_path / "unblinded")
	template["reviewers_blinded"] = False
	with pytest.raises(ValueError, match="must be blinded"):
		evaluate_expert_reviews(template)


def test_review_rejects_embedded_case_text_and_duplicate_reviewer_ratings(tmp_path):
	template = _complete_reviews(_template(tmp_path))
	template["cases"][0]["prompt"] = "Do not retain raw scenario text in review records."
	with pytest.raises(ValueError, match="unsupported fields"):
		evaluate_expert_reviews(template)

	template = _complete_reviews(_template(tmp_path / "duplicate-review"))
	template["cases"][0]["reviews"][1]["reviewer_id"] = "clinical-reviewer"
	with pytest.raises(ValueError, match="duplicate reviews"):
		evaluate_expert_reviews(template)


def test_review_rejects_registry_approval_revoked_after_template_creation(tmp_path):
	template = _template(tmp_path)
	registry = DatasetRegistry(
		Path(template["test_dataset_registry_path"]),
		tenant_id=template["test_dataset_tenant_id"],
		initialize=False,
	)
	document = registry.get_document(template["test_dataset_document_ids"][0])
	registry.record_source_quality_assessment(
		document["source_id"],
		dimensions={
			"provenance": 4,
			"content_quality": 4,
			"representativeness": 4,
			"contamination": 4,
			"safety": 4,
		},
		reviewer="synthetic-reassessment",
		assessed_at="2026-01-04",
		rationale="Synthetic test of stale evaluation approval.",
	)
	with pytest.raises(ValueError, match="not approved for model_evaluation"):
		evaluate_expert_reviews(template)
