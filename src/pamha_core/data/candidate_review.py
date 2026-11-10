from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import io
import json
import os
import re
import sqlite3
import statistics
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO

from .acquisition import (
	ALLOWED_PMC_LICENSES,
	AcquisitionError,
	_pmc_article_from_oai,
	_pmc_attribution,
	_pmc_training_text,
	_SummaryTextParser,
	sha256_file,
)
from .cleaning import (
	identify_language,
	identify_language_profile,
	near_duplicate_pairs,
	pii_findings,
	quality_findings,
	sensitive_data_findings,
)

MEDLINEPLUS_RIGHTS_URL = "https://medlineplus.gov/about/using/usingcontent/"
MEDLINEPLUS_ATTRIBUTION = "Source: MedlinePlus, National Library of Medicine."
MESH_TERMS_URL = "https://www.nlm.nih.gov/databases/download/terms_and_conditions.html"
_PMC_TEXT_ARTIFACTS = {
	"html_tag": re.compile(r"</?[A-Za-z][^>]*>"),
	"html_entity": re.compile(r"&(?:amp|lt|gt|quot|apos|#\d+|#x[0-9A-Fa-f]+);", re.IGNORECASE),
	"xml_replacement_character": re.compile("\ufffd"),
	"metadata_marker": re.compile(
		r"\b(?:received|accepted|correspondence|author contributions|funding|"
		r"competing interests|data availability|copyright|license)\b",
		re.IGNORECASE,
	),
}
_SPECIALIST_TERMS = (
	"anxiety", "depression", "depressive disorder", "psychiatry", "psychiatric",
	"psychology", "psychological", "psychotherapy", "cognitive behavioral therapy",
	"cognitive behavioural therapy", "trauma", "post-traumatic stress disorder",
	"ptsd", "emotion regulation", "mood disorder", "bipolar", "schizophrenia",
	"suicide", "adhd", "autism", "sleep disorder",
)
_BIOMEDICAL_TERMS = (
	"clinical", "diagnosis", "diagnostic", "treatment", "patient", "symptom",
	"disorder", "medication", "neuroscience", "neurodevelopmental", "hormone",
	"thyroid", "clinical outcome", "psychometric", "prevalence", "intervention",
)
_SUBJECT_TERMS = {
	"clinical_psychology": ("clinical psychology", "psychological assessment", "psychotherapy"),
	"psychiatry": ("psychiatry", "psychiatric"),
	"depression": ("depression", "depressive disorder", "major depressive"),
	"anxiety": ("anxiety", "panic disorder"),
	"trauma_ptsd": ("trauma", "ptsd", "post-traumatic stress"),
	"neuroscience_biomedicine": ("neuroscience", "neurodevelopment", "hormone", "thyroid"),
	"child_adolescent": ("child", "adolescent", "youth", "children"),
	"sleep": ("sleep", "insomnia"),
	"addiction": ("addiction", "substance use"),
	"therapy": ("therapy", "treatment", "intervention"),
}
_TEXT_FIELDS = {
	"text", "content", "utterance", "question", "answer", "prompt", "response",
	"pattern", "patterns", "messages",
}


def _utc_now() -> str:
	return datetime.now(timezone.utc).isoformat()


def _local_name(tag: str) -> str:
	return tag.rsplit("}", 1)[-1].casefold().replace("_", "-")


def _normalize_text(text: str) -> str:
	return " ".join(text.split()).casefold()


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
	records = []
	with path.open(encoding="utf-8") as stream:
		for line_number, line in enumerate(stream, start=1):
			try:
				record = json.loads(line)
			except json.JSONDecodeError as exc:
				raise ValueError(f"Invalid JSONL at {path}:{line_number}: {exc}") from exc
			if not isinstance(record, dict):
				raise TypeError(f"Expected an object at {path}:{line_number}")
			records.append(record)
	return records


def _term_counts(texts: list[str], terms: tuple[str, ...]) -> dict[str, dict[str, int]]:
	results = {}
	for term in terms:
		pattern = re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)
		count = sum(len(pattern.findall(text)) for text in texts)
		results[term] = {
			"occurrences": count,
			"documents": sum(bool(pattern.search(text)) for text in texts),
		}
	return results


def _text_quality_metrics(text: str) -> dict[str, Any]:
	paragraphs = [" ".join(part.split()).casefold() for part in text.split("\n\n") if part.strip()]
	paragraph_counts = Counter(paragraphs)
	return {
		"html_tag_matches": len(_PMC_TEXT_ARTIFACTS["html_tag"].findall(text)),
		"html_entity_matches": len(_PMC_TEXT_ARTIFACTS["html_entity"].findall(text)),
		"unicode_replacement_character_matches": len(
			_PMC_TEXT_ARTIFACTS["xml_replacement_character"].findall(text)),
		"metadata_marker_matches": len(_PMC_TEXT_ARTIFACTS["metadata_marker"].findall(text)),
		"paragraph_count": len(paragraphs),
		"repeated_paragraph_extra_occurrences": sum(
			count - 1 for count in paragraph_counts.values() if count > 1),
		"repeated_paragraphs": sum(count > 1 for count in paragraph_counts.values()),
	}


def _subject_tags(text: str) -> list[str]:
	lowered = text.casefold()
	return [
		subject for subject, terms in _SUBJECT_TERMS.items()
		if any(term in lowered for term in terms)
	]


def _candidate_text(value: Any, field: str = "") -> str:
	pieces: list[str] = []
	if isinstance(value, str):
		if field.casefold() in _TEXT_FIELDS and value.strip():
			pieces.append(value.strip())
	elif isinstance(value, list):
		for item in value:
			pieces.append(_candidate_text(item, field))
	elif isinstance(value, dict):
		for key, item in value.items():
			if key.casefold() in _TEXT_FIELDS or isinstance(item, (list, dict)):
				pieces.append(_candidate_text(item, key))
	return "\n".join(piece for piece in pieces if piece)


def _summary_text(raw_summary: str) -> str:
	parser = _SummaryTextParser()
	parser.feed(html.unescape(raw_summary))
	return parser.text()


def _medlineplus_source_records(xml_stream: BinaryIO) -> dict[str, dict[str, str]]:
	records: dict[str, dict[str, str]] = {}
	for _, element in ET.iterparse(xml_stream, events=("end",)):
		if _local_name(element.tag) != "health-topic":
			continue
		language = element.attrib.get("language", "")
		title = element.attrib.get("title", "")
		document_id = element.attrib.get("id", "")
		summary = next(
			("".join(child.itertext()) for child in element
			 if _local_name(child.tag) == "full-summary"),
			"",
		)
		page_url = element.attrib.get("url", "")
		if document_id:
			records[document_id] = {
				"language": language,
				"title": title,
				"text": _summary_text(summary),
				"url": page_url,
			}
		element.clear()
	return records


def _duplicate_indexes(texts: list[str]) -> tuple[dict[int, int], dict[int, int]]:
	exact_seen: dict[str, int] = {}
	exact: dict[int, int] = {}
	for index, text in enumerate(texts):
		key = _normalize_text(text)
		if key in exact_seen:
			exact[index] = exact_seen[key]
		else:
			exact_seen[key] = index
	near = near_duplicate_pairs(texts, threshold=0.9)
	return exact, near


