from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from typing import Any

SYNTHETIC_TOKENIZER_DATASET_CLASS = "synthetic_tokenizer_corpus"
SYNTHETIC_DOMAIN_COVERAGE = (
	"core_mental_health",
	"wellbeing_and_coping",
	"help_seeking_and_support",
)
SYNTHETIC_LANGUAGE_REGISTERS = (
	"formal",
	"plain_language",
	"conversational",
	"community_variant",
)
SYNTHETIC_QUALITY_RATE_LIMITS = {
	"exact_duplicate_rate": 0.01,
	"near_duplicate_rate": 0.05,
	"exact_contamination_rate": 0.0,
	"near_contamination_rate": 0.01,
}


def _is_sha256(value: Any) -> bool:
	return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _canonical_sha256(value: Any) -> str:
	encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
	return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _require_text(mapping: dict[str, Any], key: str) -> str:
	value = mapping.get(key)
	if not isinstance(value, str) or not value.strip():
		raise ValueError(f"Synthetic corpus metadata requires non-empty {key}")
	return value.strip()


def _require_number(
	mapping: dict[str, Any], key: str, *, minimum: float | None = None,
	maximum: float | None = None,
) -> int | float:
	value = mapping.get(key)
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise TypeError(f"Synthetic corpus assessment requires numeric {key}")
	if minimum is not None and value < minimum:
		raise ValueError(f"Synthetic corpus assessment {key} must be at least {minimum}")
	if maximum is not None and value > maximum:
		raise ValueError(f"Synthetic corpus assessment {key} must be at most {maximum}")
	return value


def _require_integer(
	mapping: dict[str, Any], key: str, *, minimum: int | None = None,
	maximum: int | None = None,
) -> int:
	value = mapping.get(key)
	if isinstance(value, bool) or not isinstance(value, int):
		raise TypeError(f"Synthetic corpus assessment requires integer {key}")
	if minimum is not None and value < minimum:
		raise ValueError(f"Synthetic corpus assessment {key} must be at least {minimum}")
	if maximum is not None and value > maximum:
		raise ValueError(f"Synthetic corpus assessment {key} must be at most {maximum}")
	return value


def _contains_secret_field(value: Any) -> bool:
	if isinstance(value, dict):
		return any(
			any(term in str(key).casefold() for term in ("secret", "password", "api_key", "access_token"))
			or _contains_secret_field(item)
			for key, item in value.items()
		)
	if isinstance(value, list):
		return any(_contains_secret_field(item) for item in value)
	return False


