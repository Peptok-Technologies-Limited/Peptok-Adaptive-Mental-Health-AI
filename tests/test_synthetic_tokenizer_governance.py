from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from jsonschema import validate
from privacy_fixtures import (
	SyntheticDatasetRegistry,
	register_synthetic_privacy_activity,
)

from pamha_core.data import (
	DATASET_CLASS_PURPOSES,
	SYNTHETIC_TOKENIZER_DATASET_CLASS,
	prepare_corpus,
)
from pamha_core.data.preparation import verify_prepared_approvals
from pamha_core.data.registry import AUTHORITY_ROLES

ROOT = Path(__file__).parents[1]
QUALITY_DIMENSIONS = (
	"provenance", "content_quality", "representativeness", "contamination", "safety",
)


def _sha256(value: bytes) -> str:
	return hashlib.sha256(value).hexdigest()


def _canonical_sha256(value) -> str:
	encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
	return _sha256(encoded.encode("utf-8"))


def _synthetic_metadata(document_hashes: list[str]) -> tuple[dict, dict]:
	generation_config = {"temperature": 0.4, "seed": 17, "max_tokens": 128}
	provenance = {
		"generator_id": "pamha-test-generator",
		"model_name": "fixture-model",
		"model_version": "1.0",
		"generation_config": generation_config,
		"generation_config_sha256": _canonical_sha256(generation_config),
		"prompt_version": "fixture-prompt-v1",
		"prompt_sha256": "a" * 64,
		"generated_at": "2026-01-02T03:04:05Z",
		"dataset_lineage": [{"lineage_id": "fixture-run-1", "sha256": "b" * 64}],
	}
	sorted_hashes = sorted(document_hashes)
	assessment = {
		"assessment_version": 1,
		"assessed_at": date.today().isoformat(),
		"assessor": "synthetic-test-reviewer",
		"evidence_ref": "synthetic-test-evidence",
		"evidence_sha256": "c" * 64,
		"rubric_version": "pamha-synthetic-assessment-v1",
		"document_sha256s": sorted_hashes,
		"corpus_sha256": _canonical_sha256(sorted_hashes),
		"contamination_reference_ids": ["approved-reference-corpus-v1"],
		"metrics": {
			"document_count": len(sorted_hashes),
			"total_word_count": 10000,
			"distinct_word_count": 500,
			"lexical_diversity": 0.05,
			"language_register_counts": {
				"formal": 10,
				"plain_language": 10,
				"conversational": 10,
				"community_variant": 10,
			},
			"exact_duplicate_rate": 0,
			"near_duplicate_rate": 0.05,
			"near_duplicate_similarity_threshold": 0.9,
			"contamination_reference_count": 1,
			"exact_contamination_rate": 0,
			"near_contamination_rate": 0.01,
			"domain_coverage": {
				"core_mental_health": 10,
				"wellbeing_and_coping": 10,
				"help_seeking_and_support": 10,
			},
			"human_reviewed_document_count": 50,
			"human_quality_score": 80,
			"safety_score": 90,
			"critical_safety_issue_count": 0,
		},
	}
	return provenance, assessment


