from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import os
import shutil
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

from .cleaning import (
	clean_text,
	pii_findings,
	poisoning_findings,
	quality_findings,
	sensitive_data_findings,
)
from .registry import DatasetRegistry


def _sha256_file(path: Path) -> str:
	digest = hashlib.sha256()
	with path.open("rb") as stream:
		for chunk in iter(lambda: stream.read(1024 * 1024), b""):
			digest.update(chunk)
	return digest.hexdigest()


def _catalog(path: Path) -> dict[str, Any]:
	value = json.loads(path.read_text(encoding="utf-8"))
	if not isinstance(value, dict) or value.get("schema_version") != 1:
		raise ValueError("Specialized dataset catalog must be a version 1 JSON object")
	if not isinstance(value.get("datasets"), list) or not value["datasets"]:
		raise ValueError("Specialized dataset catalog must contain datasets")
	return value


def _workspace_path(workspace_root: Path, relative: str) -> Path:
	path = Path(relative)
	if path.is_absolute():
		raise ValueError(f"Catalog paths must be relative to the workspace: {relative}")
	resolved_root = workspace_root.resolve()
	resolved = (resolved_root / path).resolve()
	if not resolved.is_relative_to(resolved_root):
		raise ValueError(f"Catalog path escapes the workspace: {relative}")
	return resolved


def _extract_archive(
	archive_path: Path,
	target_directory: Path,
	*,
	expected_files: set[str],
	max_files: int,
	max_uncompressed_bytes: int,
) -> None:
	if not archive_path.is_file():
		raise FileNotFoundError(f"Dataset archive is missing: {archive_path}")
	target_directory.parent.mkdir(parents=True, exist_ok=True)
	with zipfile.ZipFile(archive_path) as archive:
		entries = [entry for entry in archive.infolist() if not entry.is_dir()]
		if len(entries) > max_files or sum(entry.file_size for entry in entries) > max_uncompressed_bytes:
			raise ValueError("Dataset archive exceeds configured file-count or expanded-size limits")
		names = set()
		for entry in entries:
			name = entry.filename
			path = PurePosixPath(name)
			if (
				path.is_absolute()
				or path.as_posix() != name
				or ".." in path.parts
				or ":" in name
				or "\\" in name
				or (entry.external_attr >> 16) & 0o170000 == 0o120000
				or entry.flag_bits & 0x1
			):
				raise ValueError(f"Unsafe or unsupported dataset archive entry: {name!r}")
			names.add(name)
		if len(names) != len(entries) or names != expected_files:
			raise ValueError("Dataset archive entries do not match the catalog inventory")

		if target_directory.exists():
			actual_files = {
				path.relative_to(target_directory).as_posix()
				for path in target_directory.rglob("*")
				if path.is_file()
			}
			if actual_files != expected_files:
				raise FileExistsError(f"Existing extraction differs from archive inventory: {target_directory}")
			for entry in entries:
				extracted = target_directory.joinpath(*PurePosixPath(entry.filename).parts)
				if extracted.stat().st_size != entry.file_size:
					raise ValueError(f"Extracted file size mismatch: {extracted}")
				with archive.open(entry) as source, extracted.open("rb") as destination:
					source_hash = hashlib.sha256()
					destination_hash = hashlib.sha256()
					while source_chunk := source.read(1024 * 1024):
						source_hash.update(source_chunk)
					while destination_chunk := destination.read(1024 * 1024):
						destination_hash.update(destination_chunk)
					if source_hash.digest() != destination_hash.digest():
						raise ValueError(f"Extracted file checksum mismatch: {extracted}")
			return

		with tempfile.TemporaryDirectory(prefix=".pamha-extract-", dir=target_directory.parent) as temporary:
			staging = Path(temporary) / "extracted"
			staging.mkdir()
			for entry in entries:
				extracted = staging.joinpath(*PurePosixPath(entry.filename).parts)
				extracted.parent.mkdir(parents=True, exist_ok=True)
				with archive.open(entry) as source, extracted.open("xb") as destination:
					shutil.copyfileobj(source, destination, length=1024 * 1024)
				if extracted.stat().st_size != entry.file_size:
					raise ValueError(f"Extraction size mismatch: {entry.filename}")
			os.replace(staging, target_directory)


