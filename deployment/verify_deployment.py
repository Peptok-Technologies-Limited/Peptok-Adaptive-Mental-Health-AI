from __future__ import annotations

import argparse
import json
import os

from pamha_core.deployment import verify_live_deployment


def main() -> int:
	parser = argparse.ArgumentParser(
		description="Run bounded synthetic HTTP verification against a PAMHA deployment.",
	)
	parser.add_argument("--base-url", required=True)
	parser.add_argument("--bearer-token-env", default="PAMHA_DEPLOYMENT_SMOKE_TOKEN")
	parser.add_argument("--allow-insecure-http", action="store_true")
	parser.add_argument("--timeout-seconds", type=float, default=5)
	args = parser.parse_args()

	bearer_token = os.environ.get(args.bearer_token_env)
	if args.bearer_token_env and not bearer_token:
		bearer_token = None
	report = verify_live_deployment(
		args.base_url,
		bearer_token=bearer_token,
		allow_insecure_http=args.allow_insecure_http,
		timeout_seconds=args.timeout_seconds,
	)
	print(json.dumps(report, sort_keys=True))
	return 0 if report["passed"] else 1


if __name__ == "__main__":
	raise SystemExit(main())
