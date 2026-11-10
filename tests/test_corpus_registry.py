import hashlib
import json
import sqlite3

import pytest

from pamha_core.data import DatasetRegistry, prepare_corpus, split_document_groups


def register_source(registry: DatasetRegistry, *, commercial_permission=True) -> str:
	return registry.register_source(
		dataset_name="Synthetic demonstration source", original_source="Synthetic test fixture",
		publisher="Test publisher", license_name="Test-only permission",
		license_version="1", commercial_ml_training_permission=commercial_permission,
		ai_training_permission=True, acquisition_method="synthetic test fixture",
		source_type="other_approved",
		modification_restrictions="Test only", redistribution_restrictions="Test only",
		attribution_requirements="Test attribution", date_acquired="2026-01-01",
		category="general_language")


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
	}


def test_document_requires_explicit_review_evidence(tmp_path):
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
	assert len(registry.approved_documents()) == 1
	with registry._connect() as connection:
		assert connection.execute("SELECT COUNT(*) FROM approval_history").fetchone()[0] == 1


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


def test_approval_rejected_when_source_lacks_commercial_permission(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = register_source(registry, commercial_permission=None)
	document_path = tmp_path / "fixture.txt"
	document_path.write_text("Synthetic source content that cannot be approved.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	evidence = tmp_path / "evidence.txt"
	evidence.write_text("Demonstration only.", encoding="utf-8")
	with pytest.raises(ValueError, match="explicit commercial ML-training permission"):
		registry.review_document(document_id, status="approved", reviewer="test", reviewed_at="2026-01-02",
							 evidence_ref=str(evidence), evidence_sha256=hashlib.sha256(evidence.read_bytes()).hexdigest(),
							 details=approved_review_details())


def test_approval_requires_explicit_ai_training_permission(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = registry.register_source(
		dataset_name="Synthetic source", original_source="Synthetic fixture", publisher="Test",
		license_name="Test-only permission", license_version="1",
		commercial_ml_training_permission=True, ai_training_permission=None,
		acquisition_method="synthetic test fixture", source_type="other_approved",
		modification_restrictions="Test only", redistribution_restrictions="Test only",
		attribution_requirements="Test attribution", date_acquired="2026-01-01",
		category="general_language")
	document_path = tmp_path / "fixture.txt"
	document_path.write_text("Synthetic source content that cannot be approved.", encoding="utf-8")
	document_id = registry.register_document(source_id, document_path)
	evidence = tmp_path / "evidence.txt"
	evidence.write_text("Demonstration only.", encoding="utf-8")
	with pytest.raises(ValueError, match="explicit AI-training permission"):
		registry.review_document(document_id, status="approved", reviewer="test", reviewed_at="2026-01-02",
							 evidence_ref=str(evidence), evidence_sha256=hashlib.sha256(
								 evidence.read_bytes()).hexdigest(),
							 details=approved_review_details())


def test_public_domain_source_requires_jurisdiction_verification(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	with pytest.raises(ValueError, match="jurisdiction-specific verification"):
		registry.register_source(
			dataset_name="Synthetic public-domain fixture", original_source="Synthetic fixture",
			publisher="Test", license_name="Public domain", license_version="1",
			commercial_ml_training_permission=True, ai_training_permission=True,
			acquisition_method="synthetic test fixture", source_type="public_domain",
			modification_restrictions="None", redistribution_restrictions="None",
			attribution_requirements="None", date_acquired="2026-01-01", category="general_language")


def test_public_domain_approval_requires_jurisdiction_specific_review(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="local")
	source_id = registry.register_source(
		dataset_name="Synthetic public-domain fixture", original_source="Synthetic fixture",
		publisher="Test", license_name="Public domain", license_version="1",
		commercial_ml_training_permission=True, ai_training_permission=True,
		acquisition_method="synthetic test fixture", source_type="public_domain",
		public_domain_jurisdiction="Synthetic jurisdiction",
		public_domain_verification="Test-only jurisdiction verification record",
		modification_restrictions="None", redistribution_restrictions="None",
		attribution_requirements="None", date_acquired="2026-01-01", category="general_language")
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
	assert registry.get_document(document_id)["approval_status"] == "approved"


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
			"SELECT ai_training_permission, acquisition_method, source_type FROM sources WHERE source_id = ?",
			("legacy-source",)).fetchone()
	assert tuple(row) == (None, "unknown", "other_approved")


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
	assert report["documents"][0]["reason"] == "approval_status_pending"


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


def test_split_groups_are_reproducible_and_disjoint():
	groups = [f"source-{index}" for index in range(20)]
	first = split_document_groups(groups, 0.1, 0.1, seed=17)
	second = split_document_groups(groups, 0.1, 0.1, seed=17)
	assert first == second
	assert set(first.values()) == {"train", "validation", "test"}