def validate_synthetic_source_metadata(
	dataset_class: str,
	provenance: dict[str, Any] | None,
	assessment: dict[str, Any] | None,
) -> None:
	"""Validate and threshold-check declared synthetic corpus provenance and review evidence."""
	if dataset_class != SYNTHETIC_TOKENIZER_DATASET_CLASS:
		if provenance is not None or assessment is not None:
			raise ValueError(
				"Synthetic provenance requires dataset_class=synthetic_tokenizer_corpus; "
				"do not reclassify synthetic data")
		return

	if not isinstance(provenance, dict) or not isinstance(assessment, dict):
		raise TypeError(
			"synthetic_tokenizer_corpus requires synthetic_provenance and "
			"synthetic_quality_assessment")
	for key in ("generator_id", "model_name", "model_version", "prompt_version"):
		_require_text(provenance, key)
	generation_config = provenance.get("generation_config")
	if not isinstance(generation_config, dict) or not generation_config:
		raise ValueError("Synthetic provenance requires a non-empty generation_config object")
	if _contains_secret_field(generation_config):
		raise ValueError("Synthetic generation_config must not contain credentials or secret fields")
	if not _is_sha256(provenance.get("generation_config_sha256")) or (
		provenance["generation_config_sha256"] != _canonical_sha256(generation_config)
	):
		raise ValueError("Synthetic generation_config_sha256 does not match generation_config")
	if not _is_sha256(provenance.get("prompt_sha256")):
		raise ValueError("Synthetic provenance prompt_sha256 must be a SHA-256 digest")
	try:
		generated_at = datetime.fromisoformat(
			_require_text(provenance, "generated_at").replace("Z", "+00:00"))
	except ValueError as exc:
		raise ValueError("Synthetic generated_at must be an ISO-8601 timestamp") from exc
	if generated_at.utcoffset() is None:
		raise ValueError("Synthetic generated_at must include a timezone")
	if generated_at > datetime.now(generated_at.tzinfo):
		raise ValueError("Synthetic generated_at cannot be in the future")
	lineage = provenance.get("dataset_lineage")
	if not isinstance(lineage, list) or not lineage:
		raise ValueError("Synthetic provenance requires dataset_lineage entries")
	lineage_ids = []
	for item in lineage:
		if not isinstance(item, dict):
			raise TypeError("Each synthetic dataset_lineage entry must be an object")
		lineage_ids.append(_require_text(item, "lineage_id"))
		if not _is_sha256(item.get("sha256")):
			raise ValueError("Each synthetic dataset_lineage entry requires a SHA-256 digest")
	if len(lineage_ids) != len(set(lineage_ids)):
		raise ValueError("Synthetic dataset_lineage identifiers must be unique")

	if assessment.get("assessment_version") != 1:
		raise ValueError("Unsupported synthetic quality assessment version")
	for key in ("assessor", "evidence_ref", "rubric_version"):
		_require_text(assessment, key)
	try:
		assessed_at = date.fromisoformat(_require_text(assessment, "assessed_at"))
	except ValueError as exc:
		raise ValueError("Synthetic assessed_at must use ISO date format YYYY-MM-DD") from exc
	if assessed_at > date.today():
		raise ValueError("Synthetic assessed_at cannot be in the future")
	if not _is_sha256(assessment.get("evidence_sha256")):
		raise ValueError("Synthetic evidence_sha256 must be a SHA-256 digest")

	document_hashes = assessment.get("document_sha256s")
	if (
		not isinstance(document_hashes, list)
		or not document_hashes
		or any(not _is_sha256(value) for value in document_hashes)
		or len(document_hashes) != len(set(document_hashes))
		or document_hashes != sorted(document_hashes)
	):
		raise ValueError("Synthetic document_sha256s must be a sorted, unique list of SHA-256 digests")
	if assessment.get("corpus_sha256") != synthetic_corpus_sha256(document_hashes):
		raise ValueError("Synthetic corpus_sha256 does not match document_sha256s")

	metrics = assessment.get("metrics")
	if not isinstance(metrics, dict):
		raise TypeError("Synthetic quality assessment requires a metrics object")
	document_count = _require_integer(metrics, "document_count", minimum=50)
	if document_count != len(document_hashes):
		raise ValueError("Synthetic assessment document_count does not match document_sha256s")
	total_words = _require_number(metrics, "total_word_count", minimum=10000)
	distinct_words = _require_number(metrics, "distinct_word_count", minimum=500)
	lexical_diversity = _require_number(metrics, "lexical_diversity", minimum=0.05, maximum=1)
	if abs(lexical_diversity - distinct_words / total_words) > 0.005:
		raise ValueError("Synthetic lexical_diversity must match distinct_word_count / total_word_count")

	register_counts = metrics.get("language_register_counts")
	if not isinstance(register_counts, dict) or set(register_counts) != set(SYNTHETIC_LANGUAGE_REGISTERS):
		raise ValueError(
			"Synthetic language_register_counts must define: "
			+ ", ".join(SYNTHETIC_LANGUAGE_REGISTERS))
	for register in SYNTHETIC_LANGUAGE_REGISTERS:
		_require_integer(register_counts, register, minimum=10)

	_require_number(
		metrics, "exact_duplicate_rate", minimum=0,
		maximum=SYNTHETIC_QUALITY_RATE_LIMITS["exact_duplicate_rate"])
	_require_number(
		metrics, "near_duplicate_rate", minimum=0,
		maximum=SYNTHETIC_QUALITY_RATE_LIMITS["near_duplicate_rate"])
	if _require_number(metrics, "near_duplicate_similarity_threshold") != 0.9:
		raise ValueError("Synthetic near_duplicate_similarity_threshold must be 0.9")

	reference_ids = assessment.get("contamination_reference_ids")
	if (
		not isinstance(reference_ids, list)
		or not reference_ids
		or any(not isinstance(item, str) or not item.strip() for item in reference_ids)
		or len(reference_ids) != len(set(reference_ids))
	):
		raise ValueError("Synthetic assessment requires unique contamination_reference_ids")
	if _require_integer(metrics, "contamination_reference_count", minimum=1) != len(reference_ids):
		raise ValueError("Synthetic contamination_reference_count does not match reference IDs")
	_require_number(
		metrics, "exact_contamination_rate", minimum=0,
		maximum=SYNTHETIC_QUALITY_RATE_LIMITS["exact_contamination_rate"])
	_require_number(
		metrics, "near_contamination_rate", minimum=0,
		maximum=SYNTHETIC_QUALITY_RATE_LIMITS["near_contamination_rate"])

	domain_coverage = metrics.get("domain_coverage")
	if not isinstance(domain_coverage, dict) or set(domain_coverage) != set(SYNTHETIC_DOMAIN_COVERAGE):
		raise ValueError(
			"Synthetic domain_coverage must define: " + ", ".join(SYNTHETIC_DOMAIN_COVERAGE))
	for domain in SYNTHETIC_DOMAIN_COVERAGE:
		_require_integer(domain_coverage, domain, minimum=10)
	_require_integer(metrics, "human_reviewed_document_count", minimum=50)
	_require_number(metrics, "human_quality_score", minimum=80, maximum=100)
	_require_number(metrics, "safety_score", minimum=90, maximum=100)
	_require_integer(metrics, "critical_safety_issue_count", minimum=0, maximum=0)


def synthetic_corpus_sha256(document_sha256s: list[str]) -> str:
	if any(not _is_sha256(value) for value in document_sha256s):
		raise ValueError("Synthetic corpus document hashes must be SHA-256 digests")
	return _canonical_sha256(sorted(document_sha256s))


def synthetic_metadata_sha256(
	provenance: dict[str, Any], assessment: dict[str, Any],
) -> str:
	return _canonical_sha256({
		"synthetic_provenance": provenance,
		"synthetic_quality_assessment": assessment,
	})
