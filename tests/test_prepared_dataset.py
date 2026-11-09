import hashlib
import json

import pytest

from pamha_core.data.cleaning import document_digest
from pamha_core.data.preparation import verify_prepared_dataset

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


def _sha256(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


def create_fixture_dataset(root, approval_status="approved"):
	root.mkdir()
	text = "Synthetic approved demonstration text for integrity verification."
	file_hashes = {}
	for split in ("train", "validation", "test"):
		record = {
			"document_id": f"{split}-row", "source_document_id": f"{split}-source-document",
			"text": text, "processed_sha256": document_digest(text),
			"approval_status": approval_status,
			"source_file_sha256": "d" * 64,
		}
		content = (json.dumps(record, sort_keys=True) + "\n").encode("utf-8")
		(root / f"{split}.jsonl").write_bytes(content)
		file_hashes[f"{split}.jsonl"] = _sha256(content)
	tokenizer_dir = root / "tokenizer"
	tokenizer_dir.mkdir()
	tokenizer_json = json.dumps({"type": "sentencepiece", "dataset_version": "v1-synthetic",
		"training_corpus_sha256": file_hashes["train.jsonl"]}).encode("utf-8")
	(tokenizer_dir / "tokenizer.json").write_bytes(tokenizer_json)
	(tokenizer_dir / "tokenizer.model").write_bytes(b"synthetic model placeholder")
	file_hashes["tokenizer/tokenizer.json"] = _sha256(tokenizer_json)
	file_hashes["tokenizer/tokenizer.model"] = _sha256(b"synthetic model placeholder")
	manifest = {
		"schema_version": 3, "tenant_scope": "c" * 32,
		"dataset_name": "synthetic", "dataset_version": "v1-synthetic",
		"dataset_identity": "a" * 64, "status": "complete", "training_eligible": True,
		"source_inventory": [{
			"source_id": "source-1", "commercial_ml_training_permission": True,
			"ai_training_permission": True, "source_type": "other_approved",
		}],
		"documents": [{
			"document_id": "document-1", "source_id": "source-1", "status": "accepted",
			"approval_status": approval_status, "approval_evidence_ref": "demo-evidence.txt",
			"approval_evidence_sha256": "b" * 64, "approval_review_details": LEGAL_CHECKS,
			"source_file_sha256": "d" * 64,
		}],
		"counts": {}, "processing_configuration": {}, "versions": {},
		"tokenizer": {"type": "sentencepiece", "dataset_version": "v1-synthetic",
			"training_corpus_sha256": file_hashes["train.jsonl"]},
		"file_sha256": file_hashes,
	}
	manifest["manifest_sha256"] = _sha256(json.dumps(
		manifest, sort_keys=True, separators=(",", ":")).encode("utf-8"))
	(root / "dataset_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
	return manifest


def test_prepared_dataset_verifies_checksums_and_splits(tmp_path):
	root = tmp_path / "dataset"
	create_fixture_dataset(root)
	manifest = verify_prepared_dataset(root)
	assert manifest["dataset_version"] == "v1-synthetic"
	(root / "validation.jsonl").write_text("tampered\n", encoding="utf-8")
	with pytest.raises(ValueError, match="Dataset checksum mismatch: validation.jsonl"):
		verify_prepared_dataset(root)


def test_prepared_dataset_rejects_nonapproved_documents(tmp_path):
	root = tmp_path / "dataset"
	create_fixture_dataset(root, approval_status="pending")
	with pytest.raises(ValueError, match="without recorded approval evidence"):
		verify_prepared_dataset(root)


def test_prepared_dataset_requires_tenant_scope(tmp_path):
	root = tmp_path / "dataset"
	manifest = create_fixture_dataset(root)
	manifest.pop("tenant_scope")
	manifest.pop("manifest_sha256")
	manifest["manifest_sha256"] = _sha256(json.dumps(
		manifest, sort_keys=True, separators=(",", ":")).encode("utf-8"))
	(root / "dataset_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
	with pytest.raises(ValueError, match="tenant scope is missing or invalid"):
		verify_prepared_dataset(root)