def _source_records(path: Path, source: dict[str, Any]) -> Iterator[tuple[int, dict[str, Any]]]:
	record_format = source["format"]
	if record_format == "csv":
		with path.open("r", encoding="utf-8-sig", newline="") as stream:
			reader = csv.DictReader(stream)
			if not reader.fieldnames:
				raise ValueError(f"CSV has no header: {path}")
			for index, row in enumerate(reader, start=1):
				if None in row or any(value is None for value in row.values()):
					row["__invalid_record__"] = True
				yield index, row
		return
	if record_format == "json":
		value = json.loads(path.read_text(encoding="utf-8-sig"))
		if source["transform"] == "intent_catalog":
			if not isinstance(value, dict) or not isinstance(value.get("intents"), list):
				raise ValueError(f"Intent JSON must contain an intents array: {path}")
			records = value["intents"]
		elif isinstance(value, list):
			records = value
		else:
			raise ValueError(f"Expected a JSON array for {source['path']}")
		for index, record in enumerate(records, start=1):
			if not isinstance(record, dict):
				yield index, {"__invalid_record__": True}
			else:
				yield index, record
		return
	raise ValueError(f"Unsupported specialized source format: {record_format}")


def _string(record: dict[str, Any], field: str) -> str:
	value = record.get(field)
	return value.strip() if isinstance(value, str) else ""


def _normalise(record: dict[str, Any], transform: str) -> tuple[dict[str, Any] | None, list[str], str | None]:
	if record.get("__invalid_record__"):
		return None, [], "invalid_record_shape"
	if transform in ("messages_input_output", "messages_question_answer", "messages_instruction_input_output"):
		fields = ("input", "output") if transform != "messages_question_answer" else ("question", "answer")
		user_text, assistant_text = (_string(record, field) for field in fields)
		if not user_text or not assistant_text:
			return None, [], "missing_required_text"
		messages = []
		if transform == "messages_instruction_input_output":
			instruction = _string(record, "instruction")
			if instruction:
				messages.append({"role": "system", "content": clean_text(instruction)})
		messages.extend((
			{"role": "user", "content": clean_text(user_text)},
			{"role": "assistant", "content": clean_text(assistant_text)},
		))
		return {"task_type": "conversation", "messages": messages}, [item["content"] for item in messages], None
	if transform == "utterance_classification":
		text = clean_text(_string(record, "text"))
		if not text:
			return None, [], "missing_required_text"
		return {
			"task_type": "utterance_classification",
			"text": text,
			"labels": {key: _string(record, key) for key in ("emotion", "act", "topic")},
		}, [text], None
	if transform == "text_classification":
		text = clean_text(_string(record, "text"))
		if not text:
			return None, [], "missing_required_text"
		return {
			"task_type": "text_classification",
			"text": text,
			"label": _string(record, "label"),
			"source": _string(record, "source"),
		}, [text], None
	if transform == "mixed_text":
		text = clean_text(_string(record, "text"))
		if not text:
			return None, [], "missing_text_content"
		return {
			"task_type": "unlabeled_or_mixed_text",
			"text": text,
			"label": _string(record, "label"),
			"class": _string(record, "class"),
			"source": _string(record, "source"),
		}, [text], None
	if transform == "intent_catalog":
		patterns = record.get("patterns")
		responses = record.get("responses")
		if (
			not _string(record, "tag")
			or not isinstance(patterns, list)
			or not isinstance(responses, list)
			or not patterns
			or not responses
		):
			return None, [], "missing_patterns_or_responses"
		if any(not isinstance(item, str) for item in patterns + responses):
			return None, [], "invalid_pattern_or_response"
		texts = [clean_text(item) for item in patterns + responses]
		if any(not item for item in texts):
			return None, [], "empty_pattern_or_response"
		pattern_count = len(patterns)
		return {
			"task_type": "intent_catalog",
			"intent": _string(record, "tag"),
			"patterns": texts[:pattern_count],
			"responses": texts[pattern_count:],
		}, texts, None
	raise ValueError(f"Unsupported transform: {transform}")


def _candidate_text_parts(record: dict[str, Any]) -> list[str]:
	messages = record.get("messages")
	if isinstance(messages, list):
		return [
			item["content"] for item in messages
			if isinstance(item, dict) and isinstance(item.get("content"), str)
		]
	if isinstance(record.get("text"), str):
		return [record["text"]]
	if isinstance(record.get("patterns"), list) and isinstance(record.get("responses"), list):
		return [
			item for item in (*record["patterns"], *record["responses"])
			if isinstance(item, str)
		]
	raise ValueError("Specialized candidate has no recognized text fields")


