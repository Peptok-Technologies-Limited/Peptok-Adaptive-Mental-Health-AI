"""Provider-neutral example for calling PAMHA Inference with a bearer API key."""

import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def main() -> None:
	base_url = os.environ["PAMHA_INFERENCE_URL"].rstrip("/")
	api_key = os.environ["PAMHA_API_KEY"]
	request = Request(
		f"{base_url}/v1/generations",
		data=json.dumps({
			"model_id": os.environ.get("PAMHA_MODEL_ID", "pamha-core"),
			"model_version": os.environ["PAMHA_MODEL_VERSION"],
			"prompt": "Synthetic integration check",
			"options": {"max_new_tokens": 16, "greedy": True},
		}).encode("utf-8"),
		headers={
			"Authorization": f"Bearer {api_key}",
			"Content-Type": "application/json",
		},
		method="POST",
	)
	try:
		with urlopen(request, timeout=60) as response:
			print(json.dumps(json.load(response), indent=2))
	except HTTPError as exc:
		print(f"Inference request failed with HTTP {exc.code}")
	except URLError as exc:
		print(f"Could not reach PAMHA Inference: {exc.reason}")


if __name__ == "__main__":
	main()
