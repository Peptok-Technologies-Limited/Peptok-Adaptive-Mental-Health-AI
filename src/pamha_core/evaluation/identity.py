from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

CANDIDATE_IDENTITY_FIELDS = (
	"checkpoint_sha256",
	"generation_config_sha256",
	"dataset_id",
	"dataset_version",
	"dataset_sha256",
	"evaluator_version",
)


def candidate_identity_digest(identity: Mapping[str, Any]) -> str:
	if not isinstance(identity, Mapping) or set(identity) != set(CANDIDATE_IDENTITY_FIELDS):
		raise ValueError("Candidate identity must contain exactly the required identity fields")
	for field in CANDIDATE_IDENTITY_FIELDS:
		value = identity.get(field)
		if not isinstance(value, str) or not value.strip():
			raise ValueError(f"Candidate identity {field} must be a non-empty string")
	for field in ("checkpoint_sha256", "generation_config_sha256", "dataset_sha256"):
		if not re.fullmatch(r"[0-9a-f]{64}", identity[field]):
			raise ValueError(f"Candidate identity {field} must be a lowercase SHA-256 digest")
	payload = json.dumps(
		dict(identity), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
	)
	return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def candidate_identity_from_report(report: Mapping[str, Any]) -> dict[str, str]:
	identity = report.get("candidate_identity")
	digest = report.get("candidate_identity_sha256")
	if not isinstance(identity, Mapping):
		raise TypeError("Technical report is missing candidate identity")
	actual_digest = candidate_identity_digest(identity)
	if digest != actual_digest:
		raise ValueError("Technical report candidate identity digest is missing or invalid")
	return dict(identity)


__all__ = [
	"CANDIDATE_IDENTITY_FIELDS",
	"candidate_identity_digest",
	"candidate_identity_from_report",
]
