from __future__ import annotations

import json
from typing import Any


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
	result: dict[str, Any] = {}
	for key, value in pairs:
		if key in result:
			raise ValueError("JSON request contains a duplicate object key")
		result[key] = value
	return result


def _reject_json_constant(value: str) -> None:
	raise ValueError(f"JSON request contains unsupported constant: {value}")


def strict_json_loads(value: str | bytes) -> Any:
	"""Parse JSON while rejecting duplicate keys and non-standard numeric constants."""
	return json.loads(
		value,
		object_pairs_hook=_unique_object,
		parse_constant=_reject_json_constant,
	)
