import base64
import hashlib
import json
import sqlite3

import pytest
from privacy_fixtures import (
	SyntheticDatasetRegistry,
	register_synthetic_privacy_activity,
)

from pamha_core.data import (
	DATASET_CLASS_PURPOSES,
	prepare_corpus,
	split_document_groups,
)
from pamha_core.data import (
	DatasetRegistry as _DatasetRegistry,
)
from pamha_core.data.preparation import _check_approval, verify_prepared_dataset
from pamha_core.data.registry import AUTHORITY_ROLES

DatasetRegistry = SyntheticDatasetRegistry


def register_source(
	registry: DatasetRegistry, *, commercial_permission=True,
	ai_training_permission=True, source_type="other_approved",
	dataset_name="Synthetic demonstration source",
	license_name="Apache License 2.0",
	license_identifier="Apache-2.0",
	license_url="https://www.apache.org/licenses/LICENSE-2.0.txt",
	dataset_class="general_language_pretraining",
	**overrides,
) -> str:
	privacy_activity_id = register_synthetic_privacy_activity(registry)
	metadata = {
		"dataset_name": dataset_name,
		"original_source": "Synthetic test fixture",
		"publisher": "Test publisher",
		"source_url": "https://example.test/synthetic-dataset",
		"license_name": license_name,
		"license_version": "1",
		"license_identifier": license_identifier,
		"license_url": license_url,
		"commercial_ml_training_permission": commercial_permission,
		"commercial_use_permission": commercial_permission,
		"ai_training_permission": ai_training_permission,
		"modification_permission": True,
		"redistribution_permission": True,
		"acquisition_method": "synthetic test fixture",
		"source_type": source_type,
		"modification_restrictions": "Test only",
		"redistribution_restrictions": "Test only",
		"attribution_requirements": "Test attribution",
		"date_acquired": "2026-01-01",
		"category": "general_language",
		"dataset_class": dataset_class,
		"privacy_activity_id": privacy_activity_id,
	}
	metadata.update(overrides)
	source_id = registry.register_source(**metadata)
	registry.record_license_review(
		source_id, status="verified", reviewer="synthetic-test-reviewer",
		reviewed_at="2026-01-02", rationale="Synthetic unit-test licensing fixture.",
		evidence_ref=license_url)
	registry.record_source_quality_assessment(
		source_id,
		dimensions={dimension: 4 for dimension in (
			"provenance", "content_quality", "representativeness", "contamination", "safety")},
		reviewer="synthetic-test-reviewer", assessed_at="2026-01-02",
		rationale="Synthetic unit-test source-quality assessment.",
	)
	return source_id


def approved_review_details() -> dict:
	return {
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
		"review_notes": "Synthetic test evidence only; not a legal clearance template.",
		"governance_assessment": {
			"provenance": "verified",
			"license_and_permitted_use": "reviewed",
			"privacy": "reviewed",
			"deidentification": "assessed",
			"poisoning": "reviewed",
			"access_control": "restricted",
			"notes": "Synthetic test-only governance assessment.",
		},
	}


def record_three_authority_approvals(
	registry, source_id, document_ids, *, purpose="tokenizer_fitting",
	decision="APPROVED_FOR_TRAINING", conditions=None,
):
	results = []
	for role in (
		"Data Compliance Officer",
		"Approved Mental Health Professional",
		"Chief Executive Officer",
	):
		results.append(registry.record_authority_decision(
			source_id, document_ids, purpose=purpose, authority_role=role,
			decision=decision, identity=f"Test {role}", decided_at="2026-01-03",
			rationale=f"Synthetic test decision by {role}.", conditions=conditions or [],
		))
	return results