def _create_synthetic_registry(
	tmp_path: Path,
	*,
	approval_decision: str | None = "APPROVED_FOR_TRAINING",
	expires_at: str | None = None,
	source_quality_dimension_score: int = 4,
) -> tuple[SyntheticDatasetRegistry, str, list[str]]:
	registry = SyntheticDatasetRegistry(tmp_path / "registry.sqlite", tenant_id="fixture-tenant")
	paths = []
	for index in range(50):
		path = tmp_path / f"synthetic-{index}.txt"
		path.write_text(
			(
				f"Synthetic wellbeing passage number {index} discusses coping skills, "
				"clear language, supportive relationships, and appropriate help seeking. "
			) * 4,
			encoding="utf-8",
		)
		paths.append(path)
	provenance, assessment = _synthetic_metadata(
		[registry.sha256_file(path) for path in paths])
	privacy_activity_id = register_synthetic_privacy_activity(registry)
	source_metadata = {
		"dataset_name": "Synthetic tokenizer governance fixture",
		"original_source": "Generated test-only source",
		"publisher": "PAMHA test suite",
		"source_url": "https://example.test/synthetic",
		"license_name": "Apache License 2.0",
		"license_version": "2.0",
		"license_identifier": "Apache-2.0",
		"license_url": "https://www.apache.org/licenses/LICENSE-2.0.txt",
		"commercial_use_permission": True,
		"modification_permission": True,
		"redistribution_permission": True,
		"commercial_ml_training_permission": True,
		"ai_training_permission": True,
		"acquisition_method": "generated_test_fixture",
		"source_type": "other_approved",
		"modification_restrictions": "Test only",
		"redistribution_restrictions": "Test only",
		"attribution_requirements": "Test fixture",
		"date_acquired": date.today().isoformat(),
		"category": "mental_health_education",
		"tokenizer_category": "mental_health_psychology",
		"health_content_review_status": "approved",
		"privacy_activity_id": privacy_activity_id,
		"dataset_class": SYNTHETIC_TOKENIZER_DATASET_CLASS,
		"synthetic_provenance": provenance,
		"synthetic_quality_assessment": assessment,
	}
	source_schema = json.loads(
		(ROOT / "configs" / "corpus-source.schema.json").read_text(encoding="utf-8"))
	validate(source_metadata, source_schema)
	registration_schema = json.loads(
		(ROOT / "configs" / "source-registration.schema.json").read_text(encoding="utf-8"))
	validate(source_metadata, registration_schema)
	source_id = registry.register_source(**source_metadata)
	registry.record_license_review(
		source_id, status="verified", reviewer="synthetic-test-reviewer",
		reviewed_at=date.today().isoformat(), rationale="Test fixture only.",
		evidence_ref=source_metadata["license_url"])
	registry.record_source_quality_assessment(
		source_id, dimensions={
			name: source_quality_dimension_score for name in QUALITY_DIMENSIONS},
		reviewer="synthetic-test-reviewer", assessed_at=date.today().isoformat(),
		rationale="Test fixture only.",
	)
	document_ids = []
	evidence_path = tmp_path / "document-review-evidence.txt"
	evidence_path.write_text("Test-only review evidence.", encoding="utf-8")
	evidence_hash = registry.sha256_file(evidence_path)
	for index, path in enumerate(paths):
		document_id = registry.register_document(
			source_id, path, split_group_id=f"synthetic-group-{index}")
		document_ids.append(document_id)
		registry.review_document(
			document_id, status="approved", reviewer="synthetic-test-reviewer",
			reviewed_at=date.today().isoformat(), evidence_ref=str(evidence_path),
			evidence_sha256=evidence_hash,
			details={
				"governance_assessment": {
					"provenance": "verified",
					"license_and_permitted_use": "reviewed",
					"privacy": "reviewed",
					"deidentification": "assessed",
					"poisoning": "reviewed",
					"access_control": "restricted",
					"notes": "Synthetic test fixture only.",
				}
			},
		)
	if approval_decision is not None and source_quality_dimension_score >= 4:
		for role in AUTHORITY_ROLES:
			registry.record_authority_decision(
				source_id, document_ids, purpose="tokenizer_fitting",
				authority_role=role, decision=approval_decision,
				identity=f"Synthetic {role}", decided_at=date.today().isoformat(),
				rationale="Test fixture only.", expires_at=expires_at,
			)
	return registry, source_id, document_ids


def test_synthetic_dataset_class_is_tokenizer_only_and_general_language_supports_dapt():
	assert DATASET_CLASS_PURPOSES["synthetic_tokenizer_corpus"] == ("tokenizer_fitting",)
	assert DATASET_CLASS_PURPOSES["synthetic_training_examples"] == ("supervised_finetuning",)
	assert DATASET_CLASS_PURPOSES["general_language_pretraining"] == (
		"tokenizer_fitting", "foundation_model_pretraining", "domain_adaptive_pretraining")