def _payload_digest(payload: dict[str, Any]) -> str:
	encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
	return hashlib.sha256(encoded.casefold().encode("utf-8")).hexdigest()


def _register_sources(
	catalog: dict[str, Any], workspace_root: Path, registry: DatasetRegistry,
) -> dict[str, dict[str, str]]:
	existing = registry.all_documents()
	registered: dict[str, dict[str, str]] = {}
	for dataset in catalog["datasets"]:
		dataset_name = dataset["dataset_name"]
		raw_paths = {
			_workspace_path(workspace_root, relative): relative
			for relative in dataset["raw_files"]
		}
		matching = [item for item in existing if item["dataset_name"] == dataset_name]
		by_path = {Path(item["raw_path"]).resolve(): item for item in matching}
		if matching:
			if set(by_path) != set(raw_paths):
				raise ValueError(f"Registry documents do not match catalog inventory for {dataset_name}")
			for path in raw_paths:
				if not path.is_file() or _sha256_file(path) != by_path[path]["document_sha256"]:
					raise ValueError(f"Registered raw document changed: {path}")
			registered[dataset["id"]] = {
				relative: by_path[path]["document_id"] for path, relative in raw_paths.items()
			}
			continue

		metadata = dataset["source_metadata"]
		source_id = registry.register_source(
			dataset_name=dataset_name,
			original_source=metadata["original_source"],
			publisher=metadata["publisher"],
			source_url=metadata["source_url"],
			author_rightsholder=metadata["author_rightsholder"],
			license_name=metadata["license_name"],
			license_version=metadata["license_version"],
			commercial_ml_training_permission=None,
			ai_training_permission=None,
			acquisition_method=metadata["acquisition_method"],
			source_type=metadata["source_type"],
			modification_restrictions=metadata["modification_restrictions"],
			redistribution_restrictions=metadata["redistribution_restrictions"],
			attribution_requirements=metadata["attribution_requirements"],
			date_acquired=datetime.now(timezone.utc).date().isoformat(),
			category="mental_health_education",
			health_content_review_status="pending",
		)
		registered[dataset["id"]] = {}
		for path, relative in raw_paths.items():
			if not path.is_file():
				raise FileNotFoundError(f"Catalog source file is missing: {path}")
			document_id = registry.register_document(source_id, path, document_name=Path(relative).name)
			registered[dataset["id"]][relative] = document_id
	return registered