def review_medlineplus(
	archive_path: Path,
	candidate_path: Path,
	report_path: Path,
	*,
	expected_archive_sha256: str | None = None,
) -> dict[str, Any]:
	archive_path = archive_path.resolve(strict=True)
	candidate_path = candidate_path.resolve(strict=True)
	archive_sha256 = sha256_file(archive_path)
	archive_bytes = archive_path.stat().st_size
	if expected_archive_sha256 and archive_sha256 != expected_archive_sha256:
		raise ValueError("MedlinePlus source archive does not match the acquisition manifest checksum")

	with zipfile.ZipFile(archive_path) as archive:
		xml_members = [
			item for item in archive.infolist()
			if not item.is_dir() and item.filename.casefold().endswith(".xml")
		]
		if len(xml_members) != 1:
			raise ValueError("Expected exactly one MedlinePlus XML file in the source archive")
		xml_member = xml_members[0]
		if xml_member.file_size > 100 * 1024 * 1024:
			raise ValueError("MedlinePlus XML exceeds the audit size limit")
		with archive.open(xml_member) as source:
			source_records = _medlineplus_source_records(source)
		with archive.open(xml_member) as source:
			xml_digest = hashlib.sha256()
			for chunk in iter(lambda: source.read(1024 * 1024), b""):
				xml_digest.update(chunk)
			xml_sha256 = xml_digest.hexdigest()

	candidates = _read_jsonl(candidate_path)
	texts = [str(record.get("text", "")) for record in candidates]
	exact_duplicates, near_duplicates = _duplicate_indexes(texts)
	source_matches: Counter[str] = Counter()
	per_document: list[dict[str, Any]] = []
	language_counts: Counter[str] = Counter()
	short_count = 0
	empty_count = 0
	pending_jurisdiction = 0
	language_errors = 0
	for index, record in enumerate(candidates):
		document_id = str(record.get("document_id", ""))
		source = source_records.get(document_id)
		text = texts[index]
		checks = {
			"source_record_present": source is not None,
			"title_matches_source": source is not None and record.get("title") == source["title"],
			"text_matches_public_summary_field": source is not None and text == source["text"],
			"source_url_matches_document": source is not None and record.get("source_url") == source["url"],
			"release_matches_source_archive": record.get("release") == xml_member.filename.removeprefix(
				"mplus_topics_").removesuffix(".xml"),
			"attribution_present": record.get("attribution") == MEDLINEPLUS_ATTRIBUTION,
		}
		source_matches.update(name for name, valid in checks.items() if valid)
		quality = quality_findings(text, min_characters=80)
		pii = pii_findings(text)
		if not text.strip():
			empty_count += 1
		if len(text) < 80:
			short_count += 1
		try:
			language = identify_language(text, seed=1729) if text.strip() else "empty"
		except ValueError:
			language = "inconclusive"
			language_errors += 1
		language_counts[language] += 1
		if language != "en":
			quality.append(f"detected_language_{language}")
		if not all(checks.values()):
			quality.append("source_or_extraction_mismatch")
		if record.get("attribution") != MEDLINEPLUS_ATTRIBUTION:
			quality.append("attribution_missing_or_changed")
		review_status = (
			"quality_or_provenance_issue"
			if quality or pii
			else "public_domain_subset_candidate_pending_jurisdiction_review"
		)
		if review_status == "public_domain_subset_candidate_pending_jurisdiction_review":
			pending_jurisdiction += 1
		per_document.append({
			"document_id": document_id,
			"title": record.get("title"),
			"source_url": source["url"] if source else record.get("source_url"),
			"source_verified": all(checks.values()),
			"checks": checks,
			"us_reuse_basis": (
				"MedlinePlus states health-topic summaries are public domain under U.S. law; "
				"commercial reuse in the United States is allowed with required attribution."
			),
			"commercial_use_status": (
				"US_public_domain_statement_verified; non-US jurisdiction and complete third-party "
				"rights review pending"
			),
			"rights_evidence_url": MEDLINEPLUS_RIGHTS_URL,
			"attribution": record.get("attribution"),
			"review_status": review_status,
			"language": language,
			"character_count": len(text),
			"word_count": len(text.split()),
			"empty": not text.strip(),
			"subject_tags": _subject_tags(text),
			"extraction_artifacts": _text_quality_metrics(text),
			"specialist_terms": {
				term: len(re.findall(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE))
				for term in _SPECIALIST_TERMS
				if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE)
			},
			"biomedical_terms": {
				term: len(re.findall(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE))
				for term in _BIOMEDICAL_TERMS
				if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE)
			},
			"quality_findings": sorted(set(quality)),
			"pii_pattern_findings": pii,
			"exact_duplicate_of": candidates[exact_duplicates[index]]["document_id"]
			if index in exact_duplicates else None,
			"near_duplicate_of": candidates[near_duplicates[index]]["document_id"]
			if index in near_duplicates else None,
			"approval_status": "pending",
			"training_eligible": False,
		})

	source_ids = {
		document_id for document_id, source in source_records.items()
		if source["language"].casefold() in {"english", "en"}
	}
	all_source_ids = set(source_records)
	candidate_ids = {str(record.get("document_id", "")) for record in candidates}
	missing_candidate_ids = sorted(source_ids - candidate_ids)
	unknown_candidate_ids = sorted(candidate_ids - all_source_ids)
	missing_candidate_records = [
		{
			"document_id": document_id,
			"title": source_records[document_id]["title"],
			"source_url": source_records[document_id]["url"],
			"summary_character_count": len(source_records[document_id]["text"]),
			"disposition": (
				"not_extracted_no_full_summary"
				if not source_records[document_id]["text"].strip()
				else "candidate_missing_from_extracted_corpus"
			),
		}
		for document_id in missing_candidate_ids
	]
	report = {
		"schema_version": 1,
		"report_type": "medlineplus_document_level_candidate_review",
		"generated_at": _utc_now(),
		"source": {
			"name": "MedlinePlus English health-topic full summaries",
			"publisher": "U.S. National Library of Medicine",
			"official_xml_index": "https://medlineplus.gov/xml.html",
			"rights_evidence_url": MEDLINEPLUS_RIGHTS_URL,
			"source_archive": str(archive_path),
			"source_archive_bytes": archive_bytes,
			"source_archive_sha256": archive_sha256,
			"xml_member": xml_member.filename,
			"xml_member_bytes": xml_member.file_size,
			"xml_member_sha256": xml_sha256,
			"release": xml_member.filename.removeprefix("mplus_topics_").removesuffix(".xml"),
			"license_scope": (
				"Only MedlinePlus health-topic summaries are named as public domain on the reviewed "
				"rights page. Other content is copyrighted; this review does not generalize to it."
			),
		},
		"summary": {
			"source_xml_health_topic_records": len(source_records),
			"source_xml_english_records": len(source_ids),
			"candidate_documents": len(candidates),
			"source_matched_candidates": sum(1 for item in per_document if item["source_verified"]),
			"missing_candidate_source_records": len(missing_candidate_ids),
			"missing_source_records_without_summary": sum(
				item["disposition"] == "not_extracted_no_full_summary"
				for item in missing_candidate_records
			),
			"missing_source_records_with_summary": sum(
				item["disposition"] == "candidate_missing_from_extracted_corpus"
				for item in missing_candidate_records
			),
			"unknown_candidate_ids": len(unknown_candidate_ids),
			"empty_documents": empty_count,
			"below_80_characters": short_count,
			"language_counts": dict(sorted(language_counts.items())),
			"language_detector_errors": language_errors,
			"exact_duplicate_documents": len(exact_duplicates),
			"near_duplicate_documents_at_jaccard_0_90": len(near_duplicates),
			"unique_documents_after_exact_normalized_deduplication": (
				len(candidates) - len(exact_duplicates)),
			"candidate_documents_with_quality_or_pii_findings": sum(
				1 for item in per_document
				if item["quality_findings"] or item["pii_pattern_findings"]),
			"documents_with_extraction_artifact_matches": sum(
				1 for item in per_document
				if any(item["extraction_artifacts"][key] for key in (
					"html_tag_matches", "html_entity_matches",
					"unicode_replacement_character_matches",
				))
			),
			"subject_document_counts": dict(sorted(Counter(
				subject for item in per_document for subject in item["subject_tags"]
			).items())),
			"candidate_us_public_domain_basis_pending_other_jurisdiction_review": pending_jurisdiction,
			"training_eligible_documents": 0,
			"total_characters": sum(len(text) for text in texts),
			"total_words": sum(len(text.split()) for text in texts),
			"average_characters_per_document": (
				sum(len(text) for text in texts) / len(texts) if texts else 0),
			"average_words_per_document": (
				sum(len(text.split()) for text in texts) / len(texts) if texts else 0),
			"estimated_tokens_characters_divided_by_four": round(
				sum(len(text) for text in texts) / 4),
			"token_estimate_method": "rough characters/4 heuristic; not tokenizer-measured",
			"specialist_term_counts": _term_counts(texts, _SPECIALIST_TERMS),
			"biomedical_term_counts": _term_counts(texts, _BIOMEDICAL_TERMS),
		},
		"missing_candidate_source_ids": missing_candidate_ids,
		"missing_candidate_source_records": missing_candidate_records,
		"unknown_candidate_ids": unknown_candidate_ids,
		"documents": per_document,
		"limitations": [
			"The U.S. public-domain statement does not by itself resolve rights in all target jurisdictions.",
			"Pattern-based PII checks are screening aids, not proof that content is free of personal data.",
			"Text-only extraction omitted linked pages and non-summary site content; summary fields may still contain factual/medical content requiring suitability review.",
			"This report is not legal advice and does not approve any record for tokenizer training.",
		],
	}
	report_path.parent.mkdir(parents=True, exist_ok=True)
	report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
	return report


