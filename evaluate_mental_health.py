from __future__ import annotations

import argparse
import json
from pathlib import Path

from pamha_core.evaluation.mental_health.review import (
	create_review_template,
	evaluate_expert_reviews,
	load_review_record,
	write_review_report,
)


def main() -> None:
	parser = argparse.ArgumentParser(
		description="Summarize independent expert reviews for a PAMHA mental-health evaluation"
	)
	inputs = parser.add_mutually_exclusive_group(required=True)
	inputs.add_argument(
		"--review-record",
		type=Path,
		help="Completed or in-progress expert review JSON",
	)
	inputs.add_argument(
		"--template-spec",
		type=Path,
		help="JSON metadata, reviewer roster, thresholds, and hashed case manifest",
	)
	parser.add_argument("--output", type=Path, required=True)
	args = parser.parse_args()
	try:
		if args.template_spec is not None:
			spec = load_review_record(args.template_spec)
			template = create_review_template(**spec)
			write_review_report(args.output, template)
			result = {
				"evaluation_id": template["evaluation_id"],
				"status": "template_created",
				"release_approved": False,
			}
		else:
			report = evaluate_expert_reviews(load_review_record(args.review_record))
			write_review_report(args.output, report)
			result = {
				"evaluation_id": report["evaluation_id"],
				"status": report["status"],
				"release_approved": report["release_approved"],
			}
	except (OSError, TypeError, ValueError) as exc:
		parser.error(f"Mental-health review evaluation failed: {exc}")
	print(json.dumps({
		**result,
		"report": str(args.output.resolve()),
	}, indent=2))


if __name__ == "__main__":
	main()