def prepare_specialized_datasets(catalog_path: Path, workspace_root: Path) -> dict[str, Any]:
	"""Create privacy-screened, source-separated candidates that remain training-blocked."""
	catalog = _catalog(catalog_path.resolve(strict=True))
	workspace_root = workspace_root.resolve(strict=True)
	output_root = _workspace_path(workspace_root, catalog["output_root"])
	manifest_path = output_root / "dataset_manifest.json"
	if manifest_path.exists():
		existing = json.loads(manifest_path.read_text(encoding="utf-8"))
		if existing.get("catalog_sha256") != _sha256_file(catalog_path.resolve(strict=True)):
			raise FileExistsError(f"Catalog changed after intake; refusing to overwrite: {manifest_path}")
		for dataset in existing.get("datasets", []):
			for source in dataset.get("files", []):
				raw_path = _workspace_path(workspace_root, source["source_file"])
				if not raw_path.is_file() or _sha256_file(raw_path) != source["source_file_sha256"]:
					raise ValueError(f"Registered raw document changed or is missing: {raw_path}")
				if source.get("processed_file"):
					processed_path = _workspace_path(workspace_root, source["processed_file"])
					if (
						not processed_path.is_file()
						or _sha256_file(processed_path) != source.get("processed_file_sha256")
					):
						raise ValueError(f"Processed source checksum mismatch: {processed_path}")
		return existing
	if output_root.exists() and any(output_root.iterdir()):
		raise FileExistsError(f"Refusing to overwrite an incomplete intake: {output_root}")
	for dataset in catalog["datasets"]:
		extraction = dataset.get("archive_extraction")
		if not extraction:
			continue
		target_relative = PurePosixPath(extraction["target_directory"])
		target_prefix = target_relative.parts
		expected_files = {
			PurePosixPath(*PurePosixPath(relative).parts[len(target_prefix):]).as_posix()
			for relative in dataset["raw_files"]
			if PurePosixPath(relative).parts[:len(target_prefix)] == target_prefix
		}
		if not expected_files:
			raise ValueError(f"Archive extraction has no cataloged output files: {dataset['id']}")
		_extract_archive(
			_workspace_path(workspace_root, extraction["archive_path"]),
			_workspace_path(workspace_root, extraction["target_directory"]),
			expected_files=expected_files,
			max_files=extraction["max_files"],
			max_uncompressed_bytes=extraction["max_uncompressed_bytes"],
		)
	registry_path = _workspace_path(workspace_root, catalog["registry_path"])
	registry = DatasetRegistry(registry_path, tenant_id=catalog["tenant_id"])
	document_ids = _register_sources(catalog, workspace_root, registry)
	output_root.mkdir(parents=True, exist_ok=True)
	dataset_reports = []
	seen_by_group: dict[str, dict[str, str]] = {}

	for dataset in catalog["datasets"]:
		dataset_report = {
			"dataset_id": dataset["id"],
			"dataset_name": dataset["dataset_name"],
			"approval_status": "pending",
			"health_content_review_status": "pending",
			"candidate_roles": sorted({role for source in dataset["files"] for role in source["candidate_roles"]}),
			"foundation_pretraining": False,
			"files": [],
		}
		for source in dataset["files"]:
			source_path = _workspace_path(workspace_root, source["path"])
			if not source_path.is_file():
				raise FileNotFoundError(f"Catalog source file is missing: {source_path}")
			source_hash = _sha256_file(source_path)
			file_report: dict[str, Any] = {
				"source_file": source["path"],
				"source_file_sha256": source_hash,
				"candidate_roles": source["candidate_roles"],
				"records": 0,
				"accepted_records": 0,
				"incomplete_records": 0,
				"invalid_records": 0,
				"direct_pii_pattern_records_quarantined": 0,
				"sensitive_personal_pattern_records_quarantined": 0,
				"poisoning_pattern_records_quarantined": 0,
				"exact_duplicate_records_excluded": 0,
				"missing_text_records": 0,
			}
			if source.get("transform") == "archive":
				file_report["processing"] = "preserved_original_archive_not_parsed"
				file_report["registry_document_ids"] = [
					document_ids[dataset["id"]][source["path"]]
				]
				dataset_report["files"].append(file_report)
				continue
			duplicate_of = source.get("duplicate_of")
			output_relative = None
			output_path = None
			stream = None
			gzip_stream = None
			text_stream = None
			if not duplicate_of:
				output_name = Path(source["path"]).stem + ".jsonl.gz"
				output_relative = (Path(catalog["output_root"]) / dataset["id"] / output_name).as_posix()
				output_path = _workspace_path(workspace_root, output_relative)
				output_path.parent.mkdir(parents=True, exist_ok=True)
				stream = output_path.open("wb")
				gzip_stream = gzip.GzipFile(fileobj=stream, mode="wb", compresslevel=6, mtime=0)
				text_stream = io.TextIOWrapper(gzip_stream, encoding="utf-8", newline="\n")

			seen_local: dict[str, str] = {}
			group = source.get("duplicate_group")
			seen_group = seen_by_group.setdefault(group, {}) if group else seen_local
			try:
				for record_index, record in _source_records(source_path, source):
					file_report["records"] += 1
					required = source.get("required_fields", [])
					if source["transform"] != "intent_catalog" and any(
						not _string(record, field) for field in required
					):
						file_report["incomplete_records"] += 1
						continue
					payload, text_parts, issue = _normalise(record, source["transform"])
					if issue:
						if issue == "missing_text_content":
							file_report["missing_text_records"] += 1
						elif issue == "invalid_record_shape" or issue.startswith("invalid_"):
							file_report["invalid_records"] += 1
						else:
							file_report["incomplete_records"] += 1
						continue
					text_parts = [clean_text(text) for text in text_parts]
					if any(quality_findings(text, min_characters=1) for text in text_parts):
						file_report["invalid_records"] += 1
						continue
					if any(poisoning_findings(text) for text in text_parts):
						file_report["poisoning_pattern_records_quarantined"] += 1
						continue
					has_pii = any(pii_findings(text) for text in text_parts)
					has_sensitive = any(sensitive_data_findings(text) for text in text_parts)
					if has_pii:
						file_report["direct_pii_pattern_records_quarantined"] += 1
					if has_sensitive:
						file_report["sensitive_personal_pattern_records_quarantined"] += 1
					if has_pii or has_sensitive:
						continue
					if payload is None:
						raise RuntimeError("Normalization returned neither a record nor a rejection reason")
					digest = _payload_digest(payload)
					if digest in seen_group:
						file_report["exact_duplicate_records_excluded"] += 1
						continue
					if duplicate_of:
						raise ValueError(
							f"Configured duplicate representation has unmatched records: {source['path']}"
						)
					seen_group[digest] = source["path"]
					record_output = {
						**payload,
						"dataset_id": dataset["id"],
						"source_file": Path(source["path"]).name,
						"source_record_id": record_index,
						"source_file_sha256": source_hash,
						"source_url": dataset["source_metadata"]["source_url"],
						"candidate_roles": source["candidate_roles"],
					}
					text_stream.write(json.dumps(record_output, ensure_ascii=False, sort_keys=True) + "\n")
					file_report["accepted_records"] += 1
			finally:
				if text_stream is not None:
					text_stream.close()
				if stream is not None:
					stream.close()
			file_report["registry_document_ids"] = [
				document_ids[dataset["id"]][source["path"]]
			]
			if duplicate_of:
				file_report["duplicate_of"] = duplicate_of
				file_report["processing"] = "audited_but_not_emitted_duplicate_representation"
			elif output_path is not None:
				file_report["processed_file"] = output_relative
				file_report["processed_file_size_bytes"] = output_path.stat().st_size
				file_report["processed_file_sha256"] = _sha256_file(output_path)
			dataset_report["files"].append(file_report)
		dataset_reports.append(dataset_report)

	report = {
		"schema_version": 1,
		"status": "quarantined_pending_three_authority_review",
		"training_eligible": False,
		"foundation_pretraining_eligible": False,
		"created_at": datetime.now(timezone.utc).isoformat(),
		"catalog_sha256": _sha256_file(catalog_path.resolve(strict=True)),
		"registry_path": str(registry_path.relative_to(workspace_root)),
		"processing": {
			"text_normalization": "PAMHA clean_text NFKC and whitespace normalization",
			"direct_pii_screen": "PAMHA email, telephone, government identifier, and IP patterns",
			"sensitive_personal_screen": "PAMHA personal clinical narrative, minor context, and private-content patterns",
			"direct_pii_action": "exclude from candidate output; retain only in unchanged raw source",
			"duplicates": "exact normalized payload SHA-256 within configured duplicate groups",
			"near_duplicate_scan": "not performed",
			"limitations": "Pattern screening is not comprehensive de-identification or clinical review.",
		},
		"datasets": dataset_reports,
	}
	manifest_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
	return report


