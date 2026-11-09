from __future__ import annotations

import random


def split_document_groups(group_ids: list[str], validation_fraction: float,
						 test_fraction: float, seed: int) -> dict[str, str]:
	if validation_fraction <= 0 or test_fraction <= 0 or validation_fraction + test_fraction >= 1:
		raise ValueError("validation_fraction and test_fraction must be positive and sum to less than 1")
	unique_groups = list(dict.fromkeys(group_ids))
	if len(unique_groups) < 3:
		raise ValueError("At least three source documents are required for train/validation/test splits")
	# Seeded PRNG provides reproducible data splits; it is not used for security.
	random.Random(seed).shuffle(unique_groups)  # nosec B311
	test_count = max(1, round(len(unique_groups) * test_fraction))
	validation_count = max(1, round(len(unique_groups) * validation_fraction))
	while test_count + validation_count >= len(unique_groups):
		if test_count >= validation_count and test_count > 1:
			test_count -= 1
		elif validation_count > 1:
			validation_count -= 1
		else:
			break
	assignments = {}
	for index, group_id in enumerate(unique_groups):
		if index < test_count:
			assignments[group_id] = "test"
		elif index < test_count + validation_count:
			assignments[group_id] = "validation"
		else:
			assignments[group_id] = "train"
	return assignments
