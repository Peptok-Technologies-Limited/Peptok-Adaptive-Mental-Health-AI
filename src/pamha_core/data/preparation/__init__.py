from __future__ import annotations

import base64
import hashlib
import hmac
import importlib.metadata
import json
import os
import platform
import re
import shutil
import tempfile
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ... import __version__
from ...tokenizer import make_tokenizer
from ..cleaning import (
	POISONING_SCREENING_VERSION,
	clean_text,
	document_digest,
	identify_language,
	near_duplicate_pairs,
	pii_findings,
	poisoning_findings,
	quality_findings,
	redact_pii,
	sensitive_data_findings,
)
from ..extractors import extract_documents
from ..registry import CATEGORIES, TRAINING_PURPOSES, DatasetRegistry
from ..splitting import split_document_groups
from ..synthetic import (
	SYNTHETIC_QUALITY_RATE_LIMITS,
	SYNTHETIC_TOKENIZER_DATASET_CLASS,
)

PREPARED_SCHEMA_VERSION = 10


def _sha256_file(path: Path) -> str:
	digest = hashlib.sha256()
	with path.open("rb") as stream:
		for chunk in iter(lambda: stream.read(1024 * 1024), b""):
			digest.update(chunk)
	return digest.hexdigest()


def _package_version(package: str) -> str:
	try:
		return importlib.metadata.version(package)
	except importlib.metadata.PackageNotFoundError:
		return "not-installed"


def _canonical_digest(value: Any) -> str:
	return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
								separators=(",", ":")).encode("utf-8")).hexdigest()


def _dataset_manifest_key() -> tuple[bytes, str]:
	encoded_key = os.environ.get("PAMHA_DATASET_MANIFEST_KEY")
	key_id = os.environ.get("PAMHA_DATASET_MANIFEST_KEY_ID")
	if not encoded_key or not key_id:
		raise RuntimeError(
			"Set PAMHA_DATASET_MANIFEST_KEY and PAMHA_DATASET_MANIFEST_KEY_ID "
			"from an external secret store to prepare or verify a training dataset")
	try:
		padding = "=" * (-len(encoded_key) % 4)
		key = base64.b64decode(encoded_key + padding, altchars=b"-_", validate=True)
	except ValueError as exc:
		raise ValueError("PAMHA_DATASET_MANIFEST_KEY must be URL-safe base64") from exc
	if len(key) < 32:
		raise ValueError("PAMHA_DATASET_MANIFEST_KEY must decode to at least 32 bytes")
	if not key_id.strip():
		raise ValueError("PAMHA_DATASET_MANIFEST_KEY_ID must not be empty")
	return key, key_id


def _sign_dataset_manifest(manifest: dict[str, Any]) -> dict[str, str]:
	key, key_id = _dataset_manifest_key()
	unsigned = {name: value for name, value in manifest.items() if name != "integrity_signature"}
	canonical = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
	signature = hmac.new(key, canonical.encode("utf-8"), hashlib.sha256).hexdigest()
	return {"algorithm": "HMAC-SHA256", "key_id": key_id, "value": signature}


def _verify_dataset_manifest_signature(manifest: dict[str, Any]) -> None:
	signature = manifest.get("integrity_signature")
	if not isinstance(signature, dict) or signature.get("algorithm") != "HMAC-SHA256":
		raise ValueError("Prepared dataset manifest has no supported integrity signature")
	_, key_id = _dataset_manifest_key()
	if signature.get("key_id") != key_id:
		raise ValueError("Dataset manifest signing key ID does not match")
	expected = _sign_dataset_manifest(manifest)
	if not isinstance(signature.get("value"), str) or not hmac.compare_digest(
		signature["value"], expected["value"]
	):
		raise ValueError("Prepared dataset manifest signature mismatch")


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
	path.write_bytes(_serialize_jsonl(records))


def _serialize_jsonl(records: list[dict[str, Any]]) -> bytes:
	return "".join(
		json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
		for record in records
	).encode("utf-8")


def _test_set_key() -> tuple[bytes, str]:
	encoded_key = os.environ.get("PAMHA_TEST_SET_KEY")
	key_id = os.environ.get("PAMHA_TEST_SET_KEY_ID")
	if not encoded_key or not key_id:
		raise RuntimeError(
			"Set PAMHA_TEST_SET_KEY and PAMHA_TEST_SET_KEY_ID from an external secret store "
			"to prepare or evaluate a locked test split"
		)
	try:
		padding = "=" * (-len(encoded_key) % 4)
		key = base64.b64decode(encoded_key + padding, altchars=b"-_", validate=True)
	except ValueError as exc:
		raise ValueError("PAMHA_TEST_SET_KEY must be URL-safe base64") from exc
	if len(key) != 32:
		raise ValueError("PAMHA_TEST_SET_KEY must decode to exactly 32 bytes")
	return key, key_id


def _encrypt_test_split(records: list[dict[str, Any]], dataset_identity: str) -> tuple[bytes, dict[str, str]]:
	try:
		from cryptography.hazmat.primitives.ciphers.aead import AESGCM
	except ImportError as exc:
		raise RuntimeError("Install pamha-core[corpus] to encrypt the locked test split") from exc
	key, key_id = _test_set_key()
	plaintext = _serialize_jsonl(records)
	nonce = os.urandom(12)
	aad = f"pamha-prepared-test:v1:{dataset_identity}".encode("utf-8")
	ciphertext = AESGCM(key).encrypt(nonce, plaintext, aad)
	return ciphertext, {
		"algorithm": "AES-256-GCM",
		"key_id": key_id,
		"nonce": base64.urlsafe_b64encode(nonce).decode("ascii").rstrip("="),
		"plaintext_sha256": hashlib.sha256(plaintext).hexdigest(),
		"aad": "pamha-prepared-test:v1",
	}