def discover_specialized_datasets(catalog_path: Path, workspace_root: Path) -> list[dict[str, Any]]:
	"""List configured domain datasets without making pending data loadable."""
	catalog = _catalog(catalog_path.resolve(strict=True))
	workspace_root = workspace_root.resolve(strict=True)
	manifest_path = _workspace_path(workspace_root, catalog["output_root"]) / "dataset_manifest.json"
	manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None
	if manifest and _sha256_file(catalog_path.resolve(strict=True)) != manifest.get("catalog_sha256"):
		raise ValueError("Specialized dataset catalog changed after intake; rerun the approval review")
	reports = {item["dataset_id"]: item for item in manifest["datasets"]} if manifest else {}
	registry_path = _workspace_path(workspace_root, catalog["registry_path"])
	registry_documents = []
	if registry_path.is_file():
		registry_documents = DatasetRegistry(
			registry_path, tenant_id=catalog["tenant_id"]
		).approved_documents(purpose="supervised_finetuning")
	result = []
	for dataset in catalog["datasets"]:
		dataset_documents = [
			item for item in registry_documents if item["dataset_name"] == dataset["dataset_name"]
		]
		approved_hashes = {
			item["document_sha256"] for item in dataset_documents
			if item["approval_status"] in (
				"APPROVED_FOR_TRAINING", "APPROVED_WITH_CONDITIONS"
			)
		}
		report = reports.get(dataset["id"], {})
		available_roles = set()
		if approved_hashes:
			for source in report.get("files", []):
				if source.get("source_file_sha256") not in approved_hashes or not source.get("processed_file"):
					continue
				processed_path = _workspace_path(workspace_root, source["processed_file"])
				if _sha256_file(processed_path) != source.get("processed_file_sha256"):
					raise ValueError(f"Processed source checksum mismatch: {processed_path}")
				available_roles.update(
					role for role in source.get("candidate_roles", [])
					if "evaluation" not in role
				)
		result.append({
			"dataset_id": dataset["id"],
			"dataset_name": dataset["dataset_name"],
			"status": (
				"APPROVED_WITH_CONDITIONS"
				if any(item["approval_status"] == "APPROVED_WITH_CONDITIONS" for item in dataset_documents)
				and available_roles
				else "APPROVED_FOR_TRAINING" if available_roles
				else report.get("approval_status", "not_processed")
			),
			"training_eligible": False,
			"foundation_pretraining": False,
			"approved_candidate_roles": sorted(available_roles),
			"candidate_roles": sorted({
				role for source in dataset["files"] for role in source["candidate_roles"]
			}),
			"raw_files_present": all(
				_workspace_path(workspace_root, relative).is_file()
				for relative in dataset["raw_files"]
			),
		})
	return result


