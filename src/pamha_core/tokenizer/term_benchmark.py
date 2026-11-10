from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
MINIMUM_SPECIALIST_TERMS = 5000


def load_specialist_term_benchmark(path: Path) -> dict[str, Any]:
	"""Load a source- and rights-documented specialist term benchmark."""
	value = json.loads(path.read_text(encoding="utf-8"))
	if not isinstance(value, dict) or value.get("schema_version") != 1:
		raise ValueError("Specialist benchmark must be a version 1 JSON object")
	terms = value.get("terms")
	if not isinstance(terms, list) or any(
		not isinstance(term, str) or not term.strip() for term in terms
	):
		raise ValueError("Specialist benchmark terms must be non-empty strings")
	normalized = [term.strip() for term in terms]
	if len(set(normalized)) != len(normalized):
		raise ValueError("Specialist benchmark terms must be unique")
	if len(normalized) < MINIMUM_SPECIALIST_TERMS:
		raise ValueError(
			f"Specialist benchmark requires at least {MINIMUM_SPECIALIST_TERMS} unique terms")
	source = value.get("source")
	if not isinstance(source, dict):
		raise TypeError("Specialist benchmark source provenance must be an object")
	for field in (
		"name", "url", "version", "license", "reviewer", "evidence_ref", "source_file_sha256",
	):
		if not isinstance(source.get(field), str) or not source[field].strip():
			raise ValueError(f"Specialist benchmark source is missing {field}")
	if source.get("review_status") != "approved":
		raise ValueError("Specialist benchmark source has not been approved")
	evidence_sha256 = source.get("evidence_sha256")
	if not isinstance(evidence_sha256, str) or not _SHA256.fullmatch(evidence_sha256):
		raise ValueError("Specialist benchmark source requires a SHA-256 evidence checksum")
	source_sha256 = source.get("source_file_sha256")
	if not isinstance(source_sha256, str) or not _SHA256.fullmatch(source_sha256):
		raise ValueError("Specialist benchmark source requires a SHA-256 source checksum")
	terms_sha256 = hashlib.sha256(
		json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
	).hexdigest()
	if value.get("terms_sha256") != terms_sha256:
		raise ValueError("Specialist benchmark term checksum does not match")
	if value.get("term_count") != len(normalized):
		raise ValueError("Specialist benchmark term count does not match")
	return {
		"terms": normalized,
		"metadata": {
			"source": source,
			"term_count": len(normalized),
			"terms_sha256": terms_sha256,
			"benchmark_path": str(path.resolve()),
			"status": "approved",
		},
	}