def review_pmc_candidates(manifest_path: Path, report_path: Path) -> dict[str, Any]:
	manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
	records = [
		record for record in manifest.get("records", [])
		if record.get("source") == "pmc"
	]
	documents: list[dict[str, Any]] = []
	texts: list[str] = []
	language_counts: Counter[str] = Counter()
	language_errors = 0
	extraction_failures = 0
	for record in records:
		raw_path = Path(record.get("raw_path", "")).resolve()
		extracted_value = record.get("extracted_path")
		extracted_path = Path(extracted_value).resolve() if extracted_value else None
		pmcid = str(
			record.get("article_metadata", {}).get("pmcid")
			or raw_path.stem
		)
		extraction_load_error = None
		extracted: dict[str, Any] = {}
		if extracted_path and extracted_path.is_file():
			try:
				extracted = json.loads(extracted_path.read_text(encoding="utf-8"))
			except (OSError, json.JSONDecodeError) as exc:
				extraction_load_error = f"{type(exc).__name__}: {exc}"
		else:
			extraction_load_error = "extracted candidate file is missing"
		if not raw_path.is_file():
			extraction_failures += 1
			documents.append({
				"pmcid": pmcid,
				"disposition": "raw_package_missing",
				"error": "raw PMC XML file is missing",
				"training_approval_status": "pending",
				"training_eligible": False,
			})
			continue
		raw_bytes = raw_path.read_bytes()
		try:
			article, source_metadata = _pmc_article_from_oai(raw_bytes, pmcid)
		except (AcquisitionError, OSError, ValueError, ET.ParseError) as exc:
			extraction_failures += 1
			documents.append({
				"pmcid": pmcid,
				"disposition": "raw_package_parse_failure",
				"error": f"{type(exc).__name__}: {exc}",
				"raw_sha256_matches_manifest": sha256_file(raw_path) == record.get("sha256"),
				"training_approval_status": "pending",
				"training_eligible": False,
			})
			continue
		text = _pmc_training_text(article)
		texts.append(text)
		try:
			language = identify_language(text, seed=1729) if text.strip() else "empty"
		except ValueError:
			language = "inconclusive"
			language_errors += 1
		language_counts[language] += 1
		license_ok = (
			len(source_metadata["license_classes"]) == 1
			and source_metadata["license_classes"][0] in ALLOWED_PMC_LICENSES
		)
		checks = {
			"raw_sha256_matches_manifest": sha256_file(raw_path) == record.get("sha256"),
			"pmcid_matches_raw_and_extraction": (
				source_metadata["pmcid"] == pmcid == extracted.get("document_id")),
			"title_matches_raw_and_extraction": (
				source_metadata["title"] == extracted.get("title")
				== record.get("article_metadata", {}).get("title")),
			"doi_matches_raw_and_extraction": (
				source_metadata["doi"] == extracted.get("doi")
				== record.get("article_metadata", {}).get("doi")),
			"authors_match_raw_and_extraction": (
				source_metadata["authors"] == extracted.get("authors")
				== record.get("article_metadata", {}).get("authors")),
			"license_matches_raw_and_extraction": (
				source_metadata["license_classes"] == [extracted.get("license")]
				== record.get("article_metadata", {}).get("license_classes")),
			"language_matches_raw_and_extraction": (
				source_metadata["language"] == extracted.get("language")
				== record.get("article_metadata", {}).get("language")),
			"source_url_matches_pmcid": (
				extracted.get("source_url")
				== f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/"),
			"extracted_text_reproduces_from_xml": extracted.get("text") == text,
			"extracted_content_nonempty": bool(text.strip()),
			"attribution_preserves_authors_title_doi_license_and_source": (
				extracted.get("attribution") == _pmc_attribution(source_metadata, pmcid)),
			"attribution_indicates_extraction_changes": (
				"Adapted: abstract/body text extracted"
				in str(extracted.get("attribution", ""))),
			"approval_remains_pending": (
				extracted.get("approval_status") == "pending"
				and extracted.get("training_eligible") is False
			),
		}
		if not all(checks.values()):
			extraction_failures += 1
		paragraphs = [part for part in text.split("\n\n") if part.strip()]
		metadata_markers = _text_quality_metrics(text)["metadata_marker_matches"]
		metadata_contamination_rate = metadata_markers / max(1, len(text.split()))
		subject_tags = _subject_tags(source_metadata["title"] + "\n" + text)
		documents.append({
			"pmcid": pmcid,
			"title": source_metadata["title"],
			"doi": source_metadata["doi"],
			"authors": source_metadata["authors"],
			"language": language,
			"article_type": source_metadata["article_type"],
			"license_classes": source_metadata["license_classes"],
			"license_references": source_metadata["license_references"],
			"commercial_reuse_in_license": license_ok,
			"training_approval_status": "pending",
			"training_eligible": False,
			"source_url": extracted.get("source_url"),
			"attribution": extracted.get("attribution"),
			"raw_path": str(raw_path),
			"raw_bytes": raw_path.stat().st_size,
			"raw_sha256": sha256_file(raw_path),
			"extracted_path": str(extracted_path) if extracted_path else None,
			"extracted_bytes": (
				extracted_path.stat().st_size
				if extracted_path and extracted_path.is_file() else None
			),
			"extraction_load_error": extraction_load_error,
			"character_count": len(text),
			"word_count": len(text.split()),
			"estimated_tokens_characters_divided_by_four": round(len(text) / 4),
			"subject_tags": subject_tags,
			"quality_findings": quality_findings(text, min_characters=80),
			"pii_pattern_findings": pii_findings(text),
			"extraction_artifacts": _text_quality_metrics(text),
			"paragraphs_without_text": len(paragraphs) == 0,
			"metadata_contamination_rate_estimate": metadata_contamination_rate,
			"checks": checks,
		})
	exact_duplicates, near_duplicates = _duplicate_indexes(texts)
	summary = {
		"source_documents": len(records),
		"extracted_documents": sum(bool(text.strip()) for text in texts),
		"extraction_failures": extraction_failures,
		"unique_documents_after_exact_normalized_deduplication": (
			len(records) - len(exact_duplicates)),
		"exact_duplicate_documents": len(exact_duplicates),
		"exact_duplicate_rate": len(exact_duplicates) / max(1, len(records)),
		"near_duplicate_documents_at_jaccard_0_90": len(near_duplicates),
		"language_distribution": dict(sorted(language_counts.items())),
		"language_detector_errors": language_errors,
		"total_characters": sum(len(text) for text in texts),
		"total_words": sum(len(text.split()) for text in texts),
		"average_characters_per_document": (
			sum(len(text) for text in texts) / len(texts) if texts else 0),
		"average_words_per_document": (
			sum(len(text.split()) for text in texts) / len(texts) if texts else 0),
		"estimated_tokens_characters_divided_by_four": round(
			sum(len(text) for text in texts) / 4),
		"token_estimate_method": "rough characters/4 heuristic; not tokenizer-measured",
		"training_eligible_documents": 0,
		"specialist_term_counts": _term_counts(texts, _SPECIALIST_TERMS),
		"biomedical_term_counts": _term_counts(texts, _BIOMEDICAL_TERMS),
		"subject_document_counts": dict(sorted(Counter(
			subject for document in documents for subject in document["subject_tags"]
		).items())),
		"documents_with_extraction_artifact_matches": sum(
			1 for document in documents
			if any(document["extraction_artifacts"][key] for key in (
				"html_tag_matches", "html_entity_matches",
				"unicode_replacement_character_matches",
			))
		),
		"documents_with_pii_pattern_findings": sum(
			bool(document["pii_pattern_findings"]) for document in documents),
		"documents_with_metadata_markers": sum(
			document["extraction_artifacts"]["metadata_marker_matches"] > 0
			for document in documents),
		"total_metadata_marker_matches": sum(
			document["extraction_artifacts"]["metadata_marker_matches"]
			for document in documents),
		"all_documents_pending_approval": all(
			document["training_approval_status"] == "pending"
			and document["training_eligible"] is False
			for document in documents),
	}
	report = {
		"schema_version": 1,
		"report_type": "pmc_document_level_integrity_and_quality_review",
		"generated_at": _utc_now(),
		"source_manifest": str(manifest_path.resolve()),
		"summary": summary,
		"documents": documents,
		"limitations": [
			"License metadata and archive integrity checks are technical evidence, not legal approval.",
			"CC BY permissions do not necessarily cover third-party content, privacy, publicity, or other rights.",
			"Metadata-marker counts are heuristic and may match meaningful text; they are not automatically removed.",
			"Token counts are rough character-based estimates, not measured with a selected tokenizer.",
		],
	}
	report_path.parent.mkdir(parents=True, exist_ok=True)
	report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
	return report


def build_candidate_corpus_statistics(
	data_root: Path,
	report_path: Path,
	*,
	rights_source_register_path: Path | None = None,
	document_rights_register_path: Path | None = None,
	language_cache_path: Path | None = None,
) -> dict[str, Any]:
	data_root = data_root.resolve()
	repository_root = data_root.parent
	rights_source_register_path = rights_source_register_path or (
		Path(__file__).resolve().parents[3] / "configs" / "corpus-rights-register.json"
	)
	document_rights_register_path = document_rights_register_path or report_path.with_name(
		"document-rights-register.jsonl.gz")
	language_cache_path = language_cache_path or report_path.with_name(
		"document-language-profile-cache.sqlite")
	rights_source_register = json.loads(
		rights_source_register_path.read_text(encoding="utf-8"))
	rights_sources = rights_source_register.get("sources", {})
	report_path.parent.mkdir(parents=True, exist_ok=True)
	document_rights_register_path.parent.mkdir(parents=True, exist_ok=True)
	language_cache_path.parent.mkdir(parents=True, exist_ok=True)
	language_cache = sqlite3.connect(language_cache_path)
	language_cache.execute(
		"CREATE TABLE IF NOT EXISTS language_profiles "
		"(cache_key TEXT PRIMARY KEY, profile_json TEXT NOT NULL)")
	language_cache.execute(
		"CREATE TABLE IF NOT EXISTS cache_metadata "
		"(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
	cache_version = language_cache.execute(
		"SELECT value FROM cache_metadata WHERE key = 'algorithm_version'"
	).fetchone()
	if cache_version and cache_version[0] != "1":
		language_cache.execute("DELETE FROM language_profiles")
	language_cache.execute(
		"INSERT OR REPLACE INTO cache_metadata (key, value) VALUES ('algorithm_version', '1')")
	language_cache.commit()
	language_cache_hits = 0
	language_cache_misses = 0
	pending_language_cache_entries = 0

	def get_language_profile(text: str) -> dict[str, Any]:
		nonlocal language_cache_hits, language_cache_misses
		nonlocal pending_language_cache_entries
		cache_key = hashlib.sha256(
			b"pamha-language-profile-v1\0" + _normalize_text(text).encode("utf-8")
		).hexdigest()
		cached = language_cache.execute(
			"SELECT profile_json FROM language_profiles WHERE cache_key = ?",
			(cache_key,),
		).fetchone()
		if cached:
			language_cache_hits += 1
			return json.loads(cached[0])
		profile = identify_language_profile(text)
		language_cache.execute(
			"INSERT INTO language_profiles (cache_key, profile_json) VALUES (?, ?)",
			(cache_key, json.dumps(profile, separators=(",", ":"))),
		)
		language_cache_misses += 1
		pending_language_cache_entries += 1
		if pending_language_cache_entries >= 500:
			language_cache.commit()
			pending_language_cache_entries = 0
		return profile

	# The stream spans the inventory pass so document records stay out of memory;
	# close and atomically install it only after the report is fully measured.
	rights_temp = tempfile.NamedTemporaryFile(  # noqa: SIM115
		mode="w+b",
		dir=document_rights_register_path.parent,
		prefix=f".{document_rights_register_path.name}.",
		suffix=".tmp",
		delete=False,
	)
	rights_gzip_stream = gzip.GzipFile(
		fileobj=rights_temp, mode="wb", compresslevel=1)
	rights_stream = io.TextIOWrapper(rights_gzip_stream, encoding="utf-8")
	source_stats: dict[str, dict[str, Any]] = {}
	global_hashes: Counter[str] = Counter()
	global_language_counts: Counter[str] = Counter()
	global_subject_counts: Counter[str] = Counter()
	first_document_by_hash: dict[str, str] = {}
	document_lengths: list[int] = []
	document_word_lengths: list[int] = []
	global_unique_characters = 0
	global_unique_words = 0
	quality_document_ids: set[str] = set()
	pii_document_ids: set[str] = set()
	sensitive_document_ids: set[str] = set()
	quality_finding_counts: Counter[str] = Counter()
	pii_finding_counts: Counter[str] = Counter()
	sensitive_finding_counts: Counter[str] = Counter()
	rights_status_counts: Counter[str] = Counter()
	technical_status_counts: Counter[str] = Counter()
	candidate_status_counts: Counter[str] = Counter()
	integrity_cache: dict[str, dict[str, Any]] = {}

	def source_bucket(source_id: str) -> dict[str, Any]:
		return source_stats.setdefault(source_id, {
			"source_documents": None,
			"source_input_records_including_duplicate_representations": None,
			"candidate_records": 0,
			"extracted_documents": 0,
			"empty_documents": 0,
			"extraction_failures": 0,
			"source_records_by_disposition": {
				"invalid": 0,
				"incomplete": 0,
				"missing_text": 0,
				"direct_pii_quarantined": 0,
				"sensitive_personal_quarantined": 0,
				"exact_duplicate_excluded": 0,
				"duplicate_representation_not_independent": 0,
				"other_filtered": 0,
			},
			"total_characters": 0,
			"total_words": 0,
			"unique_characters": 0,
			"unique_words": 0,
			"estimated_tokens_characters_divided_by_four": 0,
			"exact_text_hashes": set(),
			"document_lengths": [],
			"document_word_lengths": [],
			"language_distribution": Counter(),
			"language_status_counts": Counter(),
			"subject_document_counts": Counter(),
			"rights_status_counts": Counter(),
			"technical_status_counts": Counter(),
			"quality_finding_counts": Counter(),
			"pii_finding_counts": Counter(),
			"sensitive_finding_counts": Counter(),
			"storage_bytes": 0,
			"approval_status": "Pending review",
			"training_eligible_documents": 0,
		})

	def add_source_documents(
		source_id: str, count: int, *, independent: bool = True
	) -> None:
		bucket = source_bucket(source_id)
		for key in (
			("source_documents",) if independent else ()
		) + ("source_input_records_including_duplicate_representations",):
			if bucket[key] is None:
				bucket[key] = 0
			bucket[key] += count

	def verify_file(path: Path, expected_sha256: str | None) -> dict[str, Any]:
		resolved = path.resolve()
		cache_key = f"{resolved}|{expected_sha256}"
		if cache_key in integrity_cache:
			return integrity_cache[cache_key]
		if not path.is_file():
			result = {
				"path": str(resolved),
				"expected_sha256": expected_sha256,
				"actual_sha256": None,
				"valid": False,
				"reason": "source_file_missing",
			}
		elif not expected_sha256:
			result = {
				"path": str(resolved),
				"expected_sha256": None,
				"actual_sha256": sha256_file(path),
				"valid": False,
				"reason": "expected_source_checksum_missing",
			}
		else:
			actual = sha256_file(path)
			result = {
				"path": str(resolved),
				"expected_sha256": expected_sha256,
				"actual_sha256": actual,
				"valid": actual == expected_sha256,
				"reason": None if actual == expected_sha256 else "source_checksum_mismatch",
			}
		integrity_cache[cache_key] = result
		return result

	def source_rights(source_id: str, record: dict[str, Any]) -> dict[str, Any]:
		source = dict(rights_sources.get(source_id, {}))
		if source_id == "pmc" and record.get("license"):
			source["exact_license_name_and_version"] = record["license"]
			source["license_evidence"] = record.get("license_references", [])
			source["commercial_machine_learning_training"] = (
				"Permitted under the article's CC BY/CC0 notice, subject to attribution, "
				"licensor authority, third-party exclusions, and other rights review"
			)
		return source

	def register_entry(entry: dict[str, Any]) -> None:
		rights_stream.write(
			json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")

	def add_document(
		source_id: str,
		text: str,
		record: dict[str, Any],
		source_integrity: dict[str, Any] | None = None,
	) -> None:
		nonlocal global_unique_characters, global_unique_words
		bucket = source_bucket(source_id)
		bucket["candidate_records"] += 1
		source_identifier = (
			record.get("document_id")
			or record.get("record_id")
			or record.get("source_record_id")
			or record.get("pmcid")
			or f"candidate-{bucket['candidate_records']}"
		)
		document_id = f"{source_id}:{source_identifier}"
		profile = get_language_profile(text)
		language_status = str(profile["status"])
		language = str(profile["language"]) if profile.get("language") else None
		bucket["language_status_counts"][language_status] += 1
		if language:
			bucket["language_distribution"][language] += 1
			global_language_counts[language] += 1
		elif language_status in {"mixed", "uncertain"}:
			bucket["language_distribution"][language_status] += 1
			global_language_counts[language_status] += 1
		rights_evidence = source_rights(source_id, record)
		rights_status = str(rights_evidence.get("review_status", "Pending review"))
		technical_status = (
			"Technically verified"
			if source_integrity and source_integrity.get("valid") is True
			else "Pending review"
		)
		digest = hashlib.sha256(_normalize_text(text).encode("utf-8")).hexdigest()
		duplicate_of = first_document_by_hash.get(digest) if text.strip() else None
		quality = quality_findings(text)
		personal_data = pii_findings(text)
		sensitive_data = sensitive_data_findings(text)
		status = rights_status
		exclusion_reasons: list[str] = []
		if not text.strip():
			bucket["empty_documents"] += 1
			status = "Rejected"
			exclusion_reasons.append("empty_candidate_text")
		elif duplicate_of:
			status = "Rejected"
			exclusion_reasons.append("exact_duplicate")
			bucket["source_records_by_disposition"]["exact_duplicate_excluded"] += 1
		elif language_status == "identified" and language != "en":
			status = "Rejected"
			exclusion_reasons.append(f"not_english:{language}")
		else:
			if language_status in {"mixed", "uncertain"}:
				exclusion_reasons.append(f"language_{language_status}")
			if personal_data:
				exclusion_reasons.append("direct_personal_information_pattern")
			if sensitive_data:
				exclusion_reasons.append("sensitive_personal_content_pattern")
			exclusion_reasons.extend(quality)
		bucket["rights_status_counts"][rights_status] += 1
		bucket["technical_status_counts"][technical_status] += 1
		bucket["quality_finding_counts"].update(quality)
		bucket["pii_finding_counts"].update(personal_data)
		bucket["sensitive_finding_counts"].update(sensitive_data)
		if quality:
			quality_document_ids.add(document_id)
		if personal_data:
			pii_document_ids.add(document_id)
		if sensitive_data:
			sensitive_document_ids.add(document_id)
		rights_status_counts[rights_status] += 1
		technical_status_counts[technical_status] += 1
		candidate_status_counts[status] += 1
		quality_finding_counts.update(quality)
		pii_finding_counts.update(personal_data)
		sensitive_finding_counts.update(sensitive_data)
		entry = {
			"record_type": "document_rights_review",
			"document_id": document_id,
			"source_id": source_id,
			"source_record_id": source_identifier,
			"original_source": record.get("source_url")
				or record.get("source")
				or rights_evidence.get("source_url"),
			"source_file": record.get("source_file"),
			"source_file_sha256": record.get("source_file_sha256"),
			"document_text_sha256": (
				hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None),
			"normalized_text_sha256": digest if text else None,
			"exact_duplicate_of": duplicate_of,
			"exact_license_name_and_version": rights_evidence.get(
				"exact_license_name_and_version", record.get("license")),
			"license_evidence": rights_evidence.get("license_evidence", []),
			"commercial_machine_learning_training": rights_evidence.get(
				"commercial_machine_learning_training", "Unknown"),
			"attribution_obligations": rights_evidence.get("attribution_obligations"),
			"attribution_recorded": record.get("attribution"),
			"share_alike_obligations": rights_evidence.get("share_alike_obligations"),
			"third_party_material_exclusions": rights_evidence.get(
				"third_party_material_exclusions"),
			"geographic_or_other_restrictions": rights_evidence.get(
				"geographic_or_other_restrictions"),
			"rights_review_date": rights_evidence.get("rights_review_date"),
			"reviewer": rights_evidence.get("reviewer"),
			"technical_status": technical_status,
			"rights_status": rights_status,
			"status": status,
			"approval_status": "Pending review",
			"training_eligible": False,
			"language_status": language_status,
			"language": language,
			"language_confidence": profile.get("confidence"),
			"language_sample_results": profile.get("sample_languages", []),
			"quality_findings": quality,
			"pii_pattern_findings": personal_data,
			"sensitive_content_findings": sensitive_data,
			"exclusion_reasons": exclusion_reasons,
			"source_integrity": source_integrity,
		}
		register_entry(entry)
		if not text.strip():
			return
		bucket["extracted_documents"] += 1
		bucket["total_characters"] += len(text)
		bucket["total_words"] += len(text.split())
		bucket["estimated_tokens_characters_divided_by_four"] += round(len(text) / 4)
		document_lengths.append(len(text))
		document_word_lengths.append(len(text.split()))
		bucket["document_lengths"].append(len(text))
		bucket["document_word_lengths"].append(len(text.split()))
		source_duplicate = digest in bucket["exact_text_hashes"]
		if not source_duplicate:
			bucket["unique_characters"] += len(text)
			bucket["unique_words"] += len(text.split())
		if duplicate_of is None:
			global_unique_characters += len(text)
			global_unique_words += len(text.split())
		first_document_by_hash.setdefault(digest, document_id)
		bucket["exact_text_hashes"].add(digest)
		global_hashes[digest] += 1
		for subject in _subject_tags(text):
			bucket["subject_document_counts"][subject] += 1
			global_subject_counts[subject] += 1

	def read_jsonl(path: Path, source_id: str, *, compressed: bool = False):
		reader = gzip.open if compressed else open
		with reader(path, "rt", encoding="utf-8") as input_stream:
			for line_number, line in enumerate(input_stream, start=1):
				if not line.strip():
					continue
				try:
					record = json.loads(line)
				except json.JSONDecodeError:
					source_bucket(source_id)["extraction_failures"] += 1
					register_entry({
						"record_type": "malformed_candidate",
						"document_id": f"{source_id}:line-{line_number}",
						"source_id": source_id,
						"source_record_id": line_number,
						"status": "Rejected",
						"rights_status": "Pending review",
						"technical_status": "Pending review",
						"approval_status": "Pending review",
						"exclusion_reasons": ["malformed_jsonl"],
					})
					continue
				yield line_number, record

	medline_path = (
		data_root / "tokenizer" / "extracted" / "medlineplus" / "2026-11-10"
		/ "english_public_domain_summary_candidates_2026-11-10.jsonl"
	)
	manifest_path = data_root / "tokenizer" / "acquisition-manifest.json"
	acquisition_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
	medline_manifest_record = next(
		(record for record in acquisition_manifest.get("records", [])
		 if record.get("source") == "medlineplus"),
		{},
	)
	medline_source_path = Path(medline_manifest_record.get("raw_path", ""))
	if not medline_source_path.is_absolute():
		medline_source_path = repository_root / medline_source_path
	medline_integrity = verify_file(
		medline_source_path, medline_manifest_record.get("sha256"))
	medline_review_path = (
		data_root / "tokenizer" / "reports" / "medlineplus-2026-11-10-review.json"
	)
	medline_review: dict[str, Any] = (
		json.loads(medline_review_path.read_text(encoding="utf-8"))
		if medline_review_path.is_file() else {}
	)
	medline_review_documents = {
		str(document.get("document_id")): document
		for document in medline_review.get("documents", [])
	}
	medline_integrity = {
		**medline_integrity,
		"review_archive_matches_acquisition_manifest": (
			medline_review.get("source", {}).get("source_archive_sha256")
			== medline_manifest_record.get("sha256")),
	}
	medline_integrity["valid"] = (
		medline_integrity["valid"]
		and medline_integrity["review_archive_matches_acquisition_manifest"]
	)
	medline = source_bucket("medlineplus")
	if medline_path.is_file():
		for _, record in read_jsonl(medline_path, "medlineplus"):
			document_review = medline_review_documents.get(
				str(record.get("document_id", "")), {})
			record_integrity = {
				**medline_integrity,
				"document_source_and_extraction_verified": (
					document_review.get("source_verified") is True
				),
				"valid": (
					medline_integrity["valid"]
					and document_review.get("source_verified") is True
				),
			}
			if not record_integrity["valid"]:
				medline["extraction_failures"] += 1
			add_document(
				"medlineplus", str(record.get("text", "")), record,
				record_integrity)
	else:
		medline["extraction_failures"] += 1
	if medline_review:
		medline_summary = medline_review.get("summary", {})
		if isinstance(medline_summary.get("source_xml_english_records"), int):
			add_source_documents(
				"medlineplus", medline_summary["source_xml_english_records"])
		medline["source_records_by_disposition"]["missing_text"] += int(
			medline_summary.get("missing_source_records_without_summary", 0) or 0)
		for missing in medline_review.get("missing_candidate_source_records", []):
			register_entry({
				"record_type": "excluded_source_document",
				"document_id": f"medlineplus:{missing.get('document_id', 'unknown')}",
				"source_id": "medlineplus",
				"source_record_id": missing.get("document_id"),
				"original_source": missing.get("source_url"),
				"status": "Rejected",
				"rights_status": "Requires further investigation",
				"technical_status": (
					"Technically verified" if medline_integrity["valid"]
					else "Pending review"),
				"approval_status": "Pending review",
				"exclusion_reasons": [missing.get("disposition", "source_record_missing")],
				"summary_character_count": missing.get("summary_character_count"),
			})
	medline["storage_bytes"] += int(medline_manifest_record.get("file_size_bytes", 0))
	medline["storage_bytes"] += int(medline_manifest_record.get("extracted_size_bytes", 0))

	pmc_root = data_root / "tokenizer"
	pmc_manifest = json.loads((pmc_root / "acquisition-manifest.json").read_text(encoding="utf-8"))
	pmc = source_bucket("pmc")
	pmc_records = [record for record in pmc_manifest.get("records", [])
		if record.get("source") == "pmc"]
	add_source_documents("pmc", len(pmc_records))
	for record in pmc_records:
		pmc["storage_bytes"] += int(record.get("file_size_bytes", 0))
		pmc["storage_bytes"] += int(record.get("extracted_size_bytes", 0))
		raw_path = Path(record.get("raw_path", ""))
		if not raw_path.is_absolute():
			raw_path = repository_root / raw_path
		source_integrity = verify_file(raw_path, record.get("sha256"))
		extracted_path = Path(record.get("extracted_path", ""))
		if not extracted_path.is_absolute():
			extracted_path = repository_root / extracted_path
		if not extracted_path.is_file():
			pmc["extraction_failures"] += 1
			register_entry({
				"record_type": "document_rights_review",
				"document_id": record.get("article_metadata", {}).get(
					"pmcid", raw_path.stem),
				"source_id": "pmc",
				"source_record_id": record.get("article_metadata", {}).get(
					"pmcid", raw_path.stem),
				"source_file": str(raw_path),
				"source_file_sha256": record.get("sha256"),
				"exact_license_name_and_version": record.get("license"),
				"license_evidence": record.get("article_metadata", {}).get(
					"license_references", []),
				"status": "Requires further investigation",
				"rights_status": "Requires further investigation",
				"technical_status": "Pending review",
				"approval_status": "Pending review",
				"exclusion_reasons": ["extracted_candidate_missing"],
				"source_integrity": source_integrity,
			})
			continue
		extracted = json.loads(extracted_path.read_text(encoding="utf-8"))
		pmc_integrity = dict(source_integrity)
		try:
			article, metadata = _pmc_article_from_oai(
				raw_path.read_bytes(),
				str(record.get("article_metadata", {}).get("pmcid", raw_path.stem)),
			)
			pmc_integrity.update({
				"extracted_text_matches_source": (
					_pmc_training_text(article) == extracted.get("text")),
				"article_metadata_matches_manifest": (
					metadata == record.get("article_metadata")),
				"license_matches_extraction": (
					metadata.get("license_classes") == [extracted.get("license")]),
				"attribution_matches_extraction": (
					extracted.get("attribution")
					== _pmc_attribution(metadata, metadata["pmcid"])),
			})
			pmc_integrity["valid"] = (
				source_integrity["valid"]
				and all(pmc_integrity[key] for key in (
					"extracted_text_matches_source",
					"article_metadata_matches_manifest",
					"license_matches_extraction",
					"attribution_matches_extraction",
				))
			)
		except (AcquisitionError, OSError, ValueError, ET.ParseError) as exc:
			pmc_integrity.update({
				"valid": False,
				"verification_error": f"{type(exc).__name__}: {exc}",
			})
		record_for_rights = {
			**extracted,
			"source_file": str(raw_path),
			"source_file_sha256": record.get("sha256"),
			"license_references": record.get("article_metadata", {}).get(
				"license_references", []),
		}
		add_document(
			"pmc", str(extracted.get("text", "")), record_for_rights, pmc_integrity)

	fleurs_root = (
		data_root / "quarantine" / "candidates" / "google-fleurs"
		/ "70bb2e84b976b7e960aa89f1c648e09c59f894dd"
	)
	fleurs = source_bucket("google_fleurs_en")
	fleurs_file = fleurs_root / "candidate_records.jsonl"
	fleurs_manifest_path = fleurs_root / "candidate_manifest.json"
	fleurs_manifest: dict[str, Any] = {}
	if fleurs_manifest_path.is_file():
		fleurs_manifest = json.loads(fleurs_manifest_path.read_text(encoding="utf-8"))
		fleurs_counts = fleurs_manifest.get("counts", {})
		if isinstance(fleurs_counts.get("input_rows"), int):
			add_source_documents("google_fleurs_en", fleurs_counts["input_rows"])
		fleurs["source_records_by_disposition"]["other_filtered"] += int(
			fleurs_counts.get("excluded_records", 0))
	fleurs_raw_root = (
		data_root / "raw" / "candidates" / "google-fleurs"
		/ "70bb2e84b976b7e960aa89f1c648e09c59f894dd"
	)
	fleurs_source_file = fleurs_raw_root / "data" / "en_us" / "train.tsv"
	fleurs_source_integrity = verify_file(
		fleurs_source_file, fleurs_manifest.get("source", {}).get("source_file_sha256"))
	if fleurs_file.is_file():
		for _, record in read_jsonl(fleurs_file, "google_fleurs_en"):
			text = str(record.get("text", ""))
			record_integrity = {
				**fleurs_source_integrity,
				"candidate_text_hash_matches": (
					hashlib.sha256(text.encode("utf-8")).hexdigest()
					== record.get("text_sha256")),
			}
			record_integrity["valid"] = (
				fleurs_source_integrity["valid"]
				and record_integrity["candidate_text_hash_matches"]
			)
			add_document("google_fleurs_en", text, record, record_integrity)
	fleurs_exclusions_path = fleurs_root / "reason_coded_exclusions.jsonl"
	if fleurs_exclusions_path.is_file():
		for _, excluded in read_jsonl(fleurs_exclusions_path, "google_fleurs_en"):
			reasons = excluded.get("reasons", [])
			register_entry({
				"record_type": "excluded_source_document",
				"document_id": f"google_fleurs_en:{excluded.get('record_id', 'unknown')}",
				"source_id": "google_fleurs_en",
				"source_record_id": excluded.get("record_id"),
				"source_row": excluded.get("source_row"),
				"status": "Rejected",
				"rights_status": "Requires further investigation",
				"technical_status": (
					"Technically verified" if fleurs_source_integrity["valid"]
					else "Pending review"),
				"approval_status": "Pending review",
				"exclusion_reasons": reasons,
				"duplicate_of_source_record_id": excluded.get("duplicate_of_record_id"),
			})
	fleurs["storage_bytes"] = sum(
		path.stat().st_size for path in fleurs_root.rglob("*") if path.is_file()
	)
	if fleurs_source_file.is_file():
		fleurs["storage_bytes"] += fleurs_source_file.stat().st_size
	else:
		fleurs["source_file_storage_unmeasured"] = str(fleurs_source_file)
	if not fleurs_file.is_file():
		fleurs["extraction_failures"] += 1

	specialized_manifest_path = (
		data_root / "quarantine" / "mental_health" / "specialized" / "dataset_manifest.json"
	)
	specialized_manifest = json.loads(specialized_manifest_path.read_text(encoding="utf-8"))
	for dataset in specialized_manifest.get("datasets", []):
		dataset_id = dataset["dataset_id"]
		bucket = source_bucket(dataset_id)
		for file_record in dataset.get("files", []):
			processing = file_record.get("processing")
			if processing != "preserved_original_archive_not_parsed":
				records = int(file_record.get("records", 0) or 0)
				duplicate_representation = (
					processing == "audited_but_not_emitted_duplicate_representation")
				add_source_documents(
					dataset_id, records, independent=not duplicate_representation)
				if duplicate_representation:
					bucket["source_records_by_disposition"][
						"duplicate_representation_not_independent"] += records
			dispositions = bucket["source_records_by_disposition"]
			for field, disposition in (
				("invalid_records", "invalid"),
				("incomplete_records", "incomplete"),
				("missing_text_records", "missing_text"),
				("direct_pii_pattern_records_quarantined", "direct_pii_quarantined"),
				("sensitive_personal_pattern_records_quarantined", "sensitive_personal_quarantined"),
				("exact_duplicate_records_excluded", "exact_duplicate_excluded"),
			):
				dispositions[disposition] += int(file_record.get(field, 0) or 0)
			source_path = Path(file_record.get("source_file", ""))
			if not source_path.is_absolute():
				source_path = repository_root / source_path
			source_integrity = verify_file(
				source_path, file_record.get("source_file_sha256"))
			if source_path.is_file():
				bucket["storage_bytes"] += source_path.stat().st_size
			excluded_counts = {
				"invalid_records": int(file_record.get("invalid_records", 0) or 0),
				"incomplete_records": int(file_record.get("incomplete_records", 0) or 0),
				"missing_text_records": int(file_record.get("missing_text_records", 0) or 0),
				"direct_pii_pattern_records_quarantined": int(
					file_record.get("direct_pii_pattern_records_quarantined", 0) or 0),
				"sensitive_personal_pattern_records_quarantined": int(
					file_record.get("sensitive_personal_pattern_records_quarantined", 0) or 0),
				"exact_duplicate_records_excluded": int(
					file_record.get("exact_duplicate_records_excluded", 0) or 0),
			}
			for reason, count in excluded_counts.items():
				if count:
					register_entry({
						"record_type": "aggregate_exclusion",
						"document_id": None,
						"source_id": dataset_id,
						"source_file": str(source_path),
						"source_file_sha256": file_record.get("source_file_sha256"),
						"source_record_ids_persisted": False,
						"exclusion_reason": reason,
						"record_count": count,
						"status": "Requires further investigation",
						"rights_status": "Requires further investigation",
						"technical_status": (
							"Technically verified" if source_integrity["valid"]
							else "Pending review"),
						"approval_status": "Pending review",
						"limitation": (
							"Previous processor persisted this exclusion count but not "
							"document-level identifiers; raw source remains preserved."
						),
					})
			processed = file_record.get("processed_file")
			if not processed:
				if int(file_record.get("accepted_records", 0) or 0) > 0:
					bucket["extraction_failures"] += 1
				continue
			processed_path = Path(processed)
			if not processed_path.is_absolute():
				processed_path = repository_root / processed_path
			if not processed_path.is_file():
				bucket["extraction_failures"] += 1
				continue
			bucket["storage_bytes"] += processed_path.stat().st_size
			processed_integrity = verify_file(
				processed_path, file_record.get("processed_file_sha256"))
			record_integrity = {
				"source_file": source_integrity,
				"processed_candidate_file": processed_integrity,
				"valid": source_integrity["valid"] and processed_integrity["valid"],
			}
			if not record_integrity["valid"]:
				bucket["extraction_failures"] += 1
			for _, record in read_jsonl(processed_path, dataset_id, compressed=True):
				record_for_rights = {
					**record,
					"source_file": str(source_path),
					"source_file_sha256": file_record.get("source_file_sha256"),
				}
				add_document(
					dataset_id,
					_candidate_text(record),
					record_for_rights,
					record_integrity,
				)
	for bucket in source_stats.values():
		documents = bucket["extracted_documents"]
		unique = len(bucket.pop("exact_text_hashes"))
		bucket["unique_documents"] = unique
		bucket["exact_duplicate_documents"] = documents - unique
		bucket["exact_duplicate_rate"] = (
			(documents - unique) / documents if documents else 0
		)
		bucket["average_characters_per_document"] = (
			bucket["total_characters"] / documents if documents else 0
		)
		bucket["average_words_per_document"] = (
			bucket["total_words"] / documents if documents else 0
		)
		bucket["median_characters_per_document"] = (
			statistics.median(bucket["document_lengths"])
			if bucket["document_lengths"] else 0
		)
		bucket["median_words_per_document"] = (
			statistics.median(bucket["document_word_lengths"])
			if bucket["document_word_lengths"] else 0
		)
		bucket.pop("document_lengths")
		bucket.pop("document_word_lengths")
		bucket["language_distribution"] = dict(sorted(bucket["language_distribution"].items()))
		bucket["language_status_counts"] = dict(sorted(bucket["language_status_counts"].items()))
		bucket["subject_document_counts"] = dict(sorted(bucket["subject_document_counts"].items()))
		for count_field in (
			"rights_status_counts",
			"technical_status_counts",
			"quality_finding_counts",
			"pii_finding_counts",
			"sensitive_finding_counts",
		):
			bucket[count_field] = dict(sorted(bucket[count_field].items()))
	combined_documents = sum(item["extracted_documents"] for item in source_stats.values())
	combined_unique_documents = len(global_hashes)
	known_source_counts = [
		item["source_documents"] for item in source_stats.values()
		if item["source_documents"] is not None
	]
	known_input_counts = [
		item["source_input_records_including_duplicate_representations"]
		for item in source_stats.values()
		if item["source_input_records_including_duplicate_representations"] is not None
	]
	unknown_source_count_datasets = [
		source_id for source_id, item in source_stats.items()
		if item["source_documents"] is None
	]
	measures = ("candidate_records", "extracted_documents", "empty_documents",
		"extraction_failures", "total_characters", "total_words",
		"unique_characters", "unique_words",
		"estimated_tokens_characters_divided_by_four", "storage_bytes",
		"training_eligible_documents")
	combined = {key: sum(item[key] for item in source_stats.values()) for key in measures}
	combined.update({
		"source_documents": (
			sum(known_source_counts) if not unknown_source_count_datasets else None),
		"source_input_records_including_duplicate_representations": (
			sum(known_input_counts) if not unknown_source_count_datasets else None),
		"source_document_count_unknown_datasets": unknown_source_count_datasets,
		"source_records_by_disposition": {
			reason: sum(
				item["source_records_by_disposition"][reason]
				for item in source_stats.values()
			)
			for reason in next(iter(source_stats.values()))["source_records_by_disposition"]
		} if source_stats else {},
		"unique_documents_after_cross_source_exact_normalization": combined_unique_documents,
		"exact_duplicate_documents_within_and_across_sources": (
			combined_documents - combined_unique_documents),
		"exact_duplicate_rate_within_and_across_sources": (
			(combined_documents - combined_unique_documents) / combined_documents
			if combined_documents else 0),
		"average_characters_per_document": (
			combined["total_characters"] / combined_documents if combined_documents else 0),
		"average_words_per_document": (
			combined["total_words"] / combined_documents if combined_documents else 0),
		"median_characters_per_document": (
			statistics.median(document_lengths) if document_lengths else 0),
		"median_words_per_document": (
			statistics.median(document_word_lengths) if document_word_lengths else 0),
		"unique_characters_after_cross_source_exact_normalization": global_unique_characters,
		"unique_words_after_cross_source_exact_normalization": global_unique_words,
		"documents_with_unidentified_language": (
			global_language_counts["mixed"] + global_language_counts["uncertain"]),
		"mixed_language_documents": global_language_counts["mixed"],
		"uncertain_language_documents": global_language_counts["uncertain"],
		"identified_non_english_documents": sum(
			count for language, count in global_language_counts.items()
			if language not in {"en", "mixed", "uncertain"}),
		"documents_with_suspected_direct_personal_information": len(pii_document_ids),
		"documents_with_suspected_sensitive_personal_content": len(sensitive_document_ids),
		"documents_pending_rights_review": sum(
			rights_status_counts[status]
			for status in ("Pending review", "Requires further investigation")),
		"documents_rejected": candidate_status_counts["Rejected"],
		"documents_approved_for_commercial_tokenizer_training": candidate_status_counts[
			"Approved for commercial tokenizer training"],
		"unique_usable_words_after_rights_and_quality_approval": 0,
		"unique_usable_characters_after_rights_and_quality_approval": 0,
		"documents_with_quality_findings": len(quality_document_ids),
	})
	mesh_review_path = data_root / "tokenizer" / "reports" / "mesh-2026-review.json"
	mesh_review = json.loads(mesh_review_path.read_text(encoding="utf-8")) if mesh_review_path.is_file() else {}
	mesh_archive = data_root / "raw" / "candidates" / "nlm-mesh" / "2026" / "desc2026.gz"
	mesh_candidate = data_root / "quarantine" / "candidates" / "nlm-mesh" / "2026" / "mesh-terms-candidate.json"
	mesh_storage_bytes = sum(
		path.stat().st_size for path in (mesh_archive, mesh_candidate) if path.is_file()
	)
	language_cache.commit()
	language_cache_entry_count = language_cache.execute(
		"SELECT COUNT(*) FROM language_profiles").fetchone()[0]
	language_cache.close()
	rights_temp.flush()
	rights_stream.close()
	rights_temp.flush()
	os.fsync(rights_temp.fileno())
	rights_temp.close()
	os.replace(rights_temp.name, document_rights_register_path)
	with gzip.open(document_rights_register_path, "rt", encoding="utf-8") as ledger:
		rights_register_entries = sum(1 for _ in ledger)
	report = {
		"schema_version": 1,
		"report_type": "reproducible_candidate_corpus_and_rights_inventory",
		"generated_at": _utc_now(),
		"measurement_policy": {
			"characters": "Python Unicode character count in stored candidate text",
			"words": "whitespace-delimited word count",
			"estimated_tokens": "sum of rounded document character count / 4; heuristic, not model tokenizer output",
			"exact_duplicates": "SHA-256 of casefolded, whitespace-normalized text, within and across measured sources",
			"language": (
				"langdetect document-level identification with fixed seed 1729 and minimum top probability 0.85; texts over 2400 normalized characters are sampled at beginning, middle, and end; confident sample disagreement is labeled mixed and low-confidence or too-short input uncertain"),
			"language_uncertainty": (
				"mixed and uncertain are explicit buckets; no candidate source is assumed English"),
			"personal_information": (
				"existing direct-identifier and sensitive-personal pattern detectors; findings are flags for human review, not comprehensive detection"),
			"source_document_counts": (
				"source inventory rows where available; unknown is distinct from zero; candidate_records counts parsed records included in stored candidate text files"),
			"source_record_dispositions": (
				"reason counters may overlap and are not an additive partition of source rows"),
			"rights_approval": (
				"source and document records retain pending/requires-investigation status; technical checksum verification never grants rights or tokenizer-training approval"),
			"median_length": "median uses per-document character/whitespace word counts for extracted candidate records",
		},
		"source_level_rights_register": {
			"path": str(rights_source_register_path.resolve()),
			"schema_version": rights_source_register.get("schema_version"),
			"status_values": rights_source_register.get("status_values", []),
			"sources": rights_sources,
			"source_status_counts": {
				source_id: {
					"status": source.get("review_status", "Pending review"),
					"approval_status": source.get("approval_status", "Pending review"),
					"review_date": source.get("rights_review_date"),
					"reviewer": source.get("reviewer"),
				}
				for source_id, source in rights_sources.items()
			},
		},
		"document_level_rights_register": {
			"path": str(document_rights_register_path.resolve()),
			"record_count": rights_register_entries,
			"compression": "gzip",
			"contains_candidate_text": False,
			"record_content": (
				"Document identifiers, text hashes, exact license/evidence, rights status, attribution, language, quality/PII flags, source-integrity checks, and reason-coded exclusions; no candidate text."),
		},
		"language_measurement_cache": {
			"path": str(language_cache_path.resolve()),
			"algorithm_version": 1,
			"cache_hits_this_run": language_cache_hits,
			"cache_misses_this_run": language_cache_misses,
			"entry_count": language_cache_entry_count,
			"purpose": (
				"Persist language profiles across interrupted measurements; cache key "
				"uses normalized candidate text and does not change corpus counts."),
		},
		"combined_candidate_documents": combined,
		"total_measured_candidate_storage_bytes_including_mesh": (
			combined["storage_bytes"] + mesh_storage_bytes),
		"language_distribution": dict(sorted(global_language_counts.items())),
		"rights_status_counts": dict(sorted(rights_status_counts.items())),
		"technical_status_counts": dict(sorted(technical_status_counts.items())),
		"candidate_status_counts": dict(sorted(candidate_status_counts.items())),
		"quality_finding_counts": dict(sorted(quality_finding_counts.items())),
		"pii_finding_counts": dict(sorted(pii_finding_counts.items())),
		"sensitive_finding_counts": dict(sorted(sensitive_finding_counts.items())),
		"subject_document_counts": dict(sorted(global_subject_counts.items())),
		"datasets": source_stats,
		"source_file_integrity_checks": list(integrity_cache.values()),
		"terminology_not_counted_as_documents": {
			"mesh_2026": {
				"source_archive_bytes": mesh_archive.stat().st_size if mesh_archive.is_file() else None,
				"candidate_bytes": mesh_candidate.stat().st_size if mesh_candidate.is_file() else None,
				"descriptor_count": mesh_review.get("extraction", {}).get("descriptor_records"),
				"term_entry_count": mesh_review.get("extraction", {}).get("raw_term_entries"),
				"unique_term_count": mesh_review.get("extraction", {}).get(
					"unique_casefolded_whitespace_normalized_terms"),
				"approval_status": mesh_review.get("approval_status", "pending"),
				"training_eligible_documents": 0,
			},
		},
		"limitations": [
			"Specialized MentalChat16K and Kaggle candidate row counts are not evidence of reuse rights or foundation-pretraining suitability.",
			"Language identification is probabilistic; mixed/short texts and the three-window sample policy can produce uncertain or missed mixed-language labels.",
			"Near-duplicate detection across the full corpus is not performed; only exact normalized text duplicates are counted.",
			"Prior specialized-processing manifests retain aggregate counts, but not all rejected source-record identifiers; raw source files remain preserved, and aggregate-only exclusions are explicitly recorded in the document rights ledger.",
			"Existing privacy pattern screening is not comprehensive de-identification.",
			"MeSH descriptor/synonym terms are terminology entries, not document text volume.",
			"Estimated tokens are not tokenizer-measured.",
		],
	}
	report_path.parent.mkdir(parents=True, exist_ok=True)
	report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
	return report


def review_mesh_candidate(
	archive_path: Path, candidate_path: Path, report_path: Path
) -> dict[str, Any]:
	archive_path = archive_path.resolve(strict=True)
	candidate_path = candidate_path.resolve(strict=True)
	candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
	archive_sha256 = sha256_file(archive_path)
	if candidate.get("source", {}).get("source_file_sha256") != archive_sha256:
		raise ValueError("MeSH candidate source checksum does not match the supplied archive")

	descriptor_count = 0
	term_entries: list[str] = []
	preferred_record_terms = 0
	descriptor_names: list[str] = []
	replacement_chars = 0
	with gzip.open(archive_path, "rb") as source:
		for _, element in ET.iterparse(source, events=("end",)):
			if _local_name(element.tag) != "descriptorrecord":
				continue
			descriptor_count += 1
			for node in element.iter():
				if _local_name(node.tag) == "descriptorname":
					name = next(
						("".join(child.itertext()).strip() for child in node
						 if _local_name(child.tag) == "string"),
						"",
					)
					if name:
						descriptor_names.append(" ".join(name.split()))
					break
			preferred_record_terms += sum(
				1 for node in element.iter()
				if _local_name(node.tag) == "term" and node.attrib.get("RecordPreferredTermYN") == "Y"
			)
			for node in element.iter():
				if _local_name(node.tag) != "term":
					continue
				value = next(
					("".join(child.itertext()).strip() for child in node
					 if _local_name(child.tag) == "string"),
					"",
				)
				if value:
					term_entries.append(" ".join(value.split()))
					replacement_chars += value.count("\ufffd")
			element.clear()

	term_occurrences: Counter[str] = Counter()
	term_samples: dict[str, str] = {}
	normalized: dict[str, str] = {}
	for term in term_entries:
		key = _normalize_text(term)
		term_occurrences[key] += 1
		term_samples.setdefault(key, term)
		if key not in normalized:
			normalized[key] = term
	descriptor_name_occurrences: Counter[str] = Counter()
	descriptor_name_samples: dict[str, str] = {}
	for term in descriptor_names:
		key = _normalize_text(term)
		descriptor_name_occurrences[key] += 1
		descriptor_name_samples.setdefault(key, term)
		if key not in normalized:
			normalized[key] = term
	unique_terms = sorted(normalized.values(), key=str.casefold)
	terms_hash = hashlib.sha256(
		json.dumps(unique_terms, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
	).hexdigest()
	candidate_terms = candidate.get("terms", [])
	candidate_hash = hashlib.sha256(
		json.dumps(candidate_terms, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
	).hexdigest()
	candidate_hash_matches = (
		candidate_hash == candidate.get("terms_sha256")
		and terms_hash == candidate.get("terms_sha256")
	)
	pref_terms = preferred_record_terms
	synonym_entries = len(term_entries) - pref_terms
	top_term_duplicates = sorted(
		(
			{"term": term_samples[key], "extra_occurrences": count - 1}
			for key, count in term_occurrences.items() if count > 1
		),
		key=lambda item: (-item["extra_occurrences"], item["term"].casefold()),
	)
	top_descriptor_name_duplicates = sorted(
		(
			{"term": descriptor_name_samples[key], "extra_occurrences": count - 1}
			for key, count in descriptor_name_occurrences.items() if count > 1
		),
		key=lambda item: (-item["extra_occurrences"], item["term"].casefold()),
	)
	report = {
		"schema_version": 1,
		"report_type": "mesh_2026_candidate_review",
		"generated_at": _utc_now(),
		"source": {
			"name": "Medical Subject Headings (MeSH) 2026 descriptor XML",
			"publisher": "U.S. National Library of Medicine",
			"official_source_page": "https://www.nlm.nih.gov/databases/download/mesh.html",
			"official_download_url": candidate.get("source", {}).get("url"),
			"terms_and_conditions_url": MESH_TERMS_URL,
			"release": candidate.get("source", {}).get("version"),
			"source_archive": str(archive_path),
			"source_archive_bytes": archive_path.stat().st_size,
			"source_archive_sha256": archive_sha256,
			"provenance_status": "hash_matches_candidate_source_record; original download manifest must also match",
			"license_status": "NLM terms apply; attribution and non-endorsement required; commercial-training status pending review",
			"required_attribution": "Courtesy of the U.S. National Library of Medicine",
			"non_endorsement_required": True,
		},
		"extraction": {
			"descriptor_records": descriptor_count,
			"descriptor_name_entries": len(descriptor_names),
			"descriptor_records_with_record_preferred_term": pref_terms,
			"nonpreferred_synonym_entries": synonym_entries,
			"raw_term_entries": len(term_entries),
			"unique_casefolded_whitespace_normalized_terms": len(unique_terms),
			"descriptor_name_entries_already_in_term_list": sum(
				1 for term in descriptor_names if _normalize_text(term) in term_occurrences
			),
			"duplicate_term_keys": sum(count > 1 for count in term_occurrences.values()),
			"duplicate_extra_occurrences": sum(
				count - 1 for count in term_occurrences.values() if count > 1
			),
			"duplicate_descriptor_name_keys": sum(
				count > 1 for count in descriptor_name_occurrences.values()
			),
			"duplicate_descriptor_name_extra_occurrences": sum(
				count - 1 for count in descriptor_name_occurrences.values() if count > 1
			),
			"terms_with_unicode_replacement_characters": replacement_chars,
			"archive_parse_completed": True,
			"candidate_term_count": candidate.get("term_count"),
			"candidate_term_sha256_recomputed": candidate_hash,
			"archive_term_sha256_recomputed": terms_hash,
			"candidate_hash_and_extraction_match": candidate_hash_matches,
			"sample_duplicate_terms": top_term_duplicates[:100],
			"sample_duplicate_descriptor_names": top_descriptor_name_duplicates[:100],
		},
		"review_status": "pending_rights_and_attribution_review",
		"approval_status": "pending",
		"training_eligible": False,
		"limitations": [
			"A matching official-source hash and complete XML parse establish provenance and extraction integrity, not a blanket commercial-training license.",
			"MeSH terms may be identifiers or terminology; descriptor/synonym counts are not document counts or a specialist benchmark approval.",
		],
	}
	report_path.parent.mkdir(parents=True, exist_ok=True)
	report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
	return report


def main(argv: list[str] | None = None) -> int:
	parser = argparse.ArgumentParser(description="Review existing NLM data candidates without granting training approval")
	parser.add_argument("--medlineplus", action="store_true", help="Review MedlinePlus archive and extracted candidates")
	parser.add_argument("--pmc", action="store_true", help="Verify and review acquired PMC articles")
	parser.add_argument("--mesh", action="store_true", help="Review MeSH archive and extracted terms")
	parser.add_argument("--corpus", action="store_true", help="Measure acquired candidate corpus volumes and duplicates")
	parser.add_argument("--output-dir", type=Path, default=Path("data/tokenizer/reports"))
	parser.add_argument("--data-root", type=Path, default=Path("data"))
	parser.add_argument(
		"--rights-source-register",
		type=Path,
		default=Path("configs/corpus-rights-register.json"),
	)
	parser.add_argument(
		"--document-rights-register",
		type=Path,
		help="Output JSONL path; defaults to <output-dir>/document-rights-register.jsonl",
	)
	parser.add_argument(
		"--language-cache",
		type=Path,
		help="Persistent language profile cache; defaults beside the corpus report",
	)
	parser.add_argument(
		"--medlineplus-archive",
		type=Path,
		default=Path("data/tokenizer/raw/medlineplus/mplus_topics_compressed_2026-11-10.zip"),
	)
	parser.add_argument(
		"--medlineplus-candidates",
		type=Path,
		default=Path("data/tokenizer/extracted/medlineplus/2026-11-10/english_public_domain_summary_candidates_2026-11-10.jsonl"),
	)
	parser.add_argument(
		"--mesh-archive", type=Path, default=Path("data/raw/candidates/nlm-mesh/2026/desc2026.gz"))
	parser.add_argument(
		"--mesh-candidate",
		type=Path,
		default=Path("data/quarantine/candidates/nlm-mesh/2026/mesh-terms-candidate.json"),
	)
	args = parser.parse_args(argv)
	if not any((args.medlineplus, args.pmc, args.mesh, args.corpus)):
		parser.error("select --medlineplus, --pmc, --mesh, and/or --corpus")
	reports = []
	if args.medlineplus:
		manifest_path = args.medlineplus_archive.parents[2] / "acquisition-manifest.json"
		expected_sha256 = None
		if manifest_path.is_file():
			manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
			expected_sha256 = next(
				(
					record["sha256"] for record in manifest.get("records", [])
					if record.get("source") == "medlineplus"
					and Path(record.get("raw_path", "")).resolve() == args.medlineplus_archive.resolve()
				),
				None,
			)
		report = review_medlineplus(
			args.medlineplus_archive,
			args.medlineplus_candidates,
			args.output_dir / "medlineplus-2026-11-10-review.json",
			expected_archive_sha256=expected_sha256,
		)
		reports.append(report["summary"])
	if args.pmc:
		report = review_pmc_candidates(
			args.data_root / "tokenizer" / "acquisition-manifest.json",
			args.output_dir / "pmc-article-review.json",
		)
		reports.append(report["summary"])
	if args.mesh:
		report = review_mesh_candidate(
			args.mesh_archive,
			args.mesh_candidate,
			args.output_dir / "mesh-2026-review.json",
		)
		reports.append(report["extraction"])
	if args.corpus:
		report = build_candidate_corpus_statistics(
			args.data_root,
			args.output_dir / "candidate-corpus-statistics.json",
			rights_source_register_path=args.rights_source_register,
			document_rights_register_path=args.document_rights_register,
			language_cache_path=args.language_cache,
		)
		reports.append(report["combined_candidate_documents"])
	print(json.dumps(reports, ensure_ascii=False, indent=2))
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
