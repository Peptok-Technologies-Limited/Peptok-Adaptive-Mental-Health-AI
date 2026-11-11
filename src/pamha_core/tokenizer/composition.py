from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

TOKENIZER_CATEGORIES = (
	"mental_health_psychology",
	"biomedical_neuroscience",
	"general_english",
	"conversational_everyday",
	"medical_terminology",
)
_REFERENCE_TOKENS = re.compile(r"\w+|[^\w\s]", re.UNICODE)


def reference_token_count(text: str) -> int:
	"""Count Unicode words and punctuation runs with a stable lexical reference tokenizer."""
	if not isinstance(text, str):
		raise TypeError("Reference token input must be text")
	return len(_REFERENCE_TOKENS.findall(text))


def balance_training_records(
	records: Sequence[dict[str, Any]],
	*,
	proportions: Mapping[str, float],
	max_source_fraction: float,
	max_absolute_deviation: float = 0.05,
	seed: int = 42,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
	"""Select approved training documents toward category proportions without duplicating text."""
	if not records:
		raise ValueError("At least one training record is required for composition sampling")
	if set(proportions) != set(TOKENIZER_CATEGORIES):
		raise ValueError(f"proportions must define exactly: {', '.join(TOKENIZER_CATEGORIES)}")
	if any(
		isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0
		for value in proportions.values()
	):
		raise ValueError("All category proportions must be positive numbers")
	if abs(sum(proportions.values()) - 1.0) > 1e-9:
		raise ValueError("Category proportions must sum to 1")
	if not 0 < max_source_fraction <= 1:
		raise ValueError("max_source_fraction must be in (0, 1]")
	if not 0 <= max_absolute_deviation < 1:
		raise ValueError("max_absolute_deviation must be in [0, 1)")
	if isinstance(seed, bool) or not isinstance(seed, int):
		raise TypeError("seed must be an integer")

	bucket_records: dict[str, list[tuple[dict[str, Any], int]]] = defaultdict(list)
	available = Counter()
	for index, record in enumerate(records, start=1):
		if not isinstance(record, dict):
			raise TypeError(f"Training record {index} must be an object")
		category = record.get("tokenizer_category")
		source_id = record.get("source_id")
		document_id = record.get("document_id")
		text = record.get("text")
		if category not in TOKENIZER_CATEGORIES:
			raise ValueError(f"Training record {index} has no approved tokenizer_category")
		if not isinstance(source_id, str) or not source_id:
			raise ValueError(f"Training record {index} has no source_id")
		if not isinstance(document_id, str) or not document_id:
			raise ValueError(f"Training record {index} has no stable document_id")
		if not isinstance(text, str) or not text.strip():
			raise ValueError(f"Training record {index} has no text")
		if record.get("approval_status") not in (
			"APPROVED_FOR_TRAINING", "APPROVED_WITH_CONDITIONS"
		) or record.get("assigned_split") != "train":
			raise ValueError(f"Training record {index} is not approved for the training split")
		token_count = reference_token_count(text)
		if token_count == 0:
			continue
		bucket_records[category].append((record, token_count))
		available[category] += token_count

	missing = [category for category in TOKENIZER_CATEGORIES if available[category] == 0]
	if missing:
		raise ValueError(f"Insufficient training material for tokenizer categories: {', '.join(missing)}")
	total_budget = min(
		available[category] / proportions[category] for category in TOKENIZER_CATEGORIES
	)
	source_limit = total_budget * max_source_fraction
	selected: list[dict[str, Any]] = []
	selected_by_category: Counter[str] = Counter()
	selected_by_source: Counter[str] = Counter()
	selected_count_by_category: Counter[str] = Counter()
	source_tokens_by_category: dict[str, Counter[str]] = defaultdict(Counter)

	for category in TOKENIZER_CATEGORIES:
		target = total_budget * proportions[category]
		ordered_records = sorted(
			bucket_records[category],
			key=lambda item: hashlib.sha256(
				f"{seed}:{category}:{item[0]['source_id']}:{item[0]['document_id']}".encode()
			).hexdigest(),
		)
		for record, token_count in ordered_records:
			if selected_by_category[category] >= target:
				break
			source_id = record["source_id"]
			if selected_by_source[source_id] + token_count > source_limit:
				continue
			selected.append(record)
			selected_by_category[category] += token_count
			selected_by_source[source_id] += token_count
			source_tokens_by_category[category][source_id] += token_count
			selected_count_by_category[category] += 1
		if selected_by_category[category] < target:
			raise ValueError(
				f"Source contribution cap prevents reaching the target for {category}: "
				f"{selected_by_category[category]} of {target:.0f} reference tokens"
			)

	total_selected = sum(selected_by_category.values())
	actual = {
		category: selected_by_category[category] / total_selected
		for category in TOKENIZER_CATEGORIES
	}
	deviation = {
		category: actual[category] - proportions[category]
		for category in TOKENIZER_CATEGORIES
	}
	max_deviation = max(abs(value) for value in deviation.values())
	if max_deviation > max_absolute_deviation:
		raise ValueError(
			f"Whole-document sampling misses the configured composition tolerance: "
			f"{max_deviation:.4f} > {max_absolute_deviation:.4f}"
		)

	report = {
		"reference_tokenizer": "unicode_word_and_punctuation_v1",
		"reference_token_definition": "Unicode word runs and individual non-whitespace punctuation",
		"target_proportions": dict(proportions),
		"actual_proportions": actual,
		"absolute_deviation": {category: abs(value) for category, value in deviation.items()},
		"max_absolute_deviation": max_deviation,
		"max_allowed_absolute_deviation": max_absolute_deviation,
		"source_cap_fraction_of_target_budget": max_source_fraction,
		"source_reference_tokens": dict(sorted(selected_by_source.items())),
		"source_reference_tokens_by_category": {
			category: dict(sorted(source_tokens_by_category[category].items()))
			for category in TOKENIZER_CATEGORIES
		},
		"available_reference_tokens": dict(available),
		"selected_reference_tokens": dict(selected_by_category),
		"selected_record_counts": dict(selected_count_by_category),
		"selected_record_count": len(selected),
		"target_reference_token_budget": total_budget,
	}
	return selected, report
