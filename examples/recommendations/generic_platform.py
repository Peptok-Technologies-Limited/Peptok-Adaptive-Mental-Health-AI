"""Generic platform integration; presentation remains owned by the caller."""

from __future__ import annotations

import os

from example_support import generate_for_external_user, print_result


def main() -> None:
	pillars = [
		value.strip() for value in os.environ.get(
			"PAMHA_FOCUS_PILLARS", "REC-001,REC-002,REC-003,REC-004",
		).split(",") if value.strip()
	]
	print_result(generate_for_external_user(pillars))


if __name__ == "__main__":
	main()