def load_approved_specialized_records(
	catalog_path: Path,
	workspace_root: Path,
	*,
	dataset_id: str,
	role: str,
) -> list[dict[str, Any]]:
	"""Load approved candidates for further preparation; they are not train-ready splits."""
	catalog = _catalog(catalog_path.resolve(strict=True))
	workspace_root = workspace_root.resolve(strict=True)
	dataset = next((item for item in catalog["datasets"] if item["id"] == dataset_id), None)
	if dataset is None:
		raise KeyError(f"Unknown specialized dataset: {dataset_id}")
	if not any(role in source["candidate_roles"] for source in dataset["files"]):
		raise ValueError(f"Role {role!r} is not configured for {dataset_id}")
	if "evaluation" in role:
		raise PermissionError("No leakage-safe held-out evaluation split is configured for this candidate")
	output_root = _workspace_path(workspace_root, catalog["output_root"])
	manifest_path = output_root / "dataset_manifest.json"
	if not manifest_path.is_file():
		raise FileNotFoundError(f"Specialized dataset has not been processed: {manifest_path}")
	manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
	if _sha256_file(catalog_path.resolve(strict=True)) != manifest.get("catalog_sha256"):
		raise ValueError("Specialized dataset catalog changed after intake; rerun the approval review")
	dataset_manifest = next(item for item in manifest["datasets"] if item["dataset_id"] == dataset_id)
	registry = DatasetRegistry(
		_workspace_path(workspace_root, catalog["registry_path"]),
		tenant_id=catalog["tenant_id"],
	)
	documents = [item for item in registry.all_documents() if item["dataset_name"] == dataset["dataset_name"]]
	if not documents:
		raise PermissionError(f"No PAMHA registry approvals exist for {dataset_id}")
	valid_approvals = {
		item["document_id"] for item in registry.approved_documents(purpose="supervised_finetuning")
		if item["dataset_name"] == dataset["dataset_name"]
	}
	approved_hashes = {
		item["document_sha256"] for item in documents
		if item["document_id"] in valid_approvals
	}
	if not approved_hashes:
		raise PermissionError(
			f"{dataset_id} has no three-authority approval for supervised_finetuning"
		)
	approved_document_ids = {
		item["document_id"] for item in documents
		if item["document_sha256"] in approved_hashes
	}
	registry.authority_approval_snapshot(
		approved_document_ids, purpose="supervised_finetuning")
	for document in documents:
		raw_path = Path(document["raw_path"])
		if not raw_path.is_file() or _sha256_file(raw_path) != document["document_sha256"]:
			raise ValueError(f"Registered raw document changed or is missing: {raw_path}")
	records = []
	for source in dataset_manifest["files"]:
		if role not in source.get("candidate_roles", []):
			continue
		if source.get("source_file_sha256") not in approved_hashes or not source.get("processed_file"):
			continue
		path = _workspace_path(workspace_root, source["processed_file"])
		if _sha256_file(path) != source.get("processed_file_sha256"):
			raise ValueError(f"Processed source checksum mismatch: {path}")
		with gzip.open(path, "rt", encoding="utf-8") as stream:
			for line_number, line in enumerate(stream, start=1):
				record = json.loads(line)
				if not isinstance(record, dict) or role not in record.get("candidate_roles", []):
					raise ValueError(f"Invalid specialized record at {path}:{line_number}")
				text_parts = _candidate_text_parts(record)
				if any(
					pii_findings(text) or sensitive_data_findings(text) or poisoning_findings(text)
					for text in text_parts
				):
					raise ValueError(
						f"Specialized record failed security screening at {path}:{line_number}")
				records.append(record)
	if not records:
		raise PermissionError(f"No approved processed records are available for {dataset_id}/{role}")
	return records


__all__ = [
	"discover_specialized_datasets",
	"load_approved_specialized_records",
	"prepare_specialized_datasets",
]
