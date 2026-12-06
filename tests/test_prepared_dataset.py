import base64
import hashlib
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from jsonschema import validate
from privacy_fixtures import (
	SyntheticDatasetRegistry,
	register_synthetic_privacy_activity,
)

from pamha_core.data import load_prepared_split
from pamha_core.data.cleaning import document_digest
from pamha_core.data.preparation import (
	_load_test_split_records,
	_sign_dataset_manifest,
	verify_prepared_approvals,
	verify_prepared_dataset,
)

DatasetRegistry = SyntheticDatasetRegistry

LEGAL_CHECKS = {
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
}
SOURCE_METADATA = {
	"dataset_name": "Synthetic approval test source",
	"original_source": "Generated synthetic fixture",
	"publisher": "PAMHA test suite",
	"source_url": "https://example.test/synthetic-dataset",
	"license_name": "Apache License 2.0",
	"license_version": "2.0",
	"license_url": "https://www.apache.org/licenses/LICENSE-2.0.txt",
	"license_identifier": "Apache-2.0",
	"license_text_path": "",
	"license_text_sha256": "",
	"commercial_ml_training_permission": True,
	"ai_training_permission": True,
	"acquisition_method": "generated_in_test",
	"source_type": "other_approved",
	"modification_restrictions": "Test only",
	"redistribution_restrictions": "Test only",
	"attribution_requirements": "Test fixture",
	"date_acquired": "2026-01-01",
	"category": "general_language",
	"dataset_class": "general_language_pretraining",
}