def test_legacy_document_review_evidence_does_not_authorize_training(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "fixture.txt"
	document_path.write_text("Synthetic text used only for a registry unit test.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	assert registry.get_document(document_id)["approval_status"] == "pending"
	evidence = tmp_path / "evidence.txt"
	evidence.write_text("Synthetic test fixture, not real legal evidence.", encoding="utf-8")
	evidence_hash = hashlib.sha256(evidence.read_bytes()).hexdigest()
	with pytest.raises(ValueError, match="Evidence file checksum"):
		registry.review_document(document_id, status="approved", reviewer="test", reviewed_at="2026-01-02",
							 evidence_ref=str(evidence), evidence_sha256="0" * 64,
							 details=approved_review_details())
	registry.review_document(document_id, status="approved", reviewer="test", reviewed_at="2026-01-02",
						 evidence_ref=str(evidence), evidence_sha256=evidence_hash,
						 details=approved_review_details())
	assert registry.approved_documents() == []
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "PENDING_COMPLIANCE_REVIEW"
	with registry._connect() as connection:
		assert connection.execute("SELECT COUNT(*) FROM approval_history").fetchone()[0] == 1


def test_training_approval_requires_documented_governance_assessment(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "fixture.txt"
	document_path.write_text("Synthetic approved training review fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	evidence_path = tmp_path / "evidence.txt"
	evidence_path.write_text("Synthetic governance evidence.", encoding="utf-8")
	registry.review_document(
		document_id, status="approved", reviewer="test", reviewed_at="2026-01-02",
		evidence_ref=str(evidence_path),
		evidence_sha256=hashlib.sha256(evidence_path.read_bytes()).hexdigest(),
		details=approved_review_details() | {"governance_assessment": None},
	)
	record_three_authority_approvals(registry, source_id, [document_id])
	with pytest.raises(TypeError, match="no structured governance assessment"):
		registry.authority_approval_snapshot([document_id], purpose="tokenizer_fitting")


def test_missing_legacy_evidence_attachment_does_not_invalidate_snapshot(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "fixture.txt"
	document_path.write_text("Synthetic legacy snapshot fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	evidence_path = tmp_path / "evidence.txt"
	evidence_path.write_text("Historical evidence attachment.", encoding="utf-8")
	evidence_hash = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
	registry.review_document(
		document_id, status="approved", reviewer="test", reviewed_at="2026-01-02",
		evidence_ref=str(evidence_path), evidence_sha256=evidence_hash,
		details=approved_review_details(),
	)
	snapshot = registry.approval_snapshot([document_id])

	evidence_path.unlink()
	registry.verify_approval_snapshot(snapshot)


def test_source_tokenizer_category_is_preserved_in_document_provenance(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = registry.register_source(
		dataset_name="Synthetic categorization source",
		original_source="Synthetic test fixture",
		publisher="Test publisher",
		license_name="Test-only permission",
		license_version="1",
		commercial_ml_training_permission=True,
		ai_training_permission=True,
		acquisition_method="synthetic test fixture",
		source_type="other_approved",
		modification_restrictions="Test only",
		redistribution_restrictions="Test only",
		attribution_requirements="Test attribution",
		date_acquired="2026-01-01",
		category="educational_material",
		tokenizer_category="medical_terminology",
	)
	document_path = tmp_path / "terms.txt"
	document_path.write_text("Synthetic term category fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	assert registry.get_document(document_id)["tokenizer_category"] == "medical_terminology"


def test_source_rejects_unknown_tokenizer_category(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	with pytest.raises(ValueError, match="tokenizer_category must be one of"):
		registry.register_source(
			dataset_name="Synthetic source", original_source="Synthetic fixture", publisher="Test",
			license_name="Test-only permission", license_version="1",
			commercial_ml_training_permission=True, ai_training_permission=True,
			acquisition_method="synthetic test fixture", source_type="other_approved",
			modification_restrictions="Test only", redistribution_restrictions="Test only",
			attribution_requirements="Test attribution", date_acquired="2026-01-01",
			category="general_language", tokenizer_category="unclassified")


def test_missing_license_and_permission_metadata_remain_ineligible(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = registry.register_source(
		dataset_name="Synthetic source with unknown rights metadata",
		original_source="Synthetic fixture",
		publisher="Test",
		license_name="unknown",
		license_version="unknown",
		commercial_ml_training_permission=None,
		ai_training_permission=None,
		acquisition_method="synthetic test fixture",
		source_type="other_approved",
		modification_restrictions="unknown",
		redistribution_restrictions="unknown",
		attribution_requirements="unknown",
		date_acquired="2026-01-01",
		category="general_language",
	)
	document_path = tmp_path / "fixture.txt"
	document_path.write_text("Synthetic source content with unresolved permissions.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "PENDING_COMPLIANCE_REVIEW"
	record_three_authority_approvals(registry, source_id, [document_id])
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "PENDING_COMPLIANCE_REVIEW"


def test_missing_license_evidence_can_be_registered_but_not_approved(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = registry.register_source(
		dataset_name="Synthetic source with missing licence evidence",
		original_source="Synthetic fixture",
		publisher="Test",
		source_url="https://example.test/synthetic-dataset",
		license_name="unknown",
		license_version="unknown",
		ai_training_permission=True,
		commercial_ml_training_permission=True,
		acquisition_method="synthetic test fixture",
		source_type="other_approved",
		modification_restrictions="unknown",
		redistribution_restrictions="unknown",
		attribution_requirements="unknown",
		date_acquired="2026-01-01",
		category="general_language",
	)
	document_path = tmp_path / "missing-license.txt"
	document_path.write_text("Synthetic fixture with no licence evidence.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)

	assert registry.get_document(document_id)["license_verification_status"] == "unverified"
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "PENDING_COMPLIANCE_REVIEW"
	with pytest.raises(ValueError, match="specific licence name and identifier"):
		registry.record_license_review(
			source_id, status="verified", reviewer="test-reviewer",
			reviewed_at="2026-01-02", rationale="No licence evidence is available.",
			evidence_ref="https://example.test/missing-license",
		)


def test_invalid_license_evidence_is_not_verified(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = registry.register_source(
		dataset_name="Synthetic source with invalid licence evidence",
		original_source="Synthetic fixture",
		publisher="Test",
		source_url="https://example.test/synthetic-dataset",
		license_name="Apache License 2.0",
		license_version="2.0",
		license_identifier="Apache-2.0",
		ai_training_permission=True,
		commercial_ml_training_permission=True,
		acquisition_method="synthetic test fixture",
		source_type="other_approved",
		modification_restrictions="Test only",
		redistribution_restrictions="Test only",
		attribution_requirements="Test attribution",
		date_acquired="2026-01-01",
		category="general_language",
	)
	evidence_path = tmp_path / "review-not-license.txt"
	evidence_path.write_text("This is not preserved licence text.", encoding="utf-8")
	evidence_hash = hashlib.sha256(evidence_path.read_bytes()).hexdigest()

	with pytest.raises(ValueError, match="HTTPS licence URL or locally preserved licence text"):
		registry.record_license_review(
			source_id, status="verified", reviewer="test-reviewer",
			reviewed_at="2026-01-02", rationale="Evidence does not establish a licence.",
			evidence_ref=str(evidence_path), evidence_sha256=evidence_hash,
		)

	source_with_bad_checksum = registry.register_source(
		dataset_name="Synthetic source with mismatched preserved licence checksum",
		original_source="Synthetic fixture",
		publisher="Test",
		source_url="https://example.test/synthetic-dataset",
		license_name="Apache License 2.0",
		license_version="2.0",
		license_identifier="Apache-2.0",
		license_text_path=str(evidence_path),
		license_text_sha256="a" * 64,
		ai_training_permission=True,
		commercial_ml_training_permission=True,
		acquisition_method="synthetic test fixture",
		source_type="other_approved",
		modification_restrictions="Test only",
		redistribution_restrictions="Test only",
		attribution_requirements="Test attribution",
		date_acquired="2026-01-01",
		category="general_language",
	)
	with pytest.raises(ValueError, match="Preserved licence text is missing or its checksum"):
		registry.record_license_review(
			source_with_bad_checksum, status="verified", reviewer="test-reviewer",
			reviewed_at="2026-01-02", rationale="The registered checksum is incorrect.",
			evidence_ref=str(evidence_path), evidence_sha256=evidence_hash,
		)

	with pytest.raises(ValueError, match="license_url must use HTTPS"):
		registry.register_source(
			dataset_name="Synthetic source with insecure licence URL",
			original_source="Synthetic fixture",
			publisher="Test",
			license_name="Apache License 2.0",
			license_version="2.0",
			license_url="http://example.test/license",
			acquisition_method="synthetic test fixture",
			source_type="other_approved",
			modification_restrictions="Test only",
			redistribution_restrictions="Test only",
			attribution_requirements="Test attribution",
			date_acquired="2026-01-01",
			category="general_language",
		)


def test_preserved_license_text_can_be_verified_and_does_not_approve_training(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	license_path = tmp_path / "apache-license-evidence.txt"
	license_path.write_text("Actual preserved licence text for this synthetic test.", encoding="utf-8")
	license_hash = hashlib.sha256(license_path.read_bytes()).hexdigest()
	source_id = registry.register_source(
		dataset_name="Synthetic source with preserved licence text",
		original_source="Synthetic fixture",
		publisher="Test",
		source_url="https://example.test/synthetic-dataset",
		license_name="Apache License 2.0",
		license_version="2.0",
		license_identifier="Apache-2.0",
		license_text_path=str(license_path),
		license_text_sha256=license_hash,
		ai_training_permission=True,
		commercial_ml_training_permission=True,
		acquisition_method="synthetic test fixture",
		source_type="other_approved",
		modification_restrictions="Test only",
		redistribution_restrictions="Test only",
		attribution_requirements="Test attribution",
		date_acquired="2026-01-01",
		category="general_language",
	)
	document_path = tmp_path / "preserved-license-source.txt"
	document_path.write_text("Synthetic source content with preserved licence text.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)

	review_id = registry.record_license_review(
		source_id, status="verified", reviewer="test-reviewer",
		reviewed_at="2026-01-02", rationale="The preserved licence text was reviewed.",
		evidence_ref=str(license_path), evidence_sha256=license_hash,
	)

	assert registry.get_document(document_id)["license_review_id"] == review_id
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "PENDING_COMPLIANCE_REVIEW"


def test_ambiguous_and_rejected_license_reviews_remain_ineligible(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "ambiguous-license.txt"
	document_path.write_text("Synthetic source with ambiguous licence evidence.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)

	for status, expected in (
		("ambiguous", "PENDING_COMPLIANCE_REVIEW"),
		("rejected", "RESTRICTED_BY_LAW_OR_LICENCE"),
	):
		registry.record_license_review(
			source_id, status=status, reviewer="test-reviewer",
			reviewed_at="2026-01-04", rationale=f"Synthetic {status} licence review.",
			evidence_ref="https://www.apache.org/licenses/LICENSE-2.0.txt",
		)
		assert registry.training_approval_status(
			document_id, purpose="tokenizer_fitting"
		)["status"] == expected


def test_tokenizer_approval_does_not_authorize_foundation_pretraining(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "tokenizer-only.txt"
	document_path.write_text("Synthetic tokenizer-only authority approval.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	record_three_authority_approvals(
		registry, source_id, [document_id], purpose="tokenizer_fitting")

	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "APPROVED_FOR_TRAINING"
	assert registry.training_approval_status(
		document_id, purpose="foundation_model_pretraining"
	)["status"] == "PENDING_COMPLIANCE_REVIEW"


def test_new_license_review_invalidates_decisions_for_previous_review(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "review-bound-approval.txt"
	document_path.write_text("Synthetic source approved under one licence review.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	record_three_authority_approvals(registry, source_id, [document_id])
	prior_review_id = registry.get_document(document_id)["license_review_id"]

	new_review_id = registry.record_license_review(
		source_id, status="verified", reviewer="second-test-reviewer",
		reviewed_at="2026-01-04", rationale="A new source-level licence review supersedes the prior review.",
		evidence_ref="https://www.apache.org/licenses/LICENSE-2.0.txt",
	)

	assert new_review_id != prior_review_id
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "PENDING_COMPLIANCE_REVIEW"


def test_missing_ai_training_permission_does_not_auto_reject_or_approve(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry, ai_training_permission=None)
	document_path = tmp_path / "fixture.txt"
	document_path.write_text("Synthetic source content with unresolved permissions.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "PENDING_COMPLIANCE_REVIEW"
	record_three_authority_approvals(registry, source_id, [document_id])
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "PENDING_COMPLIANCE_REVIEW"


def test_authority_workflow_surfaces_each_pending_decision(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "workflow.txt"
	document_path.write_text("Synthetic workflow fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	decisions = (
		("Data Compliance Officer", "PENDING_CLINICAL_REVIEW"),
		("Approved Mental Health Professional", "PENDING_CEO_APPROVAL"),
		("Chief Executive Officer", "APPROVED_FOR_TRAINING"),
	)
	for role, expected_status in decisions:
		registry.record_authority_decision(
			source_id,
			[document_id],
			purpose="tokenizer_fitting",
			authority_role=role,
			decision="APPROVED_FOR_TRAINING",
			identity=f"Synthetic {role}",
			decided_at="2026-01-03",
			rationale=f"Synthetic test decision by {role}.",
		)
		assert registry.training_approval_status(
			document_id, purpose="tokenizer_fitting"
		)["status"] == expected_status


def test_public_domain_source_can_be_registered_while_jurisdiction_is_unresolved(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = registry.register_source(
		dataset_name="Synthetic public-domain fixture", original_source="Synthetic fixture",
		publisher="Test", license_name="Public domain", license_version="1",
		commercial_ml_training_permission=None, ai_training_permission=None,
		acquisition_method="synthetic test fixture", source_type="public_domain",
		modification_restrictions="Unresolved", redistribution_restrictions="Unresolved",
		attribution_requirements="Unresolved", date_acquired="2026-01-01", category="general_language")
	assert registry.all_documents() == []
	assert source_id


def test_unresolved_public_domain_metadata_is_not_an_automatic_training_veto(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(
		registry, dataset_name="Synthetic public-domain fixture",
		license_name="CC0 1.0 Universal",
		license_identifier="CC0-1.0",
		license_url="https://creativecommons.org/publicdomain/zero/1.0/",
		source_type="public_domain",
		commercial_permission=True,
		public_domain_jurisdiction="Synthetic jurisdiction",
		public_domain_verification="Test-only jurisdiction verification record",
	)
	document_path = tmp_path / "public-domain-fixture.txt"
	document_path.write_text("Synthetic public-domain status test document.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	evidence = tmp_path / "evidence.txt"
	evidence.write_text("Demonstration only.", encoding="utf-8")
	details = approved_review_details()
	details["public_domain_verified"] = True
	details["public_domain_verification_notes"] = "Synthetic jurisdiction-specific review evidence."
	registry.review_document(
		document_id, status="approved", reviewer="test", reviewed_at="2026-01-02",
		evidence_ref=str(evidence), evidence_sha256=hashlib.sha256(evidence.read_bytes()).hexdigest(),
		details=details)
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "PENDING_COMPLIANCE_REVIEW"
	record_three_authority_approvals(registry, source_id, [document_id])
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "APPROVED_FOR_TRAINING"


def _founder_assessment(allowed_uses=None, blocking_issues=None):
	return {
		"allowed_uses": allowed_uses or ["tokenizer_fitting"],
		"assessment_summary": "Rights and technical evidence reviewed; approval is limited to the listed use.",
		"assessment_prepared_by": "Copilot",
		"decision_rationale": "Founder reviewed the documented evidence and approves this limited internal use.",
		"evidence_reviewed": ["license.txt", "dataset-card.md", "technical-review.json"],
		"risk_assessment": {
			"legal": "Commercial AI training permission is documented for this fixture.",
			"privacy": "No personal or sensitive material in the synthetic fixture.",
			"clinical": "Not clinical content.",
			"technical": "Source hashes and extraction have been checked.",
			"quality": "The text passes the applicable quality checks.",
			"unresolved_issues": [],
			"blocking_issues": blocking_issues or [],
		},
	}


def test_legacy_founder_decision_is_historical_and_does_not_authorize_training(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "founder-approved.txt"
	document_path.write_text("Synthetic founder workflow fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	unselected_path = tmp_path / "founder-unselected.txt"
	unselected_path.write_text("This document is outside the explicit decision scope.", encoding="utf-8")
	unselected_id = registry.register_document(source_id, unselected_path)
	evidence = tmp_path / "founder-evidence.txt"
	evidence.write_text("Synthetic evidence record.", encoding="utf-8")
	evidence_hash = hashlib.sha256(evidence.read_bytes()).hexdigest()

	details = _founder_assessment()
	details["risk_assessment"]["unresolved_issues"] = [{
		"issue": "Foundation-model pretraining permission is not established.",
		"applies_to_uses": ["foundation_model_pretraining", "supervised_finetuning"],
		"required_action": "Obtain explicit permission before authorizing those uses.",
	}]
	decision_id = registry.review_dataset(
		source_id, [document_id], status="approved", decision_maker="Project Owner",
		decided_at="2026-01-02", evidence_ref=str(evidence), evidence_sha256=evidence_hash,
		details=details,
	)
	assert registry.get_document(document_id)["approval_status"] == "approved"
	assert registry.get_document(unselected_id)["approval_status"] == "pending"
	assert _check_approval(
		registry.get_document(document_id), purpose="tokenizer_fitting"
	) == "approval_status_PENDING_COMPLIANCE_REVIEW"
	assert _check_approval(
		registry.get_document(document_id), purpose="foundation_model_pretraining"
	) == "approval_status_PENDING_COMPLIANCE_REVIEW"
	assert registry.approved_documents(purpose="tokenizer_fitting") == []
	assert registry.approved_documents(purpose="supervised_finetuning") == []
	history = registry.dataset_decision_history(source_id)
	assert len(history) == 1
	assert history[0]["decision_id"] == decision_id
	assert history[0]["decision_maker"] == "Project Owner"
	assert history[0]["decision_role"] == "Founder and Project Owner"
	assert history[0]["document_ids"] == [document_id]
	assert history[0]["details"]["does_not_grant_third_party_rights"] is True


def test_legacy_restriction_and_revocation_do_not_change_authority_status(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "restricted.txt"
	document_path.write_text("Synthetic restricted workflow fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	evidence = tmp_path / "evidence.txt"
	evidence.write_text("Synthetic evidence.", encoding="utf-8")
	evidence_hash = hashlib.sha256(evidence.read_bytes()).hexdigest()

	registry.review_dataset(
		source_id, [document_id], status="restricted", decision_maker="Project Owner",
		decided_at="2026-01-02", evidence_ref=str(evidence), evidence_sha256=evidence_hash,
		details=_founder_assessment(["tokenizer_fitting"]),
	)
	assert registry.get_document(document_id)["approval_status"] == "restricted"
	assert _check_approval(
		registry.get_document(document_id), purpose="tokenizer_fitting"
	) == "approval_status_PENDING_COMPLIANCE_REVIEW"
	assert registry.approved_documents(purpose="tokenizer_fitting") == []
	assert registry.approved_documents(purpose="foundation_model_pretraining") == []

	registry.review_dataset(
		source_id, [document_id], status="pending", decision_maker="Project Owner",
		decided_at="2026-01-03", evidence_ref=str(evidence), evidence_sha256=evidence_hash,
		details={
			"decision_rationale": "Revoked pending new rights evidence.",
			"assessment_summary": "Commercial reuse scope needs reassessment.",
			"assessment_prepared_by": "Copilot",
			"evidence_reviewed": ["Prior assessment"],
			"risk_assessment": {
				"legal": "New rights evidence is required.",
				"privacy": "Not reassessed.",
				"clinical": "Not reassessed.",
				"technical": "Existing technical evidence retained.",
				"quality": "Not reassessed.",
				"unresolved_issues": [{
					"issue": "Commercial reuse scope requires reassessment.",
					"applies_to_uses": ["tokenizer_fitting"],
					"required_action": "Obtain adequate commercial reuse evidence.",
				}],
				"blocking_issues": [],
			},
		},
	)
	assert registry.get_document(document_id)["approval_status"] == "pending"
	assert registry.approved_documents(purpose="tokenizer_fitting") == []
	assert [item["status"] for item in registry.dataset_decision_history(source_id)] == [
		"restricted", "pending",
	]
	assert registry.dataset_decision_history(source_id)[0]["details"]["decision_id"] != (
		registry.dataset_decision_history(source_id)[1]["details"]["decision_id"])


def test_actual_restriction_and_non_authority_identity_are_enforced(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = registry.register_source(
		dataset_name="Restricted synthetic source", original_source="Synthetic fixture",
		publisher="Test", license_name="Terms explicitly prohibit AI training", license_version="1",
		commercial_ml_training_permission=False, ai_training_permission=False,
		acquisition_method="synthetic test fixture", source_type="other_approved",
		modification_restrictions="No AI training", redistribution_restrictions="Test",
		attribution_requirements="Test", date_acquired="2026-01-01", category="general_language",
	)
	document_path = tmp_path / "blocked.txt"
	document_path.write_text("Synthetic restriction fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	record_three_authority_approvals(registry, source_id, [document_id])
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "RESTRICTED_BY_LAW_OR_LICENCE"
	with pytest.raises(ValueError, match="authority_role must be one of"):
		registry.record_authority_decision(
			source_id, [document_id], purpose="tokenizer_fitting",
			authority_role="Copilot", decision="APPROVED_FOR_TRAINING",
			identity="Copilot", decided_at="2026-01-03", rationale="Not an authority.",
		)


def test_authority_decisions_require_a_trusted_identity_verifier(tmp_path):
	registry = _DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")

	with pytest.raises(PermissionError, match="trusted identity verifier"):
		registry.record_authority_decision(
			"source",
			["document"],
			purpose="tokenizer_fitting",
			authority_role="Data Compliance Officer",
			decision="APPROVED_FOR_TRAINING",
			identity="unverified caller",
			decided_at="2026-01-03",
			rationale="A caller-supplied name is not identity proof.",
		)


def test_authority_decisions_reject_unverified_or_wrong_role_identity(tmp_path):
	registry = _DatasetRegistry(
		tmp_path / "registry.sqlite",
		tenant_id="local",
		authority_identity_verifier=lambda _identity, _role: False,
	)

	with pytest.raises(PermissionError, match="not authorized"):
		registry.record_authority_decision(
			"source",
			["document"],
			purpose="tokenizer_fitting",
			authority_role="Data Compliance Officer",
			decision="APPROVED_FOR_TRAINING",
			identity="forged identity",
			decided_at="2026-01-03",
			rationale="A valid authority role must be verified by the identity adapter.",
		)


def test_noncommercial_training_can_be_conditionally_approved_without_commercial_deployment(
	tmp_path, monkeypatch,
):
	monkeypatch.setenv("PAMHA_TEST_SET_KEY", base64.urlsafe_b64encode(b"k" * 32).decode("ascii"))
	monkeypatch.setenv("PAMHA_TEST_SET_KEY_ID", "noncommercial-training-test")
	monkeypatch.setenv("PAMHA_DATASET_MANIFEST_KEY", base64.urlsafe_b64encode(b"m" * 32).decode("ascii"))
	monkeypatch.setenv("PAMHA_DATASET_MANIFEST_KEY_ID", "noncommercial-manifest-test")
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(
		registry, dataset_name="Noncommercial synthetic source",
		license_name="Creative Commons Attribution-NonCommercial 4.0 International",
		license_identifier="CC-BY-NC-4.0",
		license_url="https://creativecommons.org/licenses/by-nc/4.0/",
		commercial_permission=False,
		attribution_requirements="Test fixture",
	)
	document_ids = []
	for index, text in enumerate((
		"Synthetic noncommercial passage one describes careful reading and clear communication.",
		"Synthetic noncommercial passage two describes thoughtful questions and useful examples.",
		"Synthetic noncommercial passage three describes precise language and respectful discussion.",
	)):
		evidence_path = tmp_path / "noncommercial-evidence.txt"
		evidence_path.write_text("Synthetic test evidence.", encoding="utf-8")
		document_path = tmp_path / f"noncommercial-training-{index}.txt"
		document_path.write_text(text, encoding="utf-8")
		document_id = registry.register_document(source_id, document_path)
		registry.review_document(
			document_id, status="approved", reviewer="synthetic-reviewer",
			reviewed_at="2026-01-02", evidence_ref=str(evidence_path),
			evidence_sha256=hashlib.sha256(evidence_path.read_bytes()).hexdigest(),
			details=approved_review_details(),
		)
		document_ids.append(document_id)
	record_three_authority_approvals(
		registry, source_id, document_ids, purpose="tokenizer_fitting",
		decision="APPROVED_WITH_CONDITIONS",
		conditions=["Non-commercial tokenizer experimentation only."],
	)

	training_status = registry.training_approval_status(
		document_ids[0], purpose="tokenizer_fitting"
	)
	assert training_status["status"] == "APPROVED_WITH_CONDITIONS"
	assert "commercial_ml_training_not_permitted" in training_status["restrictions"]
	assert any("does not authorize commercial use" in item for item in training_status["conditions"])
	assert registry.training_approval_status(
		document_ids[0], purpose="commercial_deployment"
	)["status"] == "RESTRICTED_BY_LAW_OR_LICENCE"
	prepared = prepare_corpus(
		registry.path, tmp_path / "prepared", tenant_id="local",
		dataset_name="noncommercial-conditional-test", min_characters=40, vocab_size=64,
	)
	manifest = verify_prepared_dataset(prepared)
	assert manifest["counts"]["accepted_text_documents"] == 3
	assert all(
		item["approval_status"] == "APPROVED_WITH_CONDITIONS"
		for item in manifest["documents"]
	)


def test_three_authorities_can_record_conditional_tokenizer_approval(tmp_path, monkeypatch):
	monkeypatch.setenv("PAMHA_TEST_SET_KEY", base64.urlsafe_b64encode(b"k" * 32).decode("ascii"))
	monkeypatch.setenv("PAMHA_TEST_SET_KEY_ID", "three-authority-workflow-test")
	monkeypatch.setenv("PAMHA_DATASET_MANIFEST_KEY", base64.urlsafe_b64encode(b"m" * 32).decode("ascii"))
	monkeypatch.setenv("PAMHA_DATASET_MANIFEST_KEY_ID", "three-authority-manifest-test")
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	texts = [
		"Synthetic English passage one describes careful reading, clear communication, and everyday learning.",
		"Synthetic English passage two describes thoughtful questions, useful examples, and patient practice.",
		"Synthetic English passage three describes precise language, organized ideas, and respectful discussion.",
	]
	document_ids = []
	evidence_path = tmp_path / "three-authority-evidence.txt"
	evidence_path.write_text("Synthetic test evidence.", encoding="utf-8")
	for index, text in enumerate(texts):
		path = tmp_path / f"source-{index}.txt"
		path.write_text(text, encoding="utf-8")
		document_id = registry.register_document(source_id, path)
		registry.review_document(
			document_id, status="approved", reviewer="synthetic-reviewer",
			reviewed_at="2026-01-02", evidence_ref=str(evidence_path),
			evidence_sha256=hashlib.sha256(evidence_path.read_bytes()).hexdigest(),
			details=approved_review_details(),
		)
		document_ids.append(document_id)
	record_three_authority_approvals(
		registry, source_id, document_ids, decision="APPROVED_WITH_CONDITIONS",
		conditions=["Synthetic test condition: tokenizer experimentation only."],
	)
	prepared = prepare_corpus(
		registry.path, tmp_path / "prepared", tenant_id="local",
		dataset_name="three-authority-conditional-test", min_characters=40, vocab_size=64,
	)
	manifest = verify_prepared_dataset(prepared)
	assert manifest["counts"]["accepted_text_documents"] == 3
	assert all(item["approval_status"] == "APPROVED_WITH_CONDITIONS" for item in manifest["documents"])
	assert all(
		len(item["authority_approvals"]) == 3
		for item in manifest["documents"]
	)
	assert all(
		"Synthetic test condition: tokenizer experimentation only."
		in item["approval_conditions"]
		for item in manifest["documents"]
	)


def test_authority_approval_is_bound_to_registered_document_hash(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "source.txt"
	document_path.write_text(
		"Synthetic document content bound to three independent authority decisions.",
		encoding="utf-8",
	)
	document_id = registry.register_document(source_id, document_path)
	evidence_path = tmp_path / "review.txt"
	evidence_path.write_text("Synthetic review evidence.", encoding="utf-8")
	registry.review_document(
		document_id,
		status="approved",
		reviewer="synthetic-reviewer",
		reviewed_at="2026-01-02",
		evidence_ref=str(evidence_path),
		evidence_sha256=hashlib.sha256(evidence_path.read_bytes()).hexdigest(),
		details=approved_review_details(),
	)
	record_three_authority_approvals(registry, source_id, [document_id])
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "APPROVED_FOR_TRAINING"

	with sqlite3.connect(registry.path) as connection:
		connection.execute(
			"UPDATE documents SET document_sha256 = ? WHERE document_id = ?",
			("f" * 64, document_id),
		)
	record_three_authority_approvals(
		registry, source_id, [document_id],
	)
	with sqlite3.connect(registry.path) as connection:
		connection.execute(
			"UPDATE documents SET document_sha256 = ? WHERE document_id = ?",
			(registry.sha256_file(document_path), document_id),
		)

	status = registry.training_approval_status(
		document_id, purpose="tokenizer_fitting")
	assert status["status"] == "PENDING_COMPLIANCE_REVIEW"
	assert set(status["missing_authority_roles"]) == set(AUTHORITY_ROLES)


def test_three_authorities_require_distinct_verified_subjects(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "source.txt"
	document_path.write_text(
		"Synthetic document content for authority-separation testing.",
		encoding="utf-8",
	)
	document_id = registry.register_document(source_id, document_path)
	evidence_path = tmp_path / "review.txt"
	evidence_path.write_text("Synthetic review evidence.", encoding="utf-8")
	registry.review_document(
		document_id,
		status="approved",
		reviewer="synthetic-reviewer",
		reviewed_at="2026-01-02",
		evidence_ref=str(evidence_path),
		evidence_sha256=hashlib.sha256(evidence_path.read_bytes()).hexdigest(),
		details=approved_review_details(),
	)
	for role in AUTHORITY_ROLES:
		registry.record_authority_decision(
			source_id,
			[document_id],
			purpose="tokenizer_fitting",
			authority_role=role,
			decision="APPROVED_FOR_TRAINING",
			identity="Synthetic reviewer",
			decided_at="2026-01-03",
			rationale=f"Synthetic test decision by {role}.",
		)

	status = registry.training_approval_status(
		document_id, purpose="tokenizer_fitting")
	assert status["status"] == "PENDING_COMPLIANCE_REVIEW"
	assert set(status["missing_authority_roles"]) == set(AUTHORITY_ROLES)


def test_internal_research_approval_is_separate_from_commercial_training(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(
		registry, dataset_name="Noncommercial synthetic source",
		license_name="Creative Commons Attribution-NonCommercial 4.0 International",
		license_identifier="CC-BY-NC-4.0",
		license_url="https://creativecommons.org/licenses/by-nc/4.0/",
		commercial_permission=False,
		attribution_requirements="Test fixture",
	)
	document_path = tmp_path / "noncommercial.txt"
	document_path.write_text("Synthetic internal research fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	with pytest.raises(ValueError, match="human-only scope"):
		registry.record_authority_decision(
			source_id, [document_id], purpose="internal_research",
			authority_role="Data Compliance Officer", decision="APPROVED_FOR_TRAINING",
			identity="Synthetic compliance reviewer", decided_at="2026-01-03",
			rationale="Synthetic test decision.",
		)
	record_three_authority_approvals(
		registry, source_id, [document_id], purpose="internal_research",
		decision="APPROVED_WITH_CONDITIONS",
		conditions=["Internal analysis only; no model training or commercial use."],
	)

	assert registry.training_approval_status(
		document_id, purpose="internal_research"
	)["status"] == "APPROVED_WITH_CONDITIONS"
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting"
	)["status"] == "PENDING_COMPLIANCE_REVIEW"


def test_dataset_decision_rejects_documents_from_another_source(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	first_source = register_source(registry)
	second_source = register_source(registry)
	document_path = tmp_path / "wrong-source.txt"
	document_path.write_text("Synthetic source binding fixture.", encoding="utf-8")
	document_id = registry.register_document(first_source, document_path)
	evidence = tmp_path / "evidence.txt"
	evidence.write_text("Synthetic evidence.", encoding="utf-8")
	with pytest.raises(ValueError, match="must belong to this source"):
		registry.review_dataset(
			second_source, [document_id], status="rejected", decision_maker="Project Owner",
			decided_at="2026-01-02", evidence_ref=str(evidence),
			evidence_sha256=hashlib.sha256(evidence.read_bytes()).hexdigest(),
			details={
				"decision_rationale": "Rejected.",
				"assessment_summary": "Rights evidence is not sufficient for the proposed use.",
				"assessment_prepared_by": "Copilot",
				"evidence_reviewed": ["Source identity record"],
				"risk_assessment": {
					"legal": "Rejected.",
					"privacy": "Not reviewed.",
					"clinical": "Not reviewed.",
					"technical": "Not reviewed.",
					"quality": "Not reviewed.",
					"unresolved_issues": [],
					"blocking_issues": [],
				},
			},
		)


def test_registry_migrates_existing_source_rows_without_granting_new_permission(tmp_path):
	path = tmp_path / "legacy-registry.sqlite"
	with sqlite3.connect(path) as connection:
		connection.execute("""CREATE TABLE sources (
			tenant_id TEXT NOT NULL, source_id TEXT PRIMARY KEY, dataset_name TEXT NOT NULL,
			original_source TEXT NOT NULL, publisher TEXT NOT NULL, source_url TEXT NOT NULL DEFAULT '',
			author_rightsholder TEXT NOT NULL DEFAULT 'unknown', license_name TEXT NOT NULL,
			license_version TEXT NOT NULL, commercial_ml_training_permission INTEGER,
			modification_restrictions TEXT NOT NULL, redistribution_restrictions TEXT NOT NULL,
			attribution_requirements TEXT NOT NULL, date_acquired TEXT NOT NULL, category TEXT NOT NULL,
			health_content_review_status TEXT NOT NULL DEFAULT 'not_applicable', registered_at TEXT NOT NULL
		)""")
		connection.execute("""INSERT INTO sources VALUES (
			'local', 'legacy-source', 'Legacy fixture', 'Synthetic legacy source', 'Test publisher',
			'', 'unknown', 'Test-only', '1', 1, 'Test', 'Test', 'Test', '2026-01-01',
			'general_language', 'not_applicable', '2026-01-01T00:00:00+00:00'
		)""")

	registry = DatasetRegistry(path, tenant_id="local")
	with registry._connect() as connection:
		row = connection.execute(
			"""SELECT ai_training_permission, acquisition_method, source_type,
			license_identifier, license_verification_status, license_review_id
			FROM sources WHERE source_id = ?""",
			("legacy-source",)).fetchone()
	assert tuple(row) == (None, "unknown", "other_approved", "", "unverified", "")


def test_pending_document_is_not_exported_to_training_corpus(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "pending.txt"
	document_path.write_text(("Synthetic pending text. " * 20), encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	output = tmp_path / "prepared"
	with pytest.raises(ValueError, match="At least three source documents"):
		prepare_corpus(registry.path, output, tenant_id="local", dataset_name="synthetic-test", min_characters=20)
	assert not list(output.rglob("train.jsonl"))
	assert registry.get_document(document_id)["approval_status"] == "pending"
	assert registry.get_document(document_id)["processing_status"] == "rejected"
	reports = list(output.rglob("quality_report.json"))
	assert len(reports) == 1
	report = json.loads(reports[0].read_text(encoding="utf-8"))
	assert report["status"] == "failed"
	assert report["documents"][0]["reason"] == "approval_status_PENDING_COMPLIANCE_REVIEW"
	dispositions = registry.document_disposition_history(run_id=report["run_id"])
	assert len(dispositions) == 1
	assert dispositions[0]["document_id"] == document_id
	assert dispositions[0]["status"] == "rejected"
	assert dispositions[0]["reason"] == "approval_status_PENDING_COMPLIANCE_REVIEW"


def test_registry_isolates_tenants(tmp_path):
	registry_path = tmp_path / "shared-registry.sqlite"
	first_tenant = DatasetRegistry(registry_path, tenant_id="platform-one")
	second_tenant = DatasetRegistry(registry_path, tenant_id="platform-two")
	source_id = register_source(first_tenant)
	document_path = tmp_path / "tenant-document.txt"
	document_path.write_text("Tenant-private synthetic fixture.", encoding="utf-8")
	document_id = first_tenant.register_document(source_id, document_path)

	assert first_tenant.get_document(document_id)["tenant_id"] == "platform-one"
	assert second_tenant.get_document(document_id) is None
	assert second_tenant.all_documents() == []
	assert second_tenant.approved_documents() == []
	with pytest.raises(ValueError, match="Unknown source_id"):
		second_tenant.register_document(source_id, document_path)
	with pytest.raises(ValueError, match="Unknown document_id"):
		second_tenant.record_processing(document_id, "run", "rejected")


def test_dataset_classes_separate_training_purposes(tmp_path):
	assert DATASET_CLASS_PURPOSES == {
		"general_language_pretraining": (
			"tokenizer_fitting", "foundation_model_pretraining", "domain_adaptive_pretraining",
		),
		"psychology_academic_research": (
			"tokenizer_fitting", "foundation_model_pretraining", "domain_adaptive_pretraining",
		),
		"mental_health_education": (
			"tokenizer_fitting", "foundation_model_pretraining", "domain_adaptive_pretraining",
		),
		"clinical_guidance_reference": (
			"tokenizer_fitting", "foundation_model_pretraining", "domain_adaptive_pretraining",
		),
		"governed_conversational_data": ("supervised_finetuning",),
		"synthetic_training_examples": ("supervised_finetuning",),
		"human_reviewed_instruction": ("supervised_finetuning", "preference_alignment"),
		"evaluation_only": ("model_evaluation",),
		"synthetic_tokenizer_corpus": ("tokenizer_fitting",),
		"unclassified": (),
	}
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry, dataset_class="evaluation_only")
	document_path = tmp_path / "evaluation-only.txt"
	document_path.write_text("Evaluation fixture only.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	record_three_authority_approvals(registry, source_id, [document_id])

	approval = registry.training_approval_status(
		document_id, purpose="tokenizer_fitting")
	assert approval["status"] == "PENDING_COMPLIANCE_REVIEW"
	assert "dataset_class_ineligible_for_purpose" in approval["restrictions"]


def test_preference_alignment_requires_human_reviewed_instruction_approval(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry, dataset_class="human_reviewed_instruction")
	document_path = tmp_path / "reviewed-instruction.txt"
	document_path.write_text("Synthetic reviewed instruction fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	evidence_path = tmp_path / "preference-review.txt"
	evidence_path.write_text("Synthetic review evidence only.", encoding="utf-8")
	registry.review_document(
		document_id,
		status="approved",
		reviewer="synthetic-reviewer",
		reviewed_at="2026-01-02",
		evidence_ref=str(evidence_path),
		evidence_sha256=hashlib.sha256(evidence_path.read_bytes()).hexdigest(),
		details=approved_review_details(),
	)
	record_three_authority_approvals(
		registry, source_id, [document_id], purpose="preference_alignment",
	)
	approval = registry.training_approval_status(
		document_id, purpose="preference_alignment",
	)
	assert approval["status"] == "APPROVED_FOR_TRAINING"
	assert approval["restrictions"] == []


def test_evaluation_only_documents_use_distinct_evaluation_approval(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry, dataset_class="evaluation_only")
	document_path = tmp_path / "evaluation-only.txt"
	document_path.write_text("Synthetic evaluation-only fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)

	with pytest.raises(ValueError, match="must use APPROVED_FOR_EVALUATION"):
		registry.record_authority_decision(
			source_id, [document_id], purpose="model_evaluation",
			authority_role="Data Compliance Officer", decision="APPROVED_FOR_TRAINING",
			identity="Synthetic reviewer", decided_at="2026-01-03",
			rationale="Wrong-purpose approval fixture.",
		)
	record_three_authority_approvals(
		registry,
		source_id,
		[document_id],
		purpose="model_evaluation",
		decision="APPROVED_FOR_EVALUATION",
	)

	assert registry.training_approval_status(
		document_id, purpose="model_evaluation"
	)["status"] == "APPROVED_FOR_EVALUATION"
	assert registry.approved_documents(purpose="model_evaluation")[0]["document_id"] == document_id
	assert registry.approved_documents(purpose="tokenizer_fitting") == []


def test_source_quality_assessment_is_validated_historical_and_binds_approval(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "quality-fixture.txt"
	document_path.write_text("Synthetic source quality fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	record_three_authority_approvals(registry, source_id, [document_id])
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting")["status"] == "APPROVED_FOR_TRAINING"

	dimensions = {
		"provenance": 5,
		"content_quality": 5,
		"representativeness": 5,
		"contamination": 5,
		"safety": 5,
	}
	with pytest.raises(ValueError, match="integer from 0 to 5"):
		registry.record_source_quality_assessment(
			source_id,
			dimensions=dimensions | {"safety": 6},
			reviewer="test reviewer",
			assessed_at="2026-01-04",
			rationale="Invalid score fixture.",
		)
	review_id = registry.record_source_quality_assessment(
		source_id,
		dimensions=dimensions,
		reviewer="test reviewer",
		assessed_at="2026-01-04",
		rationale="Reassessment invalidates decisions bound to the prior review.",
	)
	assert registry.source_quality_history(source_id)[-1]["quality_review_id"] == review_id
	assert registry.get_document(document_id)["source_quality_score"] == 100
	assert registry.training_approval_status(
		document_id, purpose="tokenizer_fitting")["status"] == "PENDING_COMPLIANCE_REVIEW"


def test_clinical_dataset_requires_health_content_review(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(
		registry,
		dataset_class="clinical_guidance_reference",
		health_content_review_status="pending",
	)
	document_path = tmp_path / "clinical-fixture.txt"
	document_path.write_text("Synthetic clinical reference fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	record_three_authority_approvals(registry, source_id, [document_id])

	approval = registry.training_approval_status(
		document_id, purpose="tokenizer_fitting")
	assert approval["status"] == "PENDING_COMPLIANCE_REVIEW"
	assert "clinical_content_review_required" in approval["restrictions"]


def test_document_disposition_history_is_reason_coded_and_persistent(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry)
	document_path = tmp_path / "disposition-fixture.txt"
	document_path.write_text("Synthetic exclusion fixture.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	digest = hashlib.sha256(document_path.read_bytes()).hexdigest()

	disposition_id = registry.record_document_disposition(
		document_id,
		item_id="synthetic-item-1",
		run_id="synthetic-run-1",
		status="quarantined",
		reason="sensitive_content_requires_review",
		source_file_sha256=digest,
	)
	history = registry.document_disposition_history(document_id, run_id="synthetic-run-1")
	assert len(history) == 1
	assert history[0]["disposition_id"] == disposition_id
	assert history[0]["reason"] == "sensitive_content_requires_review"
	assert "text" not in history[0]
	with pytest.raises(ValueError, match="Disposition already recorded"):
		registry.record_document_disposition(
			document_id,
			item_id="synthetic-item-1",
			run_id="synthetic-run-1",
			status="accepted",
			reason="duplicate fixture",
		)


def test_split_groups_are_reproducible_and_disjoint():
	groups = [f"source-{index}" for index in range(20)]
	first = split_document_groups(groups, 0.1, 0.1, seed=17)
	second = split_document_groups(groups, 0.1, 0.1, seed=17)
	assert first == second
	assert set(first.values()) == {"train", "validation", "test"}
