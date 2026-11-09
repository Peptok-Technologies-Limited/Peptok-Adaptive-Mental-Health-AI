from __future__ import annotations

import json
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from .schemas import __file__ as _schemas_package_file

MODEL_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
VERSION_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9.+_-]{0,63}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
CHECKPOINT_FORMAT = "pytorch_state_dict_v1"
SUPPORTED_DEVICES = {"cpu", "cuda"}
SUPPORTED_PRECISIONS = {"fp32", "fp16", "bf16"}
DEPLOYMENT_STATES = {
	"registered", "validating", "available", "active", "disabled",
	"deprecated", "failed_validation", "loading", "loading_failed", "unloading",
}

_REQUIRED_FIELDS = {
	"schema_version", "model_id", "model_name", "model_family", "model_version",
	"architecture", "architecture_version", "model_config", "tokenizer_id",
	"tokenizer_version", "vocabulary_size", "context_length", "checkpoint_path",
	"checkpoint_format", "checkpoint_checksum", "tokenizer", "supported_devices",
	"supported_precisions", "validation_status", "deployment_status",
	"description", "limitations",
}
_OPTIONAL_FIELDS = {
	"parameter_count", "created_at", "registered_at", "validated_at", "capabilities",
	"validation_report", "deprecated",
}


@lru_cache(maxsize=1)
def _manifest_validator() -> Draft202012Validator:
	schema_path = Path(_schemas_package_file).with_name("model-manifest.schema.json")
	schema = json.loads(schema_path.read_text(encoding="utf-8"))
	Draft202012Validator.check_schema(schema)
	return Draft202012Validator(schema, format_checker=FormatChecker())


def _require_string(value: Any, field: str, *, nonempty: bool = True) -> None:
	if not isinstance(value, str) or (nonempty and not value.strip()):
		raise ValueError(f"{field} must be a non-empty string")


def _require_positive_int(value: Any, field: str) -> None:
	if isinstance(value, bool) or not isinstance(value, int) or value < 1:
		raise ValueError(f"{field} must be a positive integer")


def validate_manifest(manifest: dict[str, Any]) -> None:
	"""Validate the supported model-manifest schema without executing its contents."""
	if not isinstance(manifest, dict):
		raise ValueError("Model manifest must be a JSON object")
	errors = sorted(_manifest_validator().iter_errors(manifest), key=lambda error: list(error.path))
	if errors:
		first = errors[0]
		location = ".".join(str(part) for part in first.path) or "<root>"
		raise ValueError(f"Invalid model manifest at {location}: {first.message}")
	missing = _REQUIRED_FIELDS - manifest.keys()
	unknown = manifest.keys() - _REQUIRED_FIELDS - _OPTIONAL_FIELDS
	if missing:
		raise ValueError(f"Model manifest is missing fields: {', '.join(sorted(missing))}")
	if unknown:
		raise ValueError(f"Model manifest has unsupported fields: {', '.join(sorted(unknown))}")
	if manifest["schema_version"] != 1 or isinstance(manifest["schema_version"], bool):
		raise ValueError("Unsupported model manifest schema_version")
	for field in (
		"model_id", "model_name", "model_family", "model_version", "architecture",
		"tokenizer_id", "tokenizer_version", "checkpoint_path", "checkpoint_format",
		"description",
	):
		_require_string(manifest[field], field)
	if not MODEL_ID_PATTERN.fullmatch(manifest["model_id"]):
		raise ValueError("model_id contains unsupported characters")
	if not VERSION_PATTERN.fullmatch(manifest["model_version"]):
		raise ValueError("model_version contains unsupported characters")
	if not VERSION_PATTERN.fullmatch(manifest["tokenizer_version"]):
		raise ValueError("tokenizer_version contains unsupported characters")
	if manifest["architecture_version"] != 1 or isinstance(manifest["architecture_version"], bool):
		_require_positive_int(manifest["architecture_version"], "architecture_version")
	_require_positive_int(manifest["schema_version"], "schema_version")
	_require_positive_int(manifest["vocabulary_size"], "vocabulary_size")
	_require_positive_int(manifest["context_length"], "context_length")
	if manifest["checkpoint_format"] != CHECKPOINT_FORMAT:
		raise ValueError(f"Unsupported checkpoint_format: {manifest['checkpoint_format']}")
	if not isinstance(manifest["checkpoint_checksum"], str) or not SHA256_PATTERN.fullmatch(
		manifest["checkpoint_checksum"]
	):
		raise ValueError("checkpoint_checksum must be a lowercase SHA-256 digest")
	if not isinstance(manifest["model_config"], dict):
		raise ValueError("model_config must be an object")
	if not isinstance(manifest["tokenizer"], dict):
		raise ValueError("tokenizer must be an object")
	tokenizer = manifest["tokenizer"]
	for field in ("type", "path"):
		_require_string(tokenizer.get(field), f"tokenizer.{field}")
	files = tokenizer.get("files")
	if not isinstance(files, dict) or not files:
		raise ValueError("tokenizer.files must be a non-empty object of relative paths and SHA-256 digests")
	for relative_path, checksum in files.items():
		_require_string(relative_path, "tokenizer file path")
		if not isinstance(checksum, str) or not SHA256_PATTERN.fullmatch(checksum):
			raise ValueError(f"tokenizer.files[{relative_path!r}] must be a lowercase SHA-256 digest")
	special_tokens = tokenizer.get("special_tokens")
	if not isinstance(special_tokens, dict):
		raise ValueError("tokenizer.special_tokens must be an object")
	for key in ("pad_id", "bos_id", "eos_id", "unk_id"):
		value = special_tokens.get(key)
		if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
			raise ValueError(f"tokenizer.special_tokens.{key} must be a non-negative integer or null")
	for field, allowed in (
		("supported_devices", SUPPORTED_DEVICES),
		("supported_precisions", SUPPORTED_PRECISIONS),
	):
		values = manifest[field]
		if not isinstance(values, list) or not values:
			raise ValueError(f"{field} must be a non-empty array")
		if any(not isinstance(item, str) for item in values):
			raise ValueError(f"{field} must contain unique strings")
		if len(values) != len(set(values)):
			raise ValueError(f"{field} must contain unique strings")
		if not set(values) <= allowed:
			raise ValueError(f"{field} contains unsupported values")
	if manifest["validation_status"] not in {"pending", "passed", "failed"}:
		raise ValueError("validation_status must be pending, passed, or failed")
	if manifest["deployment_status"] not in DEPLOYMENT_STATES:
		raise ValueError("deployment_status is not a supported lifecycle state")
	if not isinstance(manifest["limitations"], list) or any(
		not isinstance(item, str) for item in manifest["limitations"]
	):
		raise ValueError("limitations must be an array of strings")
	for field in ("capabilities", "validation_report"):
		if field in manifest and not isinstance(manifest[field], (dict, list, str)):
			raise ValueError(f"{field} has an invalid JSON value")
	if "deprecated" in manifest and not isinstance(manifest["deprecated"], bool):
		raise ValueError("deprecated must be a boolean")
	for field in ("parameter_count",):
		if field in manifest and manifest[field] is not None:
			_require_positive_int(manifest[field], field)
	for field in ("created_at", "registered_at", "validated_at"):
		if field in manifest:
			_require_string(manifest[field], field)
			try:
				parsed = datetime.fromisoformat(manifest[field].replace("Z", "+00:00"))
			except ValueError as exc:
				raise ValueError(f"{field} must be an ISO 8601 timestamp") from exc
			if parsed.tzinfo is None:
				raise ValueError(f"{field} must include a timezone")