def _sha256(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


@pytest.fixture(autouse=True)
def _set_manifest_signing_key(monkeypatch):
	monkeypatch.setenv("PAMHA_DATASET_MANIFEST_KEY", base64.urlsafe_b64encode(b"m" * 32).decode("ascii"))
	monkeypatch.setenv("PAMHA_DATASET_MANIFEST_KEY_ID", "synthetic-manifest-test-v1")


def _resign_manifest(manifest):
	manifest.pop("integrity_signature", None)
	manifest.pop("manifest_sha256", None)
	manifest["manifest_sha256"] = _sha256(json.dumps(
		manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
	manifest["integrity_signature"] = _sign_dataset_manifest(manifest)


def create_fixture_dataset(root, approval_status="APPROVED_FOR_TRAINING"):
	root.mkdir()
	registry_path = root.parent / "registry.sqlite"
	registry = DatasetRegistry(registry_path, tenant_id="synthetic-prepared-test")
	privacy_activity_id = register_synthetic_privacy_activity(registry)
	source_metadata = SOURCE_METADATA | {
		"privacy_activity_id": privacy_activity_id,
		"commercial_use_permission": True,
		"modification_permission": True,
		"redistribution_permission": True,
	}
	source_id = registry.register_source(**source_metadata)
	registry.record_license_review(
		source_id, status="verified", reviewer="synthetic-test-reviewer",
		reviewed_at="2026-01-02", rationale="Synthetic unit-test licensing fixture.",
		evidence_ref=source_metadata["license_url"],
	)
	registry.record_source_quality_assessment(
		source_id,
		dimensions={dimension: 4 for dimension in (
			"provenance", "content_quality", "representativeness", "contamination", "safety")},
		reviewer="synthetic-test-reviewer", assessed_at="2026-01-02",
		rationale="Synthetic unit-test source-quality assessment.",
	)
	evidence_path = root.parent / "review-evidence.txt"
	evidence_path.write_text("Synthetic test evidence; not a legal clearance.", encoding="utf-8")
	evidence_hash = _sha256(evidence_path.read_bytes())
	documents = []
	texts = [
		"Synthetic approved demonstration text for train integrity verification.",
		"Synthetic approved demonstration text for validation integrity verification.",
		"Synthetic approved demonstration text for test integrity verification.",
	]
	split_group_assignments = {}
	source_document_ids = []
	file_hashes = {}
	run_id = "synthetic-preparation-run"
	disposition_snapshot = []
	for split, text in zip(("train", "validation", "test"), texts):
		raw_path = root.parent / f"{split}-source.txt"
		raw_path.write_text(text, encoding="utf-8")
		source_document_id = registry.register_document(source_id, raw_path)
		registry.review_document(
			source_document_id,
			status="approved",
			reviewer="synthetic-test-reviewer",
			reviewed_at="2026-01-02",
			evidence_ref=str(evidence_path),
			evidence_sha256=evidence_hash,
			details=LEGAL_CHECKS | {
				"review_notes": "Synthetic test only.",
				"governance_assessment": {
					"provenance": "verified",
					"license_and_permitted_use": "reviewed",
					"privacy": "reviewed",
					"deidentification": "assessed",
					"poisoning": "reviewed",
					"access_control": "restricted",
					"notes": "Synthetic fixture governance assessment only.",
				},
			},
		)
		for role in (
			"Data Compliance Officer",
			"Approved Mental Health Professional",
			"Chief Executive Officer",
		):
			registry.record_authority_decision(
				source_id, [source_document_id], purpose="tokenizer_fitting",
				authority_role=role, decision="APPROVED_FOR_TRAINING",
				identity=f"Synthetic {role}", decided_at="2026-01-03",
				rationale=f"Synthetic test decision by {role}.",
			)
		source_document_ids.append(source_document_id)
		split_group_assignments[source_document_id] = split
		registered = registry.get_document(source_document_id)
		approval = registry.training_approval_status(
			source_document_id, purpose="tokenizer_fitting")
		documents.append({
			"document_id": source_document_id,
			"source_document_id": source_document_id,
			"split_group_id": source_document_id,
			"source_id": source_id,
			"source_file_sha256": registered["document_sha256"],
			"status": "accepted",
			"reason": "synthetic fixture",
			"assigned_split": split,
			"approval_status": approval_status,
			"authority_approvals": approval["authority_decisions"],
			"approval_conditions": approval["conditions"],
			"approval_restrictions": approval["restrictions"],
			"license_name": registered["license_name"],
			"license_version": registered["license_version"],
			"license_identifier": registered["license_identifier"],
			"license_url": registered["license_url"],
			"license_text_path": registered["license_text_path"],
			"license_text_sha256": registered["license_text_sha256"],
			"license_verification_status": registered["license_verification_status"],
			"license_review_id": registered["license_review_id"],
			"dataset_class": registered["dataset_class"],
			"source_quality_score": registered["source_quality_score"],
			"source_quality_review_id": registered["source_quality_review_id"],
			"commercial_use_permission": registered["commercial_use_permission"],
			"modification_permission": registered["modification_permission"],
			"redistribution_permission": registered["redistribution_permission"],
			"commercial_ml_training_permission": registered["commercial_ml_training_permission"],
			"ai_training_permission": registered["ai_training_permission"],
		})
		disposition_id = registry.record_document_disposition(
			source_document_id,
			item_id=source_document_id,
			run_id=run_id,
			status="accepted",
			reason="synthetic fixture",
			source_file_sha256=registered["document_sha256"],
		)
		documents[-1]["disposition_id"] = disposition_id
		disposition_snapshot.append({
			"disposition_id": disposition_id,
			"document_id": source_document_id,
			"item_id": source_document_id,
			"status": "accepted",
			"reason": "synthetic fixture",
			"source_file_sha256": registered["document_sha256"],
			"processed_sha256": "",
		})
		record = {
			"document_id": f"{source_document_id}:1",
			"source_document_id": source_document_id,
			"split_group_id": source_document_id,
			"assigned_split": split,
			"source_id": source_id,
			"text": text, "processed_sha256": document_digest(text),
			"approval_status": approval_status,
			"authority_approvals": approval["authority_decisions"],
			"source_file_sha256": registered["document_sha256"],
			"license_name": registered["license_name"],
			"license_version": registered["license_version"],
			"license_identifier": registered["license_identifier"],
			"license_url": registered["license_url"],
			"license_text_path": registered["license_text_path"],
			"license_text_sha256": registered["license_text_sha256"],
			"license_verification_status": registered["license_verification_status"],
			"license_review_id": registered["license_review_id"],
			"dataset_class": registered["dataset_class"],
			"source_quality_score": registered["source_quality_score"],
			"source_quality_review_id": registered["source_quality_review_id"],
			"commercial_use_permission": registered["commercial_use_permission"],
			"modification_permission": registered["modification_permission"],
			"redistribution_permission": registered["redistribution_permission"],
			"commercial_ml_training_permission": registered["commercial_ml_training_permission"],
			"ai_training_permission": registered["ai_training_permission"],
		}
		content = (json.dumps(record, sort_keys=True) + "\n").encode("utf-8")
		if split == "test":
			nonce = b"n" * 12
			test_key = b"t" * 32
			aad = b"pamha-prepared-test:v1:" + b"a" * 64
			ciphertext = AESGCM(test_key).encrypt(nonce, content, aad)
			(root / "test.jsonl.enc").write_bytes(ciphertext)
			file_hashes["test.jsonl.enc"] = _sha256(ciphertext)
			test_set_encryption = {
				"algorithm": "AES-256-GCM",
				"key_id": "synthetic-tests-v1",
				"nonce": base64.urlsafe_b64encode(nonce).decode("ascii").rstrip("="),
				"plaintext_sha256": _sha256(content),
				"aad": "pamha-prepared-test:v1",
			}
		else:
			(root / f"{split}.jsonl").write_bytes(content)
			file_hashes[f"{split}.jsonl"] = _sha256(content)
	source_record = {
		key: source_metadata.get(key) for key in (
			"dataset_name", "original_source", "publisher", "license_name", "license_version",
			"source_url",
			"license_identifier", "license_url", "license_text_path", "license_text_sha256",
			"commercial_use_permission", "modification_permission", "redistribution_permission",
			"commercial_ml_training_permission", "ai_training_permission", "acquisition_method",
			"source_type", "modification_restrictions", "redistribution_restrictions",
			"attribution_requirements", "date_acquired", "category", "privacy_activity_id",
			"dataset_class",
		)
	}
	source_record["source_id"] = source_id
	registered_source = registry.get_document(source_document_ids[0])
	source_record["license_verification_status"] = "verified"
	source_record["license_review_id"] = registered_source["license_review_id"]
	source_record["source_quality_score"] = registered_source["source_quality_score"]
	source_record["source_quality_review_id"] = registered_source["source_quality_review_id"]
	tokenizer_dir = root / "tokenizer"
	tokenizer_dir.mkdir()
	tokenizer_json = json.dumps({"type": "sentencepiece", "vocabulary_size": 16, "dataset_version": "v1-synthetic",
		"training_corpus_sha256": file_hashes["train.jsonl"]}).encode("utf-8")
	(tokenizer_dir / "tokenizer.json").write_bytes(tokenizer_json)
	(tokenizer_dir / "tokenizer.model").write_bytes(b"synthetic model placeholder")
	file_hashes["tokenizer/tokenizer.json"] = _sha256(tokenizer_json)
	file_hashes["tokenizer/tokenizer.model"] = _sha256(b"synthetic model placeholder")
	manifest = {
		"schema_version": 10, "tenant_scope": "c" * 32,
		"dataset_name": "synthetic", "dataset_version": "v1-synthetic",
		"dataset_identity": "a" * 64, "status": "complete", "training_eligible": True,
		"source_inventory": [source_record],
		"documents": documents,
		"processing_run_id": run_id,
		"document_dispositions": disposition_snapshot,
		"approval_snapshot": registry.authority_approval_snapshot(
			source_document_ids, purpose="tokenizer_fitting"),
		"split_group_assignments": split_group_assignments,
		"test_set_encryption": test_set_encryption,
		"counts": {"test_records": 1}, "processing_configuration": {}, "versions": {},
		"tokenizer": {"type": "sentencepiece", "vocabulary_size": 16, "dataset_version": "v1-synthetic",
			"training_corpus_sha256": file_hashes["train.jsonl"]},
		"file_sha256": file_hashes,
	}
	manifest["manifest_sha256"] = _sha256(json.dumps(
		manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
	manifest["integrity_signature"] = _sign_dataset_manifest(manifest)
	(root / "dataset_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
	return manifest


def test_prepared_dataset_verifies_checksums_and_splits(tmp_path):
	root = tmp_path / "dataset"
	manifest = create_fixture_dataset(root)
	schema = json.loads((Path(__file__).parents[1] / "configs" / "prepared-dataset.schema.json")
						.read_text(encoding="utf-8"))
	validate(manifest, schema)
	manifest = verify_prepared_dataset(root)
	assert manifest["dataset_version"] == "v1-synthetic"
	validation_content = (root / "validation.jsonl").read_bytes()
	(root / "validation.jsonl").write_text("tampered\n", encoding="utf-8")
	with pytest.raises(ValueError, match="Dataset checksum mismatch: validation.jsonl"):
		verify_prepared_dataset(root)
	(root / "validation.jsonl").write_bytes(validation_content)
	(root / "test.jsonl.enc").write_bytes(b"tampered encrypted test")
	with pytest.raises(ValueError, match="Dataset checksum mismatch: test.jsonl.enc"):
		verify_prepared_dataset(root)


def test_prepared_dataset_rejects_modified_manifest_signature(tmp_path):
	root = tmp_path / "dataset"
	create_fixture_dataset(root)
	manifest_path = root / "dataset_manifest.json"
	manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
	manifest["dataset_name"] = "modified"
	manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
	with pytest.raises(ValueError, match="manifest signature mismatch"):
		verify_prepared_dataset(root)


def test_prepared_dataset_requires_external_manifest_signing_key(tmp_path, monkeypatch):
	root = tmp_path / "dataset"
	create_fixture_dataset(root)
	monkeypatch.delenv("PAMHA_DATASET_MANIFEST_KEY", raising=False)
	monkeypatch.delenv("PAMHA_DATASET_MANIFEST_KEY_ID", raising=False)
	with pytest.raises(RuntimeError, match="PAMHA_DATASET_MANIFEST_KEY"):
		verify_prepared_dataset(root)


def test_tokenizer_approval_does_not_authorize_foundation_pretraining(tmp_path):
	manifest = create_fixture_dataset(tmp_path / "dataset")
	with pytest.raises(ValueError, match="Document is not approved for foundation_model_pretraining"):
		verify_prepared_approvals(manifest, purpose="foundation_model_pretraining")


def test_tokenizer_approval_does_not_authorize_domain_adaptation(tmp_path):
	manifest = create_fixture_dataset(tmp_path / "dataset")
	with pytest.raises(ValueError, match="Document is not approved for domain_adaptive_pretraining"):
		verify_prepared_approvals(manifest, purpose="domain_adaptive_pretraining")


def test_locked_test_split_requires_external_key_and_decrypts(tmp_path, monkeypatch):
	root = tmp_path / "dataset"
	manifest = create_fixture_dataset(root)
	monkeypatch.setenv("PAMHA_TEST_SET_KEY", base64.urlsafe_b64encode(b"t" * 32).decode("ascii"))
	monkeypatch.setenv("PAMHA_TEST_SET_KEY_ID", "synthetic-tests-v1")
	records = _load_test_split_records(root, manifest)
	assert len(records) == 1
	assert records[0]["assigned_split"] == "test"


def test_locked_test_split_cannot_be_loaded_as_training_data(tmp_path):
	root = tmp_path / "dataset"
	create_fixture_dataset(root)
	with pytest.raises(ValueError, match="test split is locked"):
		load_prepared_split(root, "test")


def test_locked_test_split_rejects_missing_or_wrong_key(tmp_path, monkeypatch):
	root = tmp_path / "dataset"
	manifest = create_fixture_dataset(root)
	monkeypatch.delenv("PAMHA_TEST_SET_KEY", raising=False)
	monkeypatch.delenv("PAMHA_TEST_SET_KEY_ID", raising=False)
	with pytest.raises(RuntimeError, match="PAMHA_TEST_SET_KEY"):
		_load_test_split_records(root, manifest)
	monkeypatch.setenv("PAMHA_TEST_SET_KEY", base64.urlsafe_b64encode(b"x" * 32).decode("ascii"))
	monkeypatch.setenv("PAMHA_TEST_SET_KEY_ID", "synthetic-tests-v1")
	with pytest.raises(ValueError, match="authentication failed"):
		_load_test_split_records(root, manifest)


def test_prepared_dataset_rejects_nonapproved_documents(tmp_path):
	root = tmp_path / "dataset"
	create_fixture_dataset(root, approval_status="PENDING_COMPLIANCE_REVIEW")
	with pytest.raises(ValueError, match="without three-authority approval"):
		verify_prepared_dataset(root)


def test_prepared_dataset_rejects_approval_expired_after_preparation(tmp_path):
	root = tmp_path / "dataset"
	manifest = create_fixture_dataset(root)
	snapshot = manifest["approval_snapshot"]
	registry = DatasetRegistry(Path(snapshot["registry_path"]), tenant_id=snapshot["tenant_id"])
	document_id = next(iter(snapshot["documents"]))
	with registry._connect() as connection:
		connection.execute(
			"""UPDATE authority_decisions SET expires_at = ?
			WHERE decision_id IN (
				SELECT decision_id FROM authority_decision_documents WHERE document_id = ?
			)""",
			("2000-01-01", document_id),
		)
	with pytest.raises(ValueError, match="Document is not approved"):
		verify_prepared_dataset(root)


def test_prepared_dataset_rejects_registry_revocation_after_preparation(tmp_path):
	root = tmp_path / "dataset"
	manifest = create_fixture_dataset(root)
	snapshot = manifest["approval_snapshot"]
	registry = DatasetRegistry(Path(snapshot["registry_path"]), tenant_id=snapshot["tenant_id"])
	document_id = next(iter(snapshot["documents"]))
	registry.record_authority_decision(
		snapshot["documents"][document_id]["document"]["source_id"],
		[document_id],
		purpose="tokenizer_fitting",
		authority_role="Data Compliance Officer",
		decision="REJECTED",
		identity="Synthetic compliance reviewer",
		decided_at="2026-01-04",
		rationale="Synthetic test revocation.",
	)
	with pytest.raises(ValueError, match="Document is not approved"):
		verify_prepared_dataset(root)


def test_prepared_dataset_rejects_source_permission_revocation(tmp_path):
	root = tmp_path / "dataset"
	manifest = create_fixture_dataset(root)
	snapshot = manifest["approval_snapshot"]
	registry = DatasetRegistry(Path(snapshot["registry_path"]), tenant_id=snapshot["tenant_id"])
	source_id = next(iter(snapshot["documents"].values()))["source"]["source_id"]
	with registry._connect() as connection:
		connection.execute(
			"UPDATE sources SET ai_training_permission = 0 WHERE source_id = ?",
			(source_id,),
		)
	with pytest.raises(ValueError, match="Document is not approved"):
		verify_prepared_dataset(root)


def test_prepared_dataset_preserves_approval_when_legacy_evidence_changes(tmp_path):
	root = tmp_path / "dataset"
	create_fixture_dataset(root)
	evidence_path = tmp_path / "review-evidence.txt"
	evidence_path.write_text("Changed evidence.", encoding="utf-8")
	verify_prepared_dataset(root)


def test_prepared_dataset_does_not_require_legacy_evidence_files(tmp_path):
	root = tmp_path / "dataset"
	create_fixture_dataset(root)
	(tmp_path / "review-evidence.txt").unlink()
	verify_prepared_dataset(root)


def test_prepared_dataset_requires_every_split_record_in_registry(tmp_path):
	root = tmp_path / "dataset"
	create_fixture_dataset(root)
	path = root / "train.jsonl"
	record = json.loads(path.read_text(encoding="utf-8"))
	record["source_document_id"] = "unregistered-document"
	content = (json.dumps(record, sort_keys=True) + "\n").encode("utf-8")
	path.write_bytes(content)
	manifest_path = root / "dataset_manifest.json"
	manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
	manifest["file_sha256"]["train.jsonl"] = _sha256(content)
	tokenizer_path = root / "tokenizer" / "tokenizer.json"
	tokenizer = json.loads(tokenizer_path.read_text(encoding="utf-8"))
	tokenizer["training_corpus_sha256"] = _sha256(content)
	tokenizer_content = json.dumps(tokenizer).encode("utf-8")
	tokenizer_path.write_bytes(tokenizer_content)
	manifest["file_sha256"]["tokenizer/tokenizer.json"] = _sha256(tokenizer_content)
	manifest["tokenizer"]["training_corpus_sha256"] = _sha256(content)
	_resign_manifest(manifest)
	manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
	with pytest.raises(ValueError, match="approved source-document mapping"):
		verify_prepared_dataset(root)


def test_prepared_dataset_rejects_exact_duplicate_across_splits(tmp_path):
	root = tmp_path / "dataset"
	create_fixture_dataset(root)
	train_record = json.loads((root / "train.jsonl").read_text(encoding="utf-8"))
	validation_path = root / "validation.jsonl"
	validation_record = json.loads(validation_path.read_text(encoding="utf-8"))
	validation_record["text"] = train_record["text"]
	validation_record["processed_sha256"] = train_record["processed_sha256"]
	content = (json.dumps(validation_record, sort_keys=True) + "\n").encode("utf-8")
	validation_path.write_bytes(content)
	manifest_path = root / "dataset_manifest.json"
	manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
	manifest["file_sha256"]["validation.jsonl"] = _sha256(content)
	_resign_manifest(manifest)
	manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
	with pytest.raises(ValueError, match="Exact duplicate appears in prepared splits"):
		verify_prepared_dataset(root)


def test_prepared_dataset_requires_tenant_scope(tmp_path):
	root = tmp_path / "dataset"
	manifest = create_fixture_dataset(root)
	manifest.pop("tenant_scope")
	_resign_manifest(manifest)
	(root / "dataset_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
	with pytest.raises(ValueError, match="tenant scope is missing or invalid"):
		verify_prepared_dataset(root)