def _load_test_split_records(dataset_dir: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
	try:
		from cryptography.exceptions import InvalidTag
		from cryptography.hazmat.primitives.ciphers.aead import AESGCM
	except ImportError as exc:
		raise RuntimeError("Install pamha-core[corpus] to decrypt the locked test split") from exc
	key, key_id = _test_set_key()
	encryption = manifest.get("test_set_encryption")
	if not isinstance(encryption, dict) or encryption.get("algorithm") != "AES-256-GCM":
		raise ValueError("Prepared dataset has no supported test split encryption metadata")
	if encryption.get("key_id") != key_id:
		raise ValueError("Test split key ID does not match the prepared dataset")
	try:
		padding = "=" * (-len(encryption["nonce"]) % 4)
		nonce = base64.b64decode(encryption["nonce"] + padding, altchars=b"-_", validate=True)
	except (KeyError, ValueError) as exc:
		raise ValueError("Prepared test split nonce is invalid") from exc
	if len(nonce) != 12:
		raise ValueError("Prepared test split nonce has an invalid length")
	aad = f"{encryption['aad']}:{manifest['dataset_identity']}".encode("utf-8")
	ciphertext = (dataset_dir / "test.jsonl.enc").read_bytes()
	try:
		plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
	except InvalidTag as exc:
		raise ValueError("Test split authentication failed; key or ciphertext is invalid") from exc
	if hashlib.sha256(plaintext).hexdigest() != encryption.get("plaintext_sha256"):
		raise ValueError("Decrypted test split checksum mismatch")
	try:
		records = [json.loads(line) for line in plaintext.decode("utf-8").splitlines()]
	except (UnicodeDecodeError, json.JSONDecodeError) as exc:
		raise ValueError("Decrypted test split is not valid UTF-8 JSONL") from exc
	group_assignments = manifest.get("split_group_assignments", {})
	for index, record in enumerate(records, start=1):
		if not isinstance(record, dict) or not isinstance(record.get("text"), str):
			raise ValueError(f"Invalid decrypted test record at line {index}")
		if (
			record.get("assigned_split") != "test"
			or group_assignments.get(record.get("split_group_id")) != "test"
		):
			raise ValueError(f"Test record has an invalid split group at line {index}")
	return records


def _markdown_report(report: dict[str, Any]) -> str:
	counts = report["counts"]
	lines = [
		f"# Corpus quality report: {report.get('dataset_version', 'preparation failed')}", "",
		f"Status: **{report['status']}**", "",
		"## Counts", "",
		"| Measure | Count |", "|---|---:|",
	]
	for name, value in counts.items():
		lines.append(f"| {name.replace('_', ' ').title()} | {value} |")
	lines.extend(["", "## Languages", "", "| Language | Documents |", "|---|---:|"])
	for language, count in sorted(report.get("language_distribution", {}).items()):
		lines.append(f"| {language} | {count} |")
	lines.extend(["", "## Categories", "", "| Category | Documents |", "|---|---:|"])
	for category, count in sorted(report.get("category_distribution", {}).items()):
		lines.append(f"| {category} | {count} |")
	lines.extend(["", "## Processing", "", f"- Run ID: `{report['run_id']}`"])
	if report.get("dataset_manifest"):
		lines.append(f"- Manifest: `{report['dataset_manifest']}`")
	configuration = report.get("processing_configuration", {})
	if configuration:
		lines.append(f"- PII action: `{configuration.get('pii_action', 'quarantine')}`")
		lines.append(f"- Category limits: `{json.dumps(configuration.get('category_limits', {}), sort_keys=True)}`")
	if report.get("errors"):
		lines.extend(["", "## Errors", ""])
		lines.extend(f"- {error}" for error in report["errors"])
	lines.append("")
	return "\n".join(lines)


def _write_report(path: Path, report: dict[str, Any]) -> None:
	path.mkdir(parents=True, exist_ok=True)
	(path / "quality_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
	(path / "quality_report.md").write_text(_markdown_report(report), encoding="utf-8")


def _check_approval(document: dict[str, Any], *, purpose: str = "tokenizer_fitting") -> str | None:
	if document.get("license_verification_status") != "verified":
		return f"license_{document.get('license_verification_status', 'unverified')}"
	status = document.get("governance_status")
	if status not in ("APPROVED_FOR_TRAINING", "APPROVED_WITH_CONDITIONS"):
		return f"approval_status_{status or 'PENDING_COMPLIANCE_REVIEW'}"
	if document.get("ai_training_permission") == 0:
		return "ai_training_not_permitted"
	if document.get("ai_training_permission") is None:
		return "ai_training_permission_unknown"
	if (
		document.get("commercial_ml_training_permission") is None
	):
		return "commercial_training_permission_unknown"
	decisions = document.get("authority_decisions")
	if not isinstance(decisions, list) or len(decisions) != 3:
		return "three_authority_decisions_missing"
	by_role = {item.get("authority_role"): item for item in decisions if isinstance(item, dict)}
	expected_roles = {
		"Data Compliance Officer",
		"Approved Mental Health Professional",
		"Chief Executive Officer",
	}
	if set(by_role) != expected_roles:
		return "three_authority_decisions_missing"
	for role, item in by_role.items():
		if (
			item.get("decision") not in ("APPROVED_FOR_TRAINING", "APPROVED_WITH_CONDITIONS")
			or not isinstance(item.get("identity"), str) or not item["identity"].strip()
			or not isinstance(item.get("rationale"), str) or not item["rationale"].strip()
			or not isinstance(item.get("decided_at"), str) or not item["decided_at"].strip()
		):
			return f"invalid_authority_decision_{role}"
		if item["decision"] == "APPROVED_WITH_CONDITIONS" and not item.get("conditions"):
			return f"conditions_missing_{role}"
	return None


def _approval_fields(approval: dict[str, Any]) -> dict[str, Any]:
	return {
		"approval_status": approval["status"],
		"authority_approvals": approval["authority_decisions"],
		"approval_conditions": approval["conditions"],
		"approval_restrictions": approval["restrictions"],
	}


def _permission_value(value: int | None) -> bool | None:
	return None if value is None else bool(value)


def _registered_split_group_id(document: dict[str, Any]) -> str:
	metadata = json.loads(document.get("metadata_json") or "{}")
	group_id = metadata.get("split_group_id", document["document_id"])
	if not isinstance(group_id, str) or not group_id.strip():
		raise ValueError(f"Invalid split_group_id for registered document {document['document_id']}")
	return group_id.strip()


def prepare_corpus(registry_path: Path, output_root: Path, *, tenant_id: str, dataset_name: str,
				   seed: int = 42, validation_fraction: float = 0.1, test_fraction: float = 0.1,
				   vocab_size: int = 21255, min_characters: int = 80,
				   near_duplicate_threshold: float = 0.9, dataset_version: str | None = None,
				   category_limits: dict[str, int] | None = None,
				   pii_action: str = "quarantine",
				   comparison_dataset_dirs: list[Path] | None = None) -> Path:
	if not dataset_name.strip():
		raise ValueError("dataset_name is required")
	if min_characters < 1:
		raise ValueError("min_characters must be positive")
	if vocab_size < 4:
		raise ValueError("vocab_size must be at least 4")
	if validation_fraction <= 0 or test_fraction <= 0 or validation_fraction + test_fraction >= 1:
		raise ValueError("validation_fraction and test_fraction must be positive and sum to less than 1")
	if not 0 < near_duplicate_threshold <= 1:
		raise ValueError("near_duplicate_threshold must be in (0, 1]")
	if pii_action not in ("quarantine", "redact"):
		raise ValueError("pii_action must be 'quarantine' or 'redact'")
	if category_limits is None:
		category_limits = {}
	if not isinstance(category_limits, dict) or any(
		category not in CATEGORIES or isinstance(limit, bool) or not isinstance(limit, int) or limit < 0
		for category, limit in category_limits.items()
	):
		raise ValueError("category_limits must map supported categories to non-negative integer document limits")
	comparison_dataset_dirs = comparison_dataset_dirs or []
	comparison_paths = [path.resolve(strict=True) for path in comparison_dataset_dirs]
	if len(comparison_paths) != len(set(comparison_paths)):
		raise ValueError("comparison dataset directories must be unique")
	comparison_manifests = [verify_prepared_dataset(path) for path in comparison_paths]
	comparison_corpora = [
		{
			"dataset_identity": manifest["dataset_identity"],
			"dataset_version": manifest["dataset_version"],
			"manifest_sha256": manifest["manifest_sha256"],
		}
		for manifest in comparison_manifests
	]
	comparison_records: list[dict[str, Any]] = []
	for path, manifest in zip(comparison_paths, comparison_manifests):
		for split_name in ("train", "validation"):
			with (path / f"{split_name}.jsonl").open(encoding="utf-8") as stream:
				for line_number, line in enumerate(stream, start=1):
					record = json.loads(line)
					if not isinstance(record, dict) or not isinstance(record.get("text"), str):
						raise ValueError(
							f"Invalid comparison record in {manifest['dataset_version']} "
							f"{split_name}:{line_number}"
						)
					comparison_records.append({
						"text": record["text"],
						"processed_sha256": record["processed_sha256"],
						"document_id": record["document_id"],
						"dataset_identity": manifest["dataset_identity"],
						"dataset_version": manifest["dataset_version"],
					})
		for record in _load_test_split_records(path, manifest):
			comparison_records.append({
				"text": record["text"],
				"processed_sha256": record["processed_sha256"],
				"document_id": record["document_id"],
				"dataset_identity": manifest["dataset_identity"],
				"dataset_version": manifest["dataset_version"],
			})
	comparison_by_digest = {
		item["processed_sha256"]: item for item in comparison_records
	}
	processing_configuration = {
		"seed": seed, "min_characters": min_characters,
		"near_duplicate_threshold": near_duplicate_threshold,
		"validation_fraction": validation_fraction, "test_fraction": test_fraction,
		"category_limits": category_limits, "pii_action": pii_action,
		"deduplication": "SHA-256 of normalized text plus shingle Jaccard near-duplicate screening",
		"pii_screening": ["email", "telephone", "government_identifier_pattern", "ip_address",
						  "personal_clinical_narrative_pattern", "minor_personal_context_pattern",
						  "private_or_confidential_personal_content_pattern"],
		"uncertain_pii_action": "quarantine", "language_identifier": _package_version("langdetect"),
		"poisoning_screening": POISONING_SCREENING_VERSION,
		"tokenizer_training_split": "train only", "tokenizer_algorithm": "SentencePiece BPE",
		"split_group_strategy": "registered split_group_id when supplied, otherwise registered source document ID",
		"cross_corpus_comparison": comparison_corpora,
	}
	registry = DatasetRegistry(registry_path, tenant_id=tenant_id)
	if (
		registry.is_test_fixture_registry
		and os.environ.get("PAMHA_ENVIRONMENT") != "testing"
	):
		raise ValueError("Synthetic test-fixture registry is only permitted in testing")
	output_root = output_root.resolve()
	output_root.mkdir(parents=True, exist_ok=True)
	tenant_scope = hashlib.sha256(registry.tenant_id.encode("utf-8")).hexdigest()[:32]
	tenant_output = output_root / tenant_scope
	tenant_output.mkdir(exist_ok=True)
	run_id = str(uuid.uuid4())
	run_dir = tenant_output / ".preparation-runs"
	run_dir.mkdir(exist_ok=True)
	documents = registry.all_documents()
	registered_by_id = {item["document_id"]: item for item in documents}
	synthetic_sources = {
	item["source_id"] for item in documents
	if item["dataset_class"] == SYNTHETIC_TOKENIZER_DATASET_CLASS
	}
	if synthetic_sources:
		if near_duplicate_threshold != 0.9:
			raise ValueError("Synthetic corpus near-duplicate screening requires threshold 0.9")
		comparison_identities = {
			manifest["dataset_identity"] for manifest in comparison_manifests
		}
		for source_id in synthetic_sources:
			source = next(item for item in documents if item["source_id"] == source_id)
			references = set(
				source["synthetic_quality_assessment"]["contamination_reference_ids"])
			if not references.issubset(comparison_identities):
				raise ValueError(
					"Synthetic contamination references must match verified comparison datasets: "
					+ source_id)
	authority_approvals = {
		item["document_id"]: registry.training_approval_status(
			item["document_id"], purpose="tokenizer_fitting"
		)
		for item in documents
	}
	category_documents: dict[str, list[str]] = {}
	for item in documents:
		category_documents.setdefault(item["category"], []).append(item["document_id"])
	selected_document_ids: set[str] = set()
	for category, document_ids in category_documents.items():
		limit = category_limits.get(category)
		ordered_ids = sorted(document_ids, key=lambda document_id: hashlib.sha256(
			f"{seed}:{category}:{document_id}".encode("utf-8")).hexdigest())
		selected_document_ids.update(ordered_ids if limit is None else ordered_ids[:limit])
	source_inventory: dict[str, dict[str, Any]] = {}
	row_records: list[dict[str, Any]] = []
	outcomes: dict[str, dict[str, Any]] = {}
	unique_digests: set[str] = set()
	rejected_count = quarantined_count = duplicate_count = failed_count = poisoning_count = 0

	for registered in documents:
		document_id = registered["document_id"]
		source_inventory.setdefault(registered["source_id"], {
			"source_id": registered["source_id"], "dataset_name": registered["dataset_name"],
			"original_source": registered["original_source"], "publisher": registered["publisher"],
			"source_url": registered["source_url"], "author_rightsholder": registered["author_rightsholder"],
			"license_name": registered["license_name"], "license_version": registered["license_version"],
			"license_identifier": registered["license_identifier"],
			"license_url": registered["license_url"],
			"license_text_path": registered["license_text_path"],
			"license_text_sha256": registered["license_text_sha256"],
			"license_verification_status": registered["license_verification_status"],
			"license_review_id": registered["license_review_id"],
			"dataset_class": registered["dataset_class"],
			"source_quality_score": registered["source_quality_score"],
			"source_quality_review_id": registered["source_quality_review_id"],
			"commercial_use_permission": _permission_value(
				registered["commercial_use_permission"]),
			"modification_permission": _permission_value(
				registered["modification_permission"]),
			"redistribution_permission": _permission_value(
				registered["redistribution_permission"]),
			"commercial_ml_training_permission": _permission_value(registered["commercial_ml_training_permission"]),
			"ai_training_permission": _permission_value(registered["ai_training_permission"]),
			"acquisition_method": registered["acquisition_method"], "source_type": registered["source_type"],
			"public_domain_jurisdiction": registered["public_domain_jurisdiction"],
			"public_domain_verification": registered["public_domain_verification"],
			"modification_restrictions": registered["modification_restrictions"],
			"redistribution_restrictions": registered["redistribution_restrictions"],
			"attribution_requirements": registered["attribution_requirements"],
			"date_acquired": registered["date_acquired"], "category": registered["category"],
			"health_content_review_status": registered["health_content_review_status"],
			"privacy_activity_id": registered["privacy_activity_id"],
		})
		if registered["dataset_class"] == SYNTHETIC_TOKENIZER_DATASET_CLASS:
			source_inventory[registered["source_id"]].update({
				"synthetic_provenance": registered["synthetic_provenance"],
				"synthetic_quality_assessment": registered["synthetic_quality_assessment"],
			})
		if document_id not in selected_document_ids:
			reason = "category_excluded_by_composition_limit"
			registry.record_processing(document_id, run_id, "rejected", reason)
			rejected_count += 1
			outcomes[document_id] = {"document_id": document_id, "document_name": registered["document_name"],
				"source_id": registered["source_id"], "status": "rejected", "reason": reason}
			continue
		approval = authority_approvals[document_id]
		approval_issue = _check_approval({
			**registered,
			"governance_status": approval["status"],
			"authority_decisions": approval["authority_decisions"],
		}, purpose="tokenizer_fitting")
		if approval_issue:
			registry.record_processing(document_id, run_id, "rejected", approval_issue)
			rejected_count += 1
			outcomes[document_id] = {"document_id": document_id, "document_name": registered["document_name"],
				"source_id": registered["source_id"], "status": "rejected", "reason": approval_issue}
			continue
		path = Path(registered["raw_path"])
		try:
			if not path.is_file():
				raise FileNotFoundError("registered raw document is missing")
				
			actual_raw_hash = _sha256_file(path)
			if actual_raw_hash != registered["document_sha256"]:
				raise ValueError("raw document checksum changed after registration")
			metadata = json.loads(registered["metadata_json"] or "{}")
			extracted = extract_documents(path, metadata)
			if not extracted:
				raise ValueError("extractor returned no document records")
			accepted_before = len(row_records)
			doc_quarantined = doc_rejected = doc_duplicates = 0
			for record_index, (name, raw_text) in enumerate(extracted, start=1):
				text = clean_text(raw_text)
				poisoning_indicators = poisoning_findings(text)
				if poisoning_indicators:
					doc_quarantined += 1
					poisoning_count += 1
					outcomes[f"{document_id}:{record_index}"] = {
						"document_id": f"{document_id}:{record_index}", "source_document_id": document_id,
						"document_name": name, "source_id": registered["source_id"],
						"status": "quarantined",
						"reason": "training_data_poisoning_screening:" + ",".join(poisoning_indicators),
					}
					continue
				sensitive_findings = sensitive_data_findings(text)
				if sensitive_findings:
					doc_quarantined += 1
					outcomes[f"{document_id}:{record_index}"] = {
						"document_id": f"{document_id}:{record_index}", "source_document_id": document_id,
						"document_name": name, "source_id": registered["source_id"],
						"status": "quarantined",
						"reason": "sensitive_data_screening:" + ",".join(sensitive_findings),
					}
					continue
				redacted_types: list[str] = []
				direct_pii = pii_findings(text)
				if direct_pii and pii_action == "quarantine":
					doc_quarantined += 1
					outcomes[f"{document_id}:{record_index}"] = {
						"document_id": f"{document_id}:{record_index}", "source_document_id": document_id,
						"document_name": name, "source_id": registered["source_id"],
						"status": "quarantined",
						"reason": "sensitive_data_screening:" + ",".join(direct_pii),
					}
					continue
				if direct_pii:
					text, redacted_types = redact_pii(text)
					text = clean_text(text)
					if pii_findings(text):
						doc_quarantined += 1
						outcomes[f"{document_id}:{record_index}"] = {
							"document_id": f"{document_id}:{record_index}", "source_document_id": document_id,
							"document_name": name, "source_id": registered["source_id"],
							"status": "quarantined", "reason": "sensitive_data_screening:unredacted_pii",
						}
						continue
				processed_hash = document_digest(text)
				quality = list(dict.fromkeys(quality_findings(raw_text, min_characters)
									 + quality_findings(text, min_characters)))
				if quality:
					doc_rejected += 1
					outcomes[f"{document_id}:{record_index}"] = {
						"document_id": f"{document_id}:{record_index}", "source_document_id": document_id,
						"document_name": name, "source_id": registered["source_id"],
						"status": "rejected", "reason": ";".join(quality), "processed_sha256": processed_hash,
					}
					continue
				if processed_hash in comparison_by_digest:
					doc_duplicates += 1
					previous = comparison_by_digest[processed_hash]
					reason = (
						f"cross_corpus_exact_duplicate_of:{previous['dataset_identity']}:"
						f"{previous['document_id']}"
					)
					outcomes[f"{document_id}:{record_index}"] = {
						"document_id": f"{document_id}:{record_index}", "source_document_id": document_id,
						"document_name": name, "source_id": registered["source_id"],
						"status": "duplicate", "reason": reason, "processed_sha256": processed_hash,
					}
					continue
				if processed_hash in unique_digests:
					doc_duplicates += 1
					outcomes[f"{document_id}:{record_index}"] = {
						"document_id": f"{document_id}:{record_index}", "source_document_id": document_id,
						"document_name": name, "source_id": registered["source_id"],
						"status": "duplicate", "reason": "exact_normalized_duplicate",
						"processed_sha256": processed_hash,
					}
					continue
				try:
					language = identify_language(text, seed)
				except ValueError as exc:
					doc_quarantined += 1
					outcomes[f"{document_id}:{record_index}"] = {
						"document_id": f"{document_id}:{record_index}", "source_document_id": document_id,
						"document_name": name, "source_id": registered["source_id"],
						"status": "quarantined", "reason": str(exc), "processed_sha256": processed_hash,
					}
					continue
				unique_digests.add(processed_hash)
				split_group_id = _registered_split_group_id(registered)
				row_records.append({
					"document_id": f"{document_id}:{record_index}", "source_document_id": document_id,
					"split_group_id": split_group_id,
					"document_name": name, "source_id": registered["source_id"],
					"dataset_name": registered["dataset_name"], "original_source": registered["original_source"],
					"publisher": registered["publisher"], "source_url": registered["source_url"],
					"author_rightsholder": registered["author_rightsholder"],
					"date_acquired": registered["date_acquired"],
					"source_file_sha256": registered["document_sha256"],
					"source_type": registered["source_type"], "acquisition_method": registered["acquisition_method"],
					"license_name": registered["license_name"], "license_version": registered["license_version"],
					"license_identifier": registered["license_identifier"],
					"license_url": registered["license_url"],
					"license_text_path": registered["license_text_path"],
					"license_text_sha256": registered["license_text_sha256"],
					"license_verification_status": registered["license_verification_status"],
					"license_review_id": registered["license_review_id"],
					"commercial_use_permission": _permission_value(
						registered["commercial_use_permission"]),
					"modification_permission": _permission_value(
						registered["modification_permission"]),
					"redistribution_permission": _permission_value(
						registered["redistribution_permission"]),
					"commercial_ml_training_permission": _permission_value(
						registered["commercial_ml_training_permission"]),
					"ai_training_permission": _permission_value(registered["ai_training_permission"]),
					"public_domain_jurisdiction": registered["public_domain_jurisdiction"],
					"public_domain_verification": registered["public_domain_verification"],
					"modification_restrictions": registered["modification_restrictions"],
					"redistribution_restrictions": registered["redistribution_restrictions"],
					"attribution_requirements": registered["attribution_requirements"],
					"category": registered["category"],
					"dataset_class": registered["dataset_class"],
					"source_quality_score": registered["source_quality_score"],
					"source_quality_review_id": registered["source_quality_review_id"],
					"tokenizer_category": registered["tokenizer_category"],
					"language": language, "text": text,
					"processed_sha256": processed_hash, "pii_redacted_types": redacted_types,
				})
				row_records[-1].update(_approval_fields(authority_approvals[document_id]))
				outcomes[f"{document_id}:{record_index}"] = {
					"document_id": f"{document_id}:{record_index}", "source_document_id": document_id,
					"split_group_id": split_group_id,
					"document_name": name, "source_id": registered["source_id"], "status": "accepted",
					"processed_sha256": processed_hash, "source_file_sha256": registered["document_sha256"],
					"language": language, "category": registered["category"],
					"tokenizer_category": registered["tokenizer_category"],
					"source_type": registered["source_type"], "acquisition_method": registered["acquisition_method"],
					"original_source": registered["original_source"], "source_url": registered["source_url"],
					"publisher": registered["publisher"], "author_rightsholder": registered["author_rightsholder"],
					"date_acquired": registered["date_acquired"],
					"license_name": registered["license_name"], "license_version": registered["license_version"],
					"license_identifier": registered["license_identifier"],
					"license_url": registered["license_url"],
					"license_text_path": registered["license_text_path"],
					"license_text_sha256": registered["license_text_sha256"],
					"license_verification_status": registered["license_verification_status"],
					"license_review_id": registered["license_review_id"],
					"public_domain_jurisdiction": registered["public_domain_jurisdiction"],
					"public_domain_verification": registered["public_domain_verification"],
					"modification_restrictions": registered["modification_restrictions"],
					"redistribution_restrictions": registered["redistribution_restrictions"],
					"attribution_requirements": registered["attribution_requirements"],
					"commercial_ml_training_permission": _permission_value(
						registered["commercial_ml_training_permission"]),
					"commercial_use_permission": _permission_value(
						registered["commercial_use_permission"]),
					"modification_permission": _permission_value(
						registered["modification_permission"]),
					"redistribution_permission": _permission_value(
						registered["redistribution_permission"]),
					"ai_training_permission": _permission_value(registered["ai_training_permission"]),
				}
			if doc_quarantined or doc_rejected or doc_duplicates:
				quarantined_count += doc_quarantined
				rejected_count += doc_rejected
				duplicate_count += doc_duplicates
			if len(row_records) == accepted_before:
				if doc_quarantined:
					status, reason = "quarantined", "all extracted records require review"
				elif doc_duplicates:
					status, reason = "duplicate", "all extracted records were duplicates"
				else:
					status, reason = "rejected", "all extracted records failed quality checks"
			else:
				status, reason = "accepted", "one or more extracted records accepted"
			registry.record_processing(document_id, run_id, status, reason, actual_raw_hash)
			outcomes[document_id] = {"document_id": document_id, "document_name": registered["document_name"],
				"source_id": registered["source_id"], "status": status, "reason": reason,
				"raw_sha256": actual_raw_hash, "source_file_sha256": actual_raw_hash}
		except Exception as exc:  # noqa: BLE001 - isolate document failures and persist each document's outcome.
			failed_count += 1
			registry.record_processing(document_id, run_id, "failed", f"{type(exc).__name__}: {exc}")
			outcomes[document_id] = {"document_id": document_id, "document_name": registered["document_name"],
				"source_id": registered["source_id"], "status": "failed",
				"reason": f"{type(exc).__name__}: {exc}"}

	comparison_text_count = len(comparison_records)
	all_near_duplicates = near_duplicate_pairs(
		[item["text"] for item in comparison_records]
		+ [item["text"] for item in row_records],
		near_duplicate_threshold,
	)
	near_duplicates: dict[int, int] = {}
	for combined_index, earlier in all_near_duplicates.items():
		if combined_index < comparison_text_count:
			continue
		index = combined_index - comparison_text_count
		if earlier < comparison_text_count:
			previous = comparison_records[earlier]
			reason = (
				f"cross_corpus_near_duplicate_of:{previous['dataset_identity']}:"
				f"{previous['document_id']}"
			)
		else:
			previous_index = earlier - comparison_text_count
			near_duplicates[index] = previous_index
			reason = f"near_duplicate_of:{row_records[previous_index]['document_id']}"
		record = row_records[index]
		record["_quarantine_reason"] = reason
		outcomes[record["document_id"]].update({"status": "quarantined", "reason": reason})
		quarantined_count += 1
	near_duplicate_indices = set(near_duplicates) | {
		index - comparison_text_count
		for index in all_near_duplicates
		if index >= comparison_text_count
		and all_near_duplicates[index] < comparison_text_count
	}
	cross_corpus_near_duplicate_count = sum(
		1 for index in all_near_duplicates
		if index >= comparison_text_count
		and all_near_duplicates[index] < comparison_text_count
	)
	accepted = [record for index, record in enumerate(row_records) if index not in near_duplicate_indices]
	for item in row_records:
		item.update(_approval_fields(authority_approvals[item["source_document_id"]]))

	def record_document_dispositions() -> list[dict[str, Any]]:
		disposition_snapshot = []
		for outcome in outcomes.values():
			item_id = outcome.get("document_id")
			if not isinstance(item_id, str) or not item_id:
				raise ValueError("Preparation outcome has no document/item identifier")
			source_document_id = outcome.get("source_document_id", item_id.split(":", 1)[0])
			if source_document_id not in registered_by_id:
				raise ValueError(
					f"Preparation outcome references an unknown document: {source_document_id}")
			registered = registered_by_id[source_document_id]
			outcome.update({
				"source_file_sha256": registered["document_sha256"],
				"source_id": registered["source_id"],
				"dataset_name": registered["dataset_name"],
				"original_source": registered["original_source"],
				"source_url": registered["source_url"],
				"publisher": registered["publisher"],
				"author_rightsholder": registered["author_rightsholder"],
				"date_acquired": registered["date_acquired"],
				"source_type": registered["source_type"],
				"acquisition_method": registered["acquisition_method"],
				"license_name": registered["license_name"],
				"license_version": registered["license_version"],
				"license_identifier": registered["license_identifier"],
				"license_url": registered["license_url"],
				"license_text_path": registered["license_text_path"],
				"license_text_sha256": registered["license_text_sha256"],
				"license_verification_status": registered["license_verification_status"],
				"license_review_id": registered["license_review_id"],
				"commercial_use_permission": _permission_value(
					registered["commercial_use_permission"]),
				"modification_permission": _permission_value(
					registered["modification_permission"]),
				"redistribution_permission": _permission_value(
					registered["redistribution_permission"]),
				"commercial_ml_training_permission": _permission_value(
					registered["commercial_ml_training_permission"]),
				"ai_training_permission": _permission_value(
					registered["ai_training_permission"]),
				"public_domain_jurisdiction": registered["public_domain_jurisdiction"],
				"public_domain_verification": registered["public_domain_verification"],
				"modification_restrictions": registered["modification_restrictions"],
				"redistribution_restrictions": registered["redistribution_restrictions"],
				"attribution_requirements": registered["attribution_requirements"],
				"category": registered["category"],
				"dataset_class": registered["dataset_class"],
				"source_quality_score": registered["source_quality_score"],
				"source_quality_review_id": registered["source_quality_review_id"],
			})
			outcome.update(_approval_fields(authority_approvals[source_document_id]))
			disposition_id = registry.record_document_disposition(
				source_document_id,
				item_id=item_id,
				run_id=run_id,
				status=outcome["status"],
				reason=outcome.get("reason", outcome["status"]),
				source_file_sha256=outcome["source_file_sha256"],
				processed_sha256=outcome.get("processed_sha256", ""),
			)
			outcome["disposition_id"] = disposition_id
			disposition_snapshot.append({
				"disposition_id": disposition_id,
				"document_id": source_document_id,
				"item_id": item_id,
				"status": outcome["status"],
				"reason": outcome.get("reason", outcome["status"]),
				"source_file_sha256": outcome["source_file_sha256"],
				"processed_sha256": outcome.get("processed_sha256", ""),
			})
		return disposition_snapshot

	synthetic_quality_results = {}
	for source_id in synthetic_sources:
		source = next(item for item in documents if item["source_id"] == source_id)
		assessment = source["synthetic_quality_assessment"]
		metrics = assessment["metrics"]
		items = [
			item for item in outcomes.values()
			if item.get("source_id") == source_id
			and isinstance(item.get("source_document_id"), str)
		]
		item_count = len(items)
		counts = {
			"exact_duplicate_count": sum(
				item.get("status") == "duplicate"
				and item.get("reason") == "exact_normalized_duplicate" for item in items),
			"near_duplicate_count": sum(
				item.get("status") == "quarantined"
				and str(item.get("reason", "")).startswith("near_duplicate_of:") for item in items),
			"exact_contamination_count": sum(
				item.get("status") == "duplicate"
				and str(item.get("reason", "")).startswith("cross_corpus_exact_duplicate_of:")
				for item in items),
			"near_contamination_count": sum(
				item.get("status") == "quarantined"
				and str(item.get("reason", "")).startswith("cross_corpus_near_duplicate_of:")
				for item in items),
		}
		rates = {
			"exact_duplicate_rate": counts["exact_duplicate_count"] / item_count if item_count else 1.0,
			"near_duplicate_rate": counts["near_duplicate_count"] / item_count if item_count else 1.0,
			"exact_contamination_rate": (
				counts["exact_contamination_count"] / item_count if item_count else 1.0),
			"near_contamination_rate": (
				counts["near_contamination_count"] / item_count if item_count else 1.0),
		}
		synthetic_quality_results[source_id] = {
			"screened_text_item_count": item_count,
			**counts,
			**rates,
			"comparison_dataset_identities": sorted(
				manifest["dataset_identity"] for manifest in comparison_manifests),
		}
		if item_count == 0:
			continue
		for metric_name, policy_limit in SYNTHETIC_QUALITY_RATE_LIMITS.items():
			allowed_rate = min(policy_limit, metrics[metric_name])
			if rates[metric_name] > allowed_rate:
				disposition_snapshot = record_document_dispositions()
				issue = (
					f"{metric_name}={rates[metric_name]:.6f} exceeds approved "
					f"limit {allowed_rate:.6f} for source {source_id}")
				if synthetic_sources:
					processing_configuration["synthetic_quality_results"] = synthetic_quality_results
				_write_report(run_dir / run_id, {
					"run_id": run_id,
					"status": "failed",
					"counts": {
						"registered_documents": len(documents),
						"accepted_documents": len(accepted),
						"rejected_documents": rejected_count,
						"quarantined_documents": quarantined_count,
						"duplicates": duplicate_count,
						"failed_documents": failed_count,
					},
					"processing_configuration": processing_configuration,
					"errors": [issue],
					"documents": list(outcomes.values()),
					"document_dispositions": disposition_snapshot,
				})
				raise ValueError("Synthetic corpus quality gate failed: " + issue)
	processing_configuration["synthetic_quality_results"] = synthetic_quality_results

	assignments: dict[str, str] = {}
	try:
		assignments = split_document_groups(
			[item["split_group_id"] for item in accepted], validation_fraction, test_fraction, seed)
	except ValueError as exc:
		disposition_snapshot = record_document_dispositions()
		failure = {"run_id": run_id, "status": "failed", "counts": {
			"registered_documents": len(documents), "accepted_documents": len(accepted),
			"rejected_documents": rejected_count, "quarantined_documents": quarantined_count,
			"duplicates": duplicate_count, "failed_documents": failed_count,
			"poisoning_flagged_items": poisoning_count},
			"processing_configuration": processing_configuration,
			"errors": [str(exc)], "documents": list(outcomes.values())}
		_write_report(run_dir / run_id, failure)
		raise
	for item in accepted:
		item["assigned_split"] = assignments[item["split_group_id"]]
		outcomes[item["document_id"]]["assigned_split"] = item["assigned_split"]
	source_document_splits = {
		item["source_document_id"]: item["assigned_split"] for item in accepted
	}
	for source_document_id, split_name in source_document_splits.items():
		registry.record_processing(
			source_document_id, run_id, "accepted", "accepted after screening", assigned_split=split_name)
	accepted_source_documents = set(source_document_splits)
	for source_document_id in {item["source_document_id"] for item in row_records} - accepted_source_documents:
		registry.record_processing(
			source_document_id, run_id, "quarantined", "all extracted records were duplicates or near duplicates")
		if source_document_id in outcomes:
			outcomes[source_document_id].update({
				"status": "quarantined",
				"reason": "all extracted records were duplicates or near duplicates",
			})
	disposition_snapshot = record_document_dispositions()

	approval_snapshot = registry.authority_approval_snapshot(
		{item["source_document_id"] for item in accepted}, purpose="tokenizer_fitting"
	)
	version_payload = {
		"tenant_scope": tenant_scope, "dataset_name": dataset_name, "seed": seed,
		"fractions": [validation_fraction, test_fraction],
		"min_characters": min_characters, "near_duplicate_threshold": near_duplicate_threshold,
		"category_limits": category_limits, "pii_action": pii_action,
		"poisoning_screening": POISONING_SCREENING_VERSION,
		"comparison_corpora": comparison_corpora,
		"approval_snapshot_sha256": approval_snapshot["snapshot_sha256"],
		"accepted_split_groups": sorted(
			(item["document_id"], item["split_group_id"], item["assigned_split"])
			for item in accepted
		),
		"source_and_review_records": sorted(_canonical_digest({
			field: item.get(field) for field in (
				"document_id", "source_id", "document_sha256", "dataset_name", "original_source",
				"source_url", "publisher", "author_rightsholder", "license_name", "license_version",
				"license_identifier", "license_url", "license_text_path", "license_text_sha256",
				"license_verification_status", "license_review_id", "commercial_use_permission",
				"modification_permission", "redistribution_permission",
				"commercial_ml_training_permission", "ai_training_permission", "acquisition_method",
				"source_type", "public_domain_jurisdiction", "public_domain_verification",
				"modification_restrictions", "redistribution_restrictions", "attribution_requirements",
				"date_acquired", "category",
				"dataset_class", "source_quality_score", "source_quality_review_id",
			)
		}) for item in documents),
		"authority_approvals": sorted(_canonical_digest({
			"document_id": item["document_id"],
			"approval": authority_approvals[item["document_id"]],
		}) for item in documents),
		"accepted": sorted((item["document_id"], item["processed_sha256"], item["assigned_split"])
						   for item in accepted),
		"document_dispositions": sorted(
			(
				item.get("document_id"),
				item.get("status"),
				item.get("reason"),
				item.get("source_file_sha256"),
				item.get("processed_sha256"),
			)
			for item in outcomes.values()
		),
		"software": {"python": platform.python_version(), "pamha_core": __version__,
					 "datasets": _package_version("datasets"), "sentencepiece": _package_version("sentencepiece")},
	}
	version_digest = _canonical_digest(version_payload)
	resolved_version = dataset_version or f"v9-{version_digest[:16]}"
	if not re.fullmatch(r"[A-Za-z0-9._-]+", resolved_version):
		raise ValueError("dataset_version may only contain letters, numbers, dot, underscore, and hyphen")
	final_dir = tenant_output / resolved_version
	if final_dir.exists():
		raise FileExistsError(f"Dataset version already exists: {final_dir}")
	staging = Path(tempfile.mkdtemp(prefix=f".{resolved_version}-", dir=tenant_output))
	try:
		_test_set_key()
		by_split: dict[str, list[dict[str, Any]]] = {"train": [], "validation": [], "test": []}
		for item in accepted:
			by_split[item["assigned_split"]].append(item)
		for split_name in ("train", "validation"):
			split_records = by_split[split_name]
			_write_jsonl(staging / f"{split_name}.jsonl", split_records)
		encrypted_test, test_set_encryption = _encrypt_test_split(
			by_split["test"], version_digest)
		(staging / "test.jsonl.enc").write_bytes(encrypted_test)
		tokenizer_dir = staging / "tokenizer"
		tokenizer = make_tokenizer([item["text"] for item in by_split["train"]], tokenizer_dir, vocab_size)
		tokenizer_metadata_path = tokenizer_dir / "tokenizer.json"
		tokenizer_metadata = json.loads(tokenizer_metadata_path.read_text(encoding="utf-8"))
		if tokenizer_metadata["type"] != "sentencepiece":
			raise RuntimeError("Corpus preparation requires SentencePiece; byte-tokenizer fallback is not permitted")
		tokenizer_metadata.update({"dataset_version": resolved_version,
									"training_corpus_sha256": _sha256_file(staging / "train.jsonl")})
		tokenizer_metadata_path.write_text(json.dumps(tokenizer_metadata, indent=2), encoding="utf-8")
		for item in accepted:
			item["estimated_tokens"] = len(tokenizer.encode(item["text"]))
		try:
			from datasets import Dataset, DatasetDict
		except ImportError as exc:
			raise RuntimeError("Install pamha-core[corpus] to export Hugging Face Datasets") from exc
		hf_dataset = DatasetDict({
			name: Dataset.from_list(by_split[name]) for name in ("train", "validation")
		})
		hf_dataset.save_to_disk(str(staging / "hf_dataset"))
		file_checksums = {
			file_path.relative_to(staging).as_posix(): _sha256_file(file_path)
			for file_path in sorted(staging.rglob("*")) if file_path.is_file()
		}
		split_record_counts = {name: len(records) for name, records in by_split.items()}
		split_source_counts = {name: len({item["source_document_id"] for item in records})
						   for name, records in by_split.items()}
		language_distribution = dict(Counter(item["language"] for item in accepted))
		category_distribution = dict(Counter(item["category"] for item in accepted))
		accepted_tokens = sum(item["estimated_tokens"] for item in accepted)
		document_inventory = []
		for outcome in outcomes.values():
			document_inventory.append(outcome)
		counts = {
			"registered_source_documents": len(documents),
			"accepted_text_documents": len(accepted),
			"rejected_items": rejected_count,
			"quarantined_items": quarantined_count,
			"duplicates": duplicate_count + len(near_duplicates) + cross_corpus_near_duplicate_count,
			"failed_source_documents": failed_count,
			"poisoning_flagged_items": poisoning_count,
			"training_records": split_record_counts["train"],
			"validation_records": split_record_counts["validation"],
			"test_records": split_record_counts["test"],
			"estimated_tokens": accepted_tokens,
		}
		manifest = {
			"schema_version": PREPARED_SCHEMA_VERSION, "tenant_scope": tenant_scope,
			"dataset_name": dataset_name,
			"dataset_version": resolved_version, "dataset_identity": version_digest,
			"status": "complete", "training_eligible": True,
			"created_at": datetime.now(timezone.utc).isoformat(), "seed": seed,
			"source_inventory": list(source_inventory.values()), "documents": document_inventory,
			"processing_run_id": run_id,
			"document_dispositions": disposition_snapshot,
			"approval_snapshot": approval_snapshot,
			"split_group_assignments": assignments,
			"test_set_encryption": test_set_encryption,
			"counts": counts, "language_distribution": language_distribution,
			"category_distribution": category_distribution,
			"split_source_document_counts": split_source_counts,
			"processing_configuration": processing_configuration,
			"versions": {"python": platform.python_version(), "pytorch": _package_version("torch"),
				"pamha_core": __version__, "datasets": _package_version("datasets"),
				"sentencepiece": _package_version("sentencepiece"), "langdetect": _package_version("langdetect")},
			"tokenizer": {**tokenizer_metadata, "vocabulary_size": tokenizer.vocab_size},
			"file_sha256": file_checksums,
		}
		manifest["manifest_sha256"] = _canonical_digest(manifest)
		manifest["integrity_signature"] = _sign_dataset_manifest(manifest)
		(staging / "dataset_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
		report = {
			"run_id": run_id, "status": "complete", "dataset_version": resolved_version,
			"counts": counts, "language_distribution": language_distribution,
			"category_distribution": category_distribution,
			"processing_configuration": processing_configuration,
			"split_source_document_counts": split_source_counts,
			"manifest_sha256": manifest["manifest_sha256"],
			"dataset_manifest": "dataset_manifest.json", "documents": document_inventory,
			"errors": [],
		}
		_write_report(staging, report)
		os.replace(staging, final_dir)
		return final_dir
	except Exception as exc:
		shutil.rmtree(staging, ignore_errors=True)
		failure = {"run_id": run_id, "status": "failed", "counts": {
			"registered_source_documents": len(documents), "accepted_text_documents": len(accepted),
			"rejected_items": rejected_count, "quarantined_items": quarantined_count,
			"duplicates": duplicate_count + len(near_duplicates), "failed_source_documents": failed_count,
			"poisoning_flagged_items": poisoning_count},
			"processing_configuration": processing_configuration,
			"errors": [f"{type(exc).__name__}: {exc}"], "documents": list(outcomes.values())}
		_write_report(run_dir / run_id, failure)
		raise


def verify_prepared_approvals(
	manifest: dict[str, Any],
	*,
	purpose: str | None = None,
	purpose_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
	approval_snapshot = manifest.get("approval_snapshot")
	if not isinstance(approval_snapshot, dict):
		raise TypeError("Prepared dataset approval snapshot must be a JSON object")
	registry_path = Path(str(approval_snapshot.get("registry_path", "")))
	if not registry_path.is_absolute() or not registry_path.is_file():
		raise ValueError("Prepared dataset approval registry is missing or invalid")
	registry = DatasetRegistry(
		registry_path,
		tenant_id=str(approval_snapshot.get("tenant_id", "")),
		initialize=False,
	)
	if (
		os.environ.get("PAMHA_ENVIRONMENT") != "testing"
		and approval_snapshot.get("test_fixture_registry") is True
	):
		raise ValueError("Synthetic test-fixture registry is only permitted in testing")
	registry.verify_approval_snapshot(approval_snapshot)
	if purpose is None:
		if purpose_snapshot is not None:
			raise ValueError("A purpose snapshot requires an explicit approval purpose")
		return None
	if purpose not in TRAINING_PURPOSES:
		raise ValueError(f"purpose must be one of: {', '.join(TRAINING_PURPOSES)}")
	accepted_documents = [
		item for item in manifest.get("documents", [])
		if isinstance(item, dict) and item.get("status") == "accepted"
	]
	document_ids = {
		item.get("source_document_id", item.get("document_id"))
		for item in accepted_documents
	}
	if not document_ids or not all(isinstance(item, str) and item for item in document_ids):
		raise ValueError("Prepared dataset has no valid accepted source documents")
	if purpose_snapshot is None:
		return registry.authority_approval_snapshot(document_ids, purpose=purpose)
	if not isinstance(purpose_snapshot, dict):
		raise TypeError("purpose_snapshot must be an approval snapshot object")
	if (
		purpose_snapshot.get("purpose") != purpose
		or not isinstance(purpose_snapshot.get("documents"), dict)
		or set(purpose_snapshot["documents"]) != document_ids
	):
		raise ValueError("Training approval snapshot does not match the requested purpose and documents")
	registry.verify_approval_snapshot(purpose_snapshot)
	return purpose_snapshot


def verify_prepared_dataset_manifest(manifest_path: Path) -> dict[str, Any]:
	"""Verify signed manifest metadata without reading the prepared data files."""
	manifest_path = manifest_path.resolve(strict=True)
	if not manifest_path.is_file():
		raise ValueError("Prepared dataset manifest path is not a file")
	manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
	if not isinstance(manifest, dict):
		raise TypeError("Prepared dataset manifest must be a JSON object")
	_verify_dataset_manifest_signature(manifest)
	if manifest.get("schema_version") != PREPARED_SCHEMA_VERSION or manifest.get("status") != "complete":
		raise ValueError("Unsupported or incomplete prepared dataset manifest")
	tenant_scope = manifest.get("tenant_scope")
	if not isinstance(tenant_scope, str) or not re.fullmatch(r"[0-9a-f]{32}", tenant_scope):
		raise ValueError("Prepared dataset tenant scope is missing or invalid")
	if manifest.get("training_eligible") is not True:
		raise ValueError("Dataset is not marked training-eligible")
	claimed_manifest_hash = manifest.get("manifest_sha256")
	unsigned = dict(manifest)
	unsigned.pop("manifest_sha256", None)
	unsigned.pop("integrity_signature", None)
	if claimed_manifest_hash != _canonical_digest(unsigned):
		raise ValueError("Dataset manifest checksum mismatch")
	if not manifest.get("dataset_version") or not manifest.get("dataset_identity"):
		raise ValueError("Dataset version/identity is missing")
	if not isinstance(manifest.get("file_sha256"), dict):
		raise ValueError("Prepared dataset file checksums are missing or invalid")
	return manifest


def verify_prepared_dataset(dataset_dir: Path) -> dict[str, Any]:
	dataset_dir = dataset_dir.resolve(strict=True)
	manifest = verify_prepared_dataset_manifest(dataset_dir / "dataset_manifest.json")
	for relative, expected_hash in manifest.get("file_sha256", {}).items():
		path = (dataset_dir / relative).resolve()
		if not path.is_relative_to(dataset_dir) or not path.is_file():
			raise ValueError(f"Required dataset file is missing or unsafe: {relative}")
		if _sha256_file(path) != expected_hash:
			raise ValueError(f"Dataset checksum mismatch: {relative}")
	if not all(manifest.get("file_sha256", {}).get(name) for name in (
		"train.jsonl", "validation.jsonl", "test.jsonl.enc",
		"tokenizer/tokenizer.json", "tokenizer/tokenizer.model")):
		raise ValueError("Prepared dataset is missing split or tokenizer checksums")
	test_encryption = manifest.get("test_set_encryption")
	if (
		not isinstance(test_encryption, dict)
		or test_encryption.get("algorithm") != "AES-256-GCM"
		or test_encryption.get("aad") != "pamha-prepared-test:v1"
		or not isinstance(test_encryption.get("key_id"), str)
		or not test_encryption["key_id"].strip()
		or not isinstance(test_encryption.get("plaintext_sha256"), str)
		or not re.fullmatch(r"[0-9a-f]{64}", test_encryption["plaintext_sha256"])
	):
		raise ValueError("Prepared dataset is missing valid encrypted test-set metadata")
	group_assignments = manifest.get("split_group_assignments")
	if not isinstance(group_assignments, dict) or not group_assignments or any(
		not isinstance(group_id, str) or not group_id
		or split_name not in ("train", "validation", "test")
		for group_id, split_name in group_assignments.items()
	):
		raise ValueError("Prepared dataset split-group assignments are missing or invalid")
	if set(group_assignments.values()) != {"train", "validation", "test"}:
		raise ValueError("Prepared dataset must assign groups to all three splits")
	manifest_accepted_groups = {
		item["split_group_id"] for item in manifest.get("documents", [])
		if item.get("status") == "accepted" and isinstance(item.get("split_group_id"), str)
	}
	if manifest_accepted_groups != set(group_assignments):
		raise ValueError("Prepared dataset split-group assignments do not match accepted record provenance")
	approval_snapshot = manifest.get("approval_snapshot")
	if not isinstance(approval_snapshot, dict):
		raise TypeError("Prepared dataset approval snapshot must be a JSON object")
	registry_path = Path(str(approval_snapshot.get("registry_path", "")))
	if not registry_path.is_absolute() or not registry_path.is_file():
		raise ValueError("Prepared dataset approval registry is missing or invalid")
	run_id = manifest.get("processing_run_id")
	dispositions = manifest.get("document_dispositions")
	if not isinstance(run_id, str) or not run_id.strip() or not isinstance(dispositions, list):
		raise ValueError("Prepared dataset is missing its processing run or disposition snapshot")
	manifest_documents = {
		item["document_id"]: item for item in manifest.get("documents", [])
		if isinstance(item, dict) and isinstance(item.get("document_id"), str)
	}
	dispositions_by_item = {}
	for item in dispositions:
		if not isinstance(item, dict):
			raise ValueError("Prepared dataset contains an invalid document disposition")
		item_id = item.get("item_id")
		if not isinstance(item_id, str) or not item_id or item_id in dispositions_by_item:
			raise ValueError("Prepared dataset contains missing or duplicate disposition item IDs")
		document = manifest_documents.get(item_id)
		if (
			document is None
			or item.get("document_id") != document.get("source_document_id", item_id.split(":", 1)[0])
			or item.get("status") != document.get("status")
			or item.get("source_file_sha256") != document.get("source_file_sha256", "")
			or item.get("processed_sha256") != document.get("processed_sha256", "")
		):
			raise ValueError("Prepared dataset disposition snapshot does not match document outcomes")
		dispositions_by_item[item_id] = item
	if set(dispositions_by_item) != set(manifest_documents):
		raise ValueError("Prepared dataset disposition snapshot is incomplete")
	registry = DatasetRegistry(
		registry_path,
		tenant_id=str(approval_snapshot.get("tenant_id", "")),
		initialize=False,
	)
	ledger_records = registry.document_disposition_history(run_id=run_id)
	ledger_by_item = {item["item_id"]: item for item in ledger_records}
	if set(ledger_by_item) != set(dispositions_by_item):
		raise ValueError("Prepared dataset dispositions do not match the registry ledger")
	for item_id, item in dispositions_by_item.items():
		ledger = ledger_by_item[item_id]
		if any(
			item.get(field) != ledger.get(ledger_field)
			for field, ledger_field in (
				("disposition_id", "disposition_id"),
				("document_id", "document_id"),
				("status", "status"),
				("reason", "reason"),
				("source_file_sha256", "source_file_sha256"),
				("processed_sha256", "processed_sha256"),
			)
		):
			raise ValueError("Prepared dataset disposition does not match the registry ledger")
	approved_docs = [item for item in manifest.get("documents", []) if item.get("status") == "accepted"]
	if not approved_docs:
		raise ValueError("Prepared dataset has no accepted documents")
	approved_source_ids = set()
	for item in approved_docs:
		if item.get("approval_status") not in (
			"APPROVED_FOR_TRAINING", "APPROVED_WITH_CONDITIONS"
		):
			raise ValueError("Prepared dataset contains a document without three-authority approval")
		decisions = item.get("authority_approvals")
		if not isinstance(decisions, list) or len(decisions) != 3:
			raise ValueError("Prepared dataset must preserve all three authority decisions")
		by_role = {
			decision.get("authority_role"): decision
			for decision in decisions if isinstance(decision, dict)
		}
		expected_roles = {
			"Data Compliance Officer",
			"Approved Mental Health Professional",
			"Chief Executive Officer",
		}
		if set(by_role) != expected_roles:
			raise ValueError("Prepared dataset contains missing or duplicate authority decisions")
		for decision in by_role.values():
			if (
				decision.get("decision") not in (
					"APPROVED_FOR_TRAINING", "APPROVED_WITH_CONDITIONS"
				)
				or not isinstance(decision.get("identity"), str) or not decision["identity"].strip()
				or not isinstance(decision.get("decided_at"), str) or not decision["decided_at"].strip()
				or not isinstance(decision.get("rationale"), str) or not decision["rationale"].strip()
			):
				raise ValueError("Prepared dataset contains an incomplete authority decision")
			if decision["decision"] == "APPROVED_WITH_CONDITIONS" and not decision.get("conditions"):
				raise ValueError("Conditional authority approval has no recorded conditions")
		if not isinstance(item.get("source_file_sha256"), str) or not re.fullmatch(
			r"[0-9a-f]{64}", item["source_file_sha256"]
		):
			raise ValueError("Prepared document is missing its source-file checksum")
		approved_source_ids.add(item.get("source_id"))
	sources = {source.get("source_id"): source for source in manifest.get("source_inventory", [])}
	snapshot_documents = approval_snapshot.get("documents")
	if not isinstance(snapshot_documents, dict) or not snapshot_documents:
		raise ValueError("Prepared dataset approval snapshot has no document records")
	snapshot_source_ids = {
		item["source"]["source_id"] for item in snapshot_documents.values()
	}
	if not snapshot_source_ids.issubset(sources):
		raise ValueError("Prepared dataset approval snapshot references a missing source inventory record")
	for source_id in snapshot_source_ids:
		source = sources[source_id]
		live_source = next(
			item["source"] for item in snapshot_documents.values()
			if item["source"]["source_id"] == source_id
		)
		if (
			source.get("commercial_ml_training_permission")
			!= _permission_value(live_source["commercial_ml_training_permission"])
			or source.get("ai_training_permission")
			!= _permission_value(live_source["ai_training_permission"])
			or source.get("license_name") != live_source["license_name"]
			or source.get("license_version") != live_source["license_version"]
			or source.get("license_identifier") != live_source["license_identifier"]
			or source.get("license_url") != live_source["license_url"]
			or source.get("license_text_path") != live_source["license_text_path"]
			or source.get("license_text_sha256") != live_source["license_text_sha256"]
			or source.get("license_verification_status") != "verified"
			or source.get("license_verification_status")
			!= live_source["license_verification_status"]
			or source.get("license_review_id") != live_source["license_review_id"]
			or source.get("dataset_name") != live_source["dataset_name"]
			or source.get("source_url") != live_source["source_url"]
			or source.get("commercial_use_permission")
			!= _permission_value(live_source["commercial_use_permission"])
			or source.get("modification_permission")
			!= _permission_value(live_source["modification_permission"])
			or source.get("redistribution_permission")
			!= _permission_value(live_source["redistribution_permission"])
			or source.get("source_type") != live_source["source_type"]
			or source.get("privacy_activity_id") != live_source["privacy_activity_id"]
			or source.get("dataset_class") != live_source["dataset_class"]
			or source.get("source_quality_score") != live_source["source_quality_score"]
			or source.get("source_quality_review_id") != live_source["source_quality_review_id"]
		):
			raise ValueError("Prepared source inventory differs from its approval snapshot")
		if source.get("dataset_class") == SYNTHETIC_TOKENIZER_DATASET_CLASS and any(
			source.get(field) != live_source.get(field)
			for field in ("synthetic_provenance", "synthetic_quality_assessment")
		):
			raise ValueError("Prepared synthetic source metadata differs from its approval snapshot")
	approved_source_document_ids = {
		item.get("source_document_id", item["document_id"]) for item in approved_docs
	}
	if not approved_source_document_ids.issubset(snapshot_documents):
		raise ValueError("Prepared accepted documents are missing from the approval snapshot")
	for item in approved_docs:
		source_document_id = item.get("source_document_id", item["document_id"])
		current_entry = snapshot_documents[source_document_id]
		current = current_entry["document"]
		source = sources.get(item.get("source_id"))
		if source is None or any(
			item.get(field) != source.get(field)
			for field in (
				"license_name", "license_version", "license_identifier", "license_url",
				"license_text_path", "license_text_sha256", "license_verification_status",
				"license_review_id", "commercial_use_permission", "modification_permission",
				"redistribution_permission", "commercial_ml_training_permission",
				"ai_training_permission",
				"dataset_class", "source_quality_score", "source_quality_review_id",
			)
		):
			raise ValueError("Prepared document licence metadata differs from its source inventory")
		if (
			item.get("source_id") != current["source_id"]
			or item.get("source_file_sha256") != current["document_sha256"]
			or item.get("approval_status") != current_entry["approval"]["status"]
			or item.get("authority_approvals") != current_entry["approval"]["authority_decisions"]
		):
			raise ValueError("Prepared document provenance differs from its approval snapshot")
	for source_id in approved_source_ids:
		source = sources.get(source_id, {})
		if source.get("ai_training_permission") is False:
			raise ValueError("Prepared dataset includes an explicit AI-training restriction")
	tokenizer_metadata = manifest.get("tokenizer", {})
	if tokenizer_metadata.get("type") != "sentencepiece" or tokenizer_metadata.get("dataset_version") != manifest["dataset_version"]:
		raise ValueError("Dataset has no matching SentencePiece tokenizer")
	if tokenizer_metadata.get("training_corpus_sha256") != manifest["file_sha256"].get("train.jsonl"):
		raise ValueError("Tokenizer was not trained on this dataset's training split")
	splits: dict[str, set[str]] = {"train": set(), "validation": set()}
	seen_record_ids: set[str] = set()
	seen_text_hashes: set[str] = set()
	for split_name, group_ids in splits.items():
		with (dataset_dir / f"{split_name}.jsonl").open(encoding="utf-8") as stream:
			for line_number, line in enumerate(stream, start=1):
				record = json.loads(line)
				if not isinstance(record, dict) or not isinstance(record.get("text"), str):
					raise TypeError(f"Invalid {split_name} record at line {line_number}")
				if pii_findings(record["text"]) or sensitive_data_findings(record["text"]):
					raise ValueError(
						f"Privacy screening failed for prepared {split_name} record at line {line_number}")
				if poisoning_findings(record["text"]):
					raise ValueError(
						f"Poisoning screening failed for prepared {split_name} record at line {line_number}")
				document_id = record.get("source_document_id")
				group_id = record.get("split_group_id")
				if not isinstance(document_id, str) or document_id not in snapshot_documents:
					raise ValueError(f"Record has no approved source-document mapping in {split_name} at line {line_number}")
				snapshot_document = snapshot_documents[document_id]["document"]
				registered_metadata = json.loads(snapshot_document.get("metadata_json") or "{}")
				expected_group_id = registered_metadata.get("split_group_id", document_id)
				if not isinstance(expected_group_id, str) or group_id != expected_group_id:
					raise ValueError(f"Record split group differs from registry in {split_name} at line {line_number}")
				if group_assignments.get(group_id) != split_name:
					raise ValueError(f"Record split group assignment mismatch in {split_name} at line {line_number}")
				if record.get("source_id") != snapshot_document["source_id"]:
					raise ValueError(f"Record source does not match approval snapshot in {split_name} at line {line_number}")
				if record.get("source_file_sha256") != snapshot_document["document_sha256"]:
					raise ValueError(f"Record source checksum does not match registry in {split_name} at line {line_number}")
				record_id = record.get("document_id")
				if not isinstance(record_id, str) or record_id in seen_record_ids:
					raise ValueError(f"Duplicate or missing prepared record ID in {split_name} at line {line_number}")
				seen_record_ids.add(record_id)
				if document_digest(record["text"]) != record.get("processed_sha256"):
					raise ValueError(f"Document checksum mismatch in {split_name} at line {line_number}")
				if record["processed_sha256"] in seen_text_hashes:
					raise ValueError(f"Exact duplicate appears in prepared splits at line {line_number}")
				seen_text_hashes.add(record["processed_sha256"])
				record_status = record.get("approval_status")
				snapshot_approval = approval_snapshot["documents"][document_id]["approval"]
				if (
					record_status != snapshot_approval["status"]
					or record_status not in (
						"APPROVED_FOR_TRAINING", "APPROVED_WITH_CONDITIONS"
					)
					or record.get("authority_approvals") != snapshot_approval["authority_decisions"]
				):
					raise ValueError(f"Record approval does not permit tokenizer fitting in {split_name} at line {line_number}")
				group_ids.add(group_id)
	if splits["train"] & splits["validation"]:
		raise ValueError("Source documents leak across train/validation splits")
	if (
		manifest.get("counts", {}).get("test_records", 0) < 1
		or "test" not in group_assignments.values()
	):
		raise ValueError("Prepared dataset has no locked test split")
	verify_prepared_approvals(manifest)
	return manifest


def load_prepared_split(dataset_dir: Path, split_name: str) -> list[str]:
	if split_name not in ("train", "validation", "test"):
		raise ValueError("split_name must be train, validation, or test")
	if split_name == "test":
		raise ValueError("The test split is locked; use the authorized evaluation workflow")
	verify_prepared_dataset(dataset_dir)
	try:
		from datasets import load_from_disk
	except ImportError as exc:
		raise RuntimeError("Install pamha-core[corpus] to load prepared Hugging Face Datasets") from exc
	dataset = load_from_disk(str(dataset_dir / "hf_dataset"))[split_name]
	return list(dataset["text"])
