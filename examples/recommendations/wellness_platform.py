"""Wellness-platform integration limited to Content and Coping Tools."""

from __future__ import annotations

from example_support import generate_for_external_user, print_result


def main() -> None:
	print_result(generate_for_external_user(["REC-001", "REC-002"]))


if __name__ == "__main__":
	main()