def test_synthetic_source_requires_provenance_and_quality_assessment(tmp_path):
	registry = SyntheticDatasetRegistry(tmp_path / "registry.sqlite", tenant_id="fixture-tenant")
	metadata = {
		"dataset_name": "Invalid synthetic source",
		"original_source": "Generated",
		"publisher": "PAMHA",
		"license_name": "Unknown",
		"license_version": "Unknown",
		"acquisition_method": "generated",
		"source_type": "other_approved",
		"modification_restrictions": "None documented",
		"redistribution_restrictions": "None documented",
		"attribution_requirements": "None documented",
		"date_acquired": date.today().isoformat(),
		"category": "mental_health_education",
		"dataset_class": SYNTHETIC_TOKENIZER_DATASET_CLASS,
	}
	with pytest.raises(TypeError, match="requires synthetic_provenance"):
		registry.register_source(**metadata)


def test_synthetic_metadata_cannot_be_attached_to_another_class(tmp_path):
	registry, _, _ = _create_synthetic_registry(tmp_path)
	document = registry.all_documents()[0]
	metadata = _synthetic_metadata([document["document_sha256"]])
	with pytest.raises(ValueError, match="do not reclassify synthetic data"):
		registry.register_source(
			dataset_name="Misclassified",
			original_source="Generated",
			publisher="PAMHA",
			acquisition_method="generated",
			source_type="other_approved",
			modification_restrictions="None documented",
			redistribution_restrictions="None documented",
			attribution_requirements="None documented",
			date_acquired=date.today().isoformat(),
			category="general_language",
			dataset_class="general_language_pretraining",
			synthetic_provenance=metadata[0],
			synthetic_quality_assessment=metadata[1],
		)


def test_synthetic_assessment_enforces_numeric_gates(tmp_path):
	registry = SyntheticDatasetRegistry(tmp_path / "registry.sqlite", tenant_id="fixture-tenant")
	hashes = [f"{index:064x}" for index in range(50)]
	provenance, assessment = _synthetic_metadata(hashes)
	assessment["metrics"]["near_duplicate_rate"] = 0.051
	with pytest.raises(ValueError, match="near_duplicate_rate must be at most 0.05"):
		registry.register_source(
			dataset_name="Threshold test",
			original_source="Generated",
			publisher="PAMHA",
			acquisition_method="generated",
			source_type="other_approved",
			modification_restrictions="Test",
			redistribution_restrictions="Test",
			attribution_requirements="Test",
			date_acquired=date.today().isoformat(),
			category="mental_health_education",
			dataset_class=SYNTHETIC_TOKENIZER_DATASET_CLASS,
			synthetic_provenance=provenance,
			synthetic_quality_assessment=assessment,
		)


def test_eligible_synthetic_source_requires_all_current_authorities(tmp_path):
	registry, source_id, document_ids = _create_synthetic_registry(tmp_path)
	status = registry.training_approval_status(document_ids[0], purpose="tokenizer_fitting")
	assert status["status"] == "APPROVED_FOR_TRAINING"
	pretraining_status = registry.training_approval_status(
		document_ids[0], purpose="foundation_model_pretraining")
	assert pretraining_status["status"] == "PENDING_COMPLIANCE_REVIEW"
	assert "synthetic_corpus_tokenizer_fitting_only" in pretraining_status["restrictions"]
	snapshot = registry.authority_approval_snapshot(
		document_ids, purpose="tokenizer_fitting")
	assert snapshot["documents"][document_ids[0]]["source"]["synthetic_provenance"]["model_version"] == "1.0"
	assert snapshot["documents"][document_ids[0]]["source"]["synthetic_quality_assessment"]["metrics"][
		"human_quality_score"
	] == 80
	assert snapshot["test_fixture_registry"] is True
	with pytest.raises(ValueError, match="limited to tokenizer_fitting"):
		registry.record_authority_decision(
			source_id, document_ids, purpose="foundation_model_pretraining",
			authority_role=AUTHORITY_ROLES[0], decision="APPROVED_FOR_TRAINING",
			identity=f"Synthetic {AUTHORITY_ROLES[0]}", decided_at=date.today().isoformat(),
			rationale="Test-only ineligible purpose.")


def test_synthetic_source_is_ineligible_without_approval(tmp_path):
	registry, _, document_ids = _create_synthetic_registry(
		tmp_path, approval_decision=None)
	status = registry.training_approval_status(document_ids[0], purpose="tokenizer_fitting")
	assert status["status"] == "PENDING_COMPLIANCE_REVIEW"
	assert set(status["missing_authority_roles"]) == set(AUTHORITY_ROLES)


