from __future__ import annotations

import hashlib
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

from .. import __version__
from ..tokenizer import make_tokenizer
from .cleaning import (
	clean_text,
	document_digest,
	identify_language,
	near_duplicate_pairs,
	pii_findings,
	quality_findings,
	redact_pii,
	sensitive_data_findings,
)
from .extractors import extract_documents
from .registry import CATEGORIES, DatasetRegistry
from .splitting import split_document_groups

HEALTH_CATEGORIES = set(CATEGORIES) - {"general_language"}
PREPARED_SCHEMA_VERSION = 3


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


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
	with path.open("w", encoding="utf-8", newline="\n") as stream:
		for record in records:
			stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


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


def _check_approval(document: dict[str, Any]) -> str | None:
	if document["approval_status"] != "approved":
		return f"approval_status_{document['approval_status']}"
	if document["commercial_ml_training_permission"] != 1:
		return "commercial_training_permission_not_explicit"
	if document["ai_training_permission"] != 1:
		return "ai_training_permission_not_explicit"
	if not document["evidence_ref"] or not document["evidence_sha256"]:
		return "approval_evidence_missing"
	try:
		details = json.loads(document["review_details"])
	except json.JSONDecodeError:
		return "approval_review_record_invalid"
	if not isinstance(details, dict):
		return "approval_review_record_invalid"
	required_checks = ("copyright_and_ownership", "license_compatibility",
					   "commercial_training_permission", "ai_training_permission",
					   "attribution_requirements",
					   "modification_and_redistribution", "privacy_and_data_protection",
					   "private_user_content_excluded", "minors_personal_information_excluded")
	if any(details.get(check) is not True for check in required_checks):
		return "approval_review_checks_incomplete"
	if (details.get("public_domain_verified") is not True
		and details.get("public_domain_verified") is not False):
		return "public_domain_status_review_missing"
	public_domain_notes = details.get("public_domain_verification_notes", "")
	if details.get("public_domain_verified") and (
		not isinstance(public_domain_notes, str) or not public_domain_notes.strip()
	):
		return "public_domain_review_notes_missing"
	if document["source_type"] == "public_domain" and (
		details.get("public_domain_verified") is not True
		or not document["public_domain_jurisdiction"]
		or not document["public_domain_verification"]
	):
		return "jurisdiction_specific_public_domain_review_incomplete"
	if not document["reviewer"] or not document["reviewed_at"]:
		return "approval_reviewer_or_date_missing"
	return None


def _approval_fields(document: dict[str, Any]) -> dict[str, Any]:
	return {
		"approval_status": document["approval_status"],
		"approval_reviewer": document["reviewer"],
		"approval_reviewed_at": document["reviewed_at"],
		"approval_expires_at": document["approval_expires_at"],
		"approval_evidence_ref": document["evidence_ref"],
		"approval_evidence_sha256": document["evidence_sha256"],
		"approval_review_details": json.loads(document["review_details"] or "{}"),
	}


def _permission_value(value: int | None) -> bool | None:
	return None if value is None else bool(value)


