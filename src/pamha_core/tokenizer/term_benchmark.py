from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
MINIMUM_SPECIALIST_TERMS = 5000
_AUTHORITY_ROLES = {
	"Data Compliance Officer",
	"Approved Mental Health Professional",
	"Chief Executive Officer",
}
_APPROVAL_DECISIONS = {"APPROVED_FOR_TRAINING", "APPROVED_WITH_CONDITIONS"}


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
	for field in ("name", "url", "version", "license", "source_file_sha256"):
		if not isinstance(source.get(field), str) or not source[field].strip():
			raise ValueError(f"Specialist benchmark source is missing {field}")
	source_sha256 = source.get("source_file_sha256")
	if not isinstance(source_sha256, str) or not _SHA256.fullmatch(source_sha256):
		raise ValueError("Specialist benchmark source requires a SHA-256 source checksum")
	authority_approvals = source.get("authority_approvals")
	if (
		not isinstance(authority_approvals, list)
		or len(authority_approvals) != len(_AUTHORITY_ROLES)
		or {
			item.get("authority_role")
			for item in authority_approvals if isinstance(item, dict)
		} != _AUTHORITY_ROLES
	):
		raise ValueError("Specialist benchmark requires all three authority decisions")
	for decision in authority_approvals:
		if (
			not isinstance(decision.get("decision"), str)
			or decision["decision"] not in _APPROVAL_DECISIONS
			or not isinstance(decision.get("identity"), str) or not decision["identity"].strip()
			or not isinstance(decision.get("decided_at"), str) or not decision["decided_at"].strip()
			or not isinstance(decision.get("rationale"), str) or not decision["rationale"].strip()
			or not isinstance(decision.get("conditions", []), list)
			or any(not isinstance(item, str) or not item.strip() for item in decision.get("conditions", []))
		):
			raise ValueError("Specialist benchmark contains an incomplete authority decision")
		if decision["decision"] == "APPROVED_WITH_CONDITIONS" and not decision.get("conditions"):
			raise ValueError("Conditional specialist benchmark approval has no recorded conditions")
	expected_status = (
		"APPROVED_WITH_CONDITIONS"
		if any(item["decision"] == "APPROVED_WITH_CONDITIONS" for item in authority_approvals)
		else "APPROVED_FOR_TRAINING"
	)
	if source.get("approval_status") != expected_status:
		raise ValueError("Specialist benchmark does not have a three-authority approval status")
	if source.get("purpose") != "tokenizer_fitting":
		raise ValueError("Specialist benchmark approval must be scoped to tokenizer_fitting")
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
			"status": source["approval_status"],
		},
	}