def test_synthetic_source_below_source_quality_floor_is_ineligible(tmp_path):
	registry, _, document_ids = _create_synthetic_registry(
		tmp_path, source_quality_dimension_score=3)
	status = registry.training_approval_status(document_ids[0], purpose="tokenizer_fitting")
	assert status["status"] == "PENDING_COMPLIANCE_REVIEW"
	assert "synthetic_source_quality_score_below_80" in status["restrictions"]


def test_synthetic_source_expired_approval_is_ineligible(tmp_path):
	yesterday = (date.today() - timedelta(days=1)).isoformat()
	registry, _, document_ids = _create_synthetic_registry(
		tmp_path, expires_at=yesterday)
	status = registry.training_approval_status(document_ids[0], purpose="tokenizer_fitting")
	assert status["status"] == "PENDING_COMPLIANCE_REVIEW"
	assert set(status["missing_authority_roles"]) == set(AUTHORITY_ROLES)


def test_synthetic_source_rejected_authority_decision_revokes_current_approval(tmp_path):
	registry, source_id, document_ids = _create_synthetic_registry(tmp_path)
	registry.record_authority_decision(
		source_id, document_ids, purpose="tokenizer_fitting",
		authority_role=AUTHORITY_ROLES[0], decision="REJECTED",
		identity=f"Synthetic {AUTHORITY_ROLES[0]}", decided_at=date.today().isoformat(),
		rationale="Test-only revocation.",
	)
	status = registry.training_approval_status(document_ids[0], purpose="tokenizer_fitting")
	assert status["status"] == "REJECTED"


def test_synthetic_metadata_change_invalidates_prior_authority_decisions(tmp_path):
	registry, _, document_ids = _create_synthetic_registry(tmp_path)
	with registry._connect() as connection:
		row = connection.execute(
			"SELECT synthetic_provenance_json FROM sources WHERE source_id = ?",
			(registry.all_documents()[0]["source_id"],),
		).fetchone()
		provenance = json.loads(row["synthetic_provenance_json"])
		provenance["model_version"] = "changed-after-review"
		connection.execute(
			"UPDATE sources SET synthetic_provenance_json = ? WHERE source_id = ?",
			(json.dumps(provenance, sort_keys=True), registry.all_documents()[0]["source_id"]),
		)
	status = registry.training_approval_status(document_ids[0], purpose="tokenizer_fitting")
	assert status["status"] == "PENDING_COMPLIANCE_REVIEW"
	assert set(status["missing_authority_roles"]) == set(AUTHORITY_ROLES)


def test_synthetic_assessment_must_match_registered_source_documents(tmp_path):
	registry, source_id, document_ids = _create_synthetic_registry(tmp_path)
	additional = tmp_path / "added-after-assessment.txt"
	additional.write_text("A synthetic document added after assessment.", encoding="utf-8")
	registry.register_document(source_id, additional, split_group_id="late-document")
	with pytest.raises(ValueError, match="assessment document hashes do not match"):
		registry.authority_approval_snapshot(document_ids, purpose="tokenizer_fitting")


def test_test_fixture_registry_cannot_authorize_production_training(tmp_path, monkeypatch):
	registry = SyntheticDatasetRegistry(tmp_path / "registry.sqlite", tenant_id="fixture-tenant")
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")
	with pytest.raises(ValueError, match="test-fixture registry is only permitted in testing"):
		verify_prepared_approvals({
			"approval_snapshot": {
				"registry_path": str(registry.path),
				"tenant_id": "fixture-tenant",
				"test_fixture_registry": True,
			}
		}, purpose="tokenizer_fitting")


def test_test_fixture_registry_cannot_prepare_outside_testing(tmp_path, monkeypatch):
	registry = SyntheticDatasetRegistry(tmp_path / "registry.sqlite", tenant_id="fixture-tenant")
	output = tmp_path / "prepared"
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")

	with pytest.raises(ValueError, match="only permitted in testing"):
		prepare_corpus(
			registry.path, output, tenant_id="fixture-tenant",
			dataset_name="fixture-must-not-be-prepared",
		)
	assert not output.exists()