def prepare_corpus(registry_path: Path, output_root: Path, *, tenant_id: str, dataset_name: str,
				   seed: int = 42, validation_fraction: float = 0.1, test_fraction: float = 0.1,
				   vocab_size: int = 21255, min_characters: int = 80,
				   near_duplicate_threshold: float = 0.9, dataset_version: str | None = None,
				   category_limits: dict[str, int] | None = None,
				   pii_action: str = "quarantine") -> Path:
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
		"tokenizer_training_split": "train only", "tokenizer_algorithm": "SentencePiece BPE",
	}
	registry = DatasetRegistry(registry_path, tenant_id=tenant_id)
	output_root = output_root.resolve()
	output_root.mkdir(parents=True, exist_ok=True)
	tenant_scope = hashlib.sha256(registry.tenant_id.encode("utf-8")).hexdigest()[:32]
	tenant_output = output_root / tenant_scope
	tenant_output.mkdir(exist_ok=True)
	run_id = str(uuid.uuid4())
	run_dir = tenant_output / ".preparation-runs"
	run_dir.mkdir(exist_ok=True)
	approved = {item["document_id"] for item in registry.approved_documents()}
	documents = registry.all_documents()
	registered_by_id = {item["document_id"]: item for item in documents}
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
	rejected_count = quarantined_count = duplicate_count = failed_count = 0

	for registered in documents:
		document_id = registered["document_id"]
		source_inventory.setdefault(registered["source_id"], {
			"source_id": registered["source_id"], "dataset_name": registered["dataset_name"],
			"original_source": registered["original_source"], "publisher": registered["publisher"],
			"source_url": registered["source_url"], "author_rightsholder": registered["author_rightsholder"],
			"license_name": registered["license_name"], "license_version": registered["license_version"],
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
		})
		if document_id not in selected_document_ids:
			reason = "category_excluded_by_composition_limit"
			registry.record_processing(document_id, run_id, "rejected", reason)
			rejected_count += 1
			outcomes[document_id] = {"document_id": document_id, "document_name": registered["document_name"],
				"source_id": registered["source_id"], "status": "rejected", "reason": reason}
			continue
		approval_issue = _check_approval(registered) if document_id in approved else f"approval_status_{registered['approval_status']}"
		if approval_issue:
			registry.record_processing(document_id, run_id, "rejected", approval_issue)
			rejected_count += 1
			outcomes[document_id] = {"document_id": document_id, "document_name": registered["document_name"],
				"source_id": registered["source_id"], "status": "rejected", "reason": approval_issue}
			continue
		if registered["category"] in HEALTH_CATEGORIES and registered["health_content_review_status"] != "approved":
			reason = "health_content_requires_subject_matter_review"
			registry.record_processing(document_id, run_id, "quarantined", reason)
			quarantined_count += 1
			outcomes[document_id] = {"document_id": document_id, "document_name": registered["document_name"],
				"source_id": registered["source_id"], "status": "quarantined", "reason": reason}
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
				row_records.append({
					"document_id": f"{document_id}:{record_index}", "source_document_id": document_id,
					"document_name": name, "source_id": registered["source_id"],
					"dataset_name": registered["dataset_name"], "original_source": registered["original_source"],
					"publisher": registered["publisher"], "source_url": registered["source_url"],
					"author_rightsholder": registered["author_rightsholder"],
					"date_acquired": registered["date_acquired"],
					"source_file_sha256": registered["document_sha256"],
					"source_type": registered["source_type"], "acquisition_method": registered["acquisition_method"],
					"license_name": registered["license_name"], "license_version": registered["license_version"],
					"commercial_ml_training_permission": _permission_value(
						registered["commercial_ml_training_permission"]),
					"ai_training_permission": _permission_value(registered["ai_training_permission"]),
					"public_domain_jurisdiction": registered["public_domain_jurisdiction"],
					"public_domain_verification": registered["public_domain_verification"],
					"modification_restrictions": registered["modification_restrictions"],
					"redistribution_restrictions": registered["redistribution_restrictions"],
					"attribution_requirements": registered["attribution_requirements"],
					"category": registered["category"], "language": language, "text": text,
					"processed_sha256": processed_hash, "pii_redacted_types": redacted_types,
				})
				row_records[-1].update(_approval_fields(registered))
				outcomes[f"{document_id}:{record_index}"] = {
					"document_id": f"{document_id}:{record_index}", "source_document_id": document_id,
					"document_name": name, "source_id": registered["source_id"], "status": "accepted",
					"processed_sha256": processed_hash, "source_file_sha256": registered["document_sha256"],
					"language": language, "category": registered["category"],
					"source_type": registered["source_type"], "acquisition_method": registered["acquisition_method"],
					"original_source": registered["original_source"], "source_url": registered["source_url"],
					"publisher": registered["publisher"], "author_rightsholder": registered["author_rightsholder"],
					"date_acquired": registered["date_acquired"],
					"license_name": registered["license_name"], "license_version": registered["license_version"],
					"public_domain_jurisdiction": registered["public_domain_jurisdiction"],
					"public_domain_verification": registered["public_domain_verification"],
					"modification_restrictions": registered["modification_restrictions"],
					"redistribution_restrictions": registered["redistribution_restrictions"],
					"attribution_requirements": registered["attribution_requirements"],
					"commercial_ml_training_permission": _permission_value(
						registered["commercial_ml_training_permission"]),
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
		except Exception as exc:
			failed_count += 1
			registry.record_processing(document_id, run_id, "failed", f"{type(exc).__name__}: {exc}")
			outcomes[document_id] = {"document_id": document_id, "document_name": registered["document_name"],
				"source_id": registered["source_id"], "status": "failed",
				"reason": f"{type(exc).__name__}: {exc}"}

	near_duplicates = near_duplicate_pairs([item["text"] for item in row_records], near_duplicate_threshold)
	near_duplicate_indices = set(near_duplicates)
	for index, earlier in near_duplicates.items():
		record = row_records[index]
		record["_quarantine_reason"] = f"near_duplicate_of:{row_records[earlier]['document_id']}"
		outcomes[record["document_id"]].update({"status": "quarantined", "reason": record["_quarantine_reason"]})
		quarantined_count += 1
	accepted = [record for index, record in enumerate(row_records) if index not in near_duplicate_indices]
	for item in row_records:
		item.update(_approval_fields(registered_by_id[item["source_document_id"]]))
	assignments: dict[str, str] = {}
	try:
		assignments = split_document_groups(
			[item["source_document_id"] for item in accepted], validation_fraction, test_fraction, seed)
	except ValueError as exc:
		failure = {"run_id": run_id, "status": "failed", "counts": {
			"registered_documents": len(documents), "accepted_documents": len(accepted),
			"rejected_documents": rejected_count, "quarantined_documents": quarantined_count,
			"duplicates": duplicate_count, "failed_documents": failed_count},
			"processing_configuration": processing_configuration,
			"errors": [str(exc)], "documents": list(outcomes.values())}
		_write_report(run_dir / run_id, failure)
		raise
	for item in accepted:
		item["assigned_split"] = assignments[item["source_document_id"]]
		outcomes[item["document_id"]]["assigned_split"] = item["assigned_split"]
	for source_document_id, split_name in assignments.items():
		registry.record_processing(source_document_id, run_id, "accepted", "accepted after screening",
							  assigned_split=split_name)
	for source_document_id in {item["source_document_id"] for item in row_records} - set(assignments):
		registry.record_processing(source_document_id, run_id, "quarantined", "all records were near duplicates")
		if source_document_id in outcomes:
			outcomes[source_document_id].update({"status": "quarantined", "reason": "all records were near duplicates"})
	for outcome in outcomes.values():
		parent_id = outcome.get("source_document_id", outcome["document_id"].split(":", 1)[0])
		if parent_id in registered_by_id:
			registered = registered_by_id[parent_id]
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
				"commercial_ml_training_permission": _permission_value(
					registered["commercial_ml_training_permission"]),
				"ai_training_permission": _permission_value(registered["ai_training_permission"]),
				"public_domain_jurisdiction": registered["public_domain_jurisdiction"],
				"public_domain_verification": registered["public_domain_verification"],
				"modification_restrictions": registered["modification_restrictions"],
				"redistribution_restrictions": registered["redistribution_restrictions"],
				"attribution_requirements": registered["attribution_requirements"],
				"category": registered["category"],
			})
			outcome.update(_approval_fields(registered))

	version_payload = {
		"tenant_scope": tenant_scope, "dataset_name": dataset_name, "seed": seed,
		"fractions": [validation_fraction, test_fraction],
		"min_characters": min_characters, "near_duplicate_threshold": near_duplicate_threshold,
		"category_limits": category_limits, "pii_action": pii_action,
		"source_and_review_records": sorted(_canonical_digest({
			field: item.get(field) for field in (
				"document_id", "source_id", "document_sha256", "dataset_name", "original_source",
				"source_url", "publisher", "author_rightsholder", "license_name", "license_version",
				"commercial_ml_training_permission", "ai_training_permission", "acquisition_method",
				"source_type", "public_domain_jurisdiction", "public_domain_verification",
				"modification_restrictions", "redistribution_restrictions", "attribution_requirements",
				"date_acquired", "category", "approval_status", "reviewed_at", "reviewer",
				"evidence_ref", "evidence_sha256", "review_details", "approval_expires_at",
			)
		}) for item in documents),
		"accepted": sorted((item["document_id"], item["processed_sha256"], item["assigned_split"])
						   for item in accepted),
		"software": {"python": platform.python_version(), "pamha_core": __version__,
					 "datasets": _package_version("datasets"), "sentencepiece": _package_version("sentencepiece")},
	}
	version_digest = _canonical_digest(version_payload)
	resolved_version = dataset_version or f"v3-{version_digest[:16]}"
	if not re.fullmatch(r"[A-Za-z0-9._-]+", resolved_version):
		raise ValueError("dataset_version may only contain letters, numbers, dot, underscore, and hyphen")
	final_dir = tenant_output / resolved_version
	if final_dir.exists():
		raise FileExistsError(f"Dataset version already exists: {final_dir}")
	staging = Path(tempfile.mkdtemp(prefix=f".{resolved_version}-", dir=tenant_output))
	try:
		by_split: dict[str, list[dict[str, Any]]] = {"train": [], "validation": [], "test": []}
		for item in accepted:
			by_split[item["assigned_split"]].append(item)
		for split_name, split_records in by_split.items():
			_write_jsonl(staging / f"{split_name}.jsonl", split_records)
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
		hf_dataset = DatasetDict({name: Dataset.from_list(records) for name, records in by_split.items()})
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
			"duplicates": duplicate_count + len(near_duplicates),
			"failed_source_documents": failed_count,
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
			"duplicates": duplicate_count + len(near_duplicates), "failed_source_documents": failed_count},
			"processing_configuration": processing_configuration,
			"errors": [f"{type(exc).__name__}: {exc}"], "documents": list(outcomes.values())}
		_write_report(run_dir / run_id, failure)
		raise


def verify_prepared_dataset(dataset_dir: Path) -> dict[str, Any]:
	dataset_dir = dataset_dir.resolve(strict=True)
	manifest_path = dataset_dir / "dataset_manifest.json"
	manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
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
	if claimed_manifest_hash != _canonical_digest(unsigned):
		raise ValueError("Dataset manifest checksum mismatch")
	if not manifest.get("dataset_version") or not manifest.get("dataset_identity"):
		raise ValueError("Dataset version/identity is missing")
	for relative, expected_hash in manifest.get("file_sha256", {}).items():
		path = (dataset_dir / relative).resolve()
		if not path.is_relative_to(dataset_dir) or not path.is_file():
			raise ValueError(f"Required dataset file is missing or unsafe: {relative}")
		if _sha256_file(path) != expected_hash:
			raise ValueError(f"Dataset checksum mismatch: {relative}")
	if not all(manifest.get("file_sha256", {}).get(name) for name in (
		"train.jsonl", "validation.jsonl", "test.jsonl", "tokenizer/tokenizer.json", "tokenizer/tokenizer.model")):
		raise ValueError("Prepared dataset is missing split or tokenizer checksums")
	approved_docs = [item for item in manifest.get("documents", []) if item.get("status") == "accepted"]
	if not approved_docs:
		raise ValueError("Prepared dataset has no accepted documents")
	approved_source_ids = set()
	checks = ("copyright_and_ownership", "license_compatibility", "commercial_training_permission",
			  "ai_training_permission",
			  "attribution_requirements", "modification_and_redistribution", "privacy_and_data_protection",
			  "private_user_content_excluded", "minors_personal_information_excluded")
	for item in approved_docs:
		if item.get("approval_status") != "approved" or not item.get("approval_evidence_ref") or not item.get("approval_evidence_sha256"):
			raise ValueError("Prepared dataset contains a document without recorded approval evidence")
		if any(item.get("approval_review_details", {}).get(check) is not True for check in checks):
			raise ValueError("Prepared dataset contains incomplete legal/privacy review")
		if not isinstance(item.get("source_file_sha256"), str) or not re.fullmatch(
			r"[0-9a-f]{64}", item["source_file_sha256"]
		):
			raise ValueError("Prepared document is missing its source-file checksum")
		public_domain_verified = item.get("approval_review_details", {}).get("public_domain_verified")
		if public_domain_verified is not True and public_domain_verified is not False:
			raise ValueError("Prepared document is missing its public-domain status review")
		approved_source_ids.add(item.get("source_id"))
	sources = {source.get("source_id"): source for source in manifest.get("source_inventory", [])}
	for source_id in approved_source_ids:
		source = sources.get(source_id, {})
		if source.get("commercial_ml_training_permission") is not True:
			raise ValueError("Prepared dataset contains a source without explicit commercial training permission")
		if source.get("ai_training_permission") is not True:
			raise ValueError("Prepared dataset contains a source without explicit AI-training permission")
		if source.get("source_type") == "public_domain" and (
			not source.get("public_domain_jurisdiction")
			or not source.get("public_domain_verification")
		):
			raise ValueError("Prepared dataset contains an unverified public-domain source")
		if source.get("source_type") == "public_domain":
			for item in approved_docs:
				if item.get("source_id") == source_id and (
					item.get("approval_review_details", {}).get("public_domain_verified") is not True
					or not item.get("approval_review_details", {}).get("public_domain_verification_notes")
				):
					raise ValueError("Prepared public-domain document lacks jurisdiction-specific review")
	tokenizer_metadata = manifest.get("tokenizer", {})
	if tokenizer_metadata.get("type") != "sentencepiece" or tokenizer_metadata.get("dataset_version") != manifest["dataset_version"]:
		raise ValueError("Dataset has no matching SentencePiece tokenizer")
	if tokenizer_metadata.get("training_corpus_sha256") != manifest["file_sha256"].get("train.jsonl"):
		raise ValueError("Tokenizer was not trained on this dataset's training split")
	splits: dict[str, set[str]] = {"train": set(), "validation": set(), "test": set()}
	for split_name, group_ids in splits.items():
		with (dataset_dir / f"{split_name}.jsonl").open(encoding="utf-8") as stream:
			for line_number, line in enumerate(stream, start=1):
				record = json.loads(line)
				if not isinstance(record.get("text"), str) or not record.get("source_document_id"):
					raise ValueError(f"Invalid {split_name} record at line {line_number}")
				if document_digest(record["text"]) != record.get("processed_sha256"):
					raise ValueError(f"Document checksum mismatch in {split_name} at line {line_number}")
				if record.get("approval_status") != "approved":
					raise ValueError(f"Non-approved record found in {split_name} at line {line_number}")
				group_ids.add(record["source_document_id"])
	if splits["train"] & splits["validation"] or splits["train"] & splits["test"] or splits["validation"] & splits["test"]:
		raise ValueError("Source documents leak across train/validation/test splits")
	return manifest


def load_prepared_split(dataset_dir: Path, split_name: str) -> list[str]:
	if split_name not in ("train", "validation", "test"):
		raise ValueError("split_name must be train, validation, or test")
	verify_prepared_dataset(dataset_dir)
	try:
		from datasets import load_from_disk
	except ImportError as exc:
		raise RuntimeError("Install pamha-core[corpus] to load prepared Hugging Face Datasets") from exc
	dataset = load_from_disk(str(dataset_dir / "hf_dataset"))[split_name]
	return list(dataset["text"])
