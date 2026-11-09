from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

from pamha_core.recommendations import PAMHAClient


def client_from_environment() -> PAMHAClient:
	base_url = os.environ["PAMHA_BASE_URL"]
	token = os.environ["PAMHA_API_TOKEN"]
	allow_insecure_http = os.environ.get("PAMHA_ALLOW_INSECURE_HTTP") == "1"
	return PAMHAClient(
		base_url,
		token,
		allow_insecure_http=allow_insecure_http,
	)


def generate_for_external_user(focus_pillars: list[str]) -> dict[str, Any]:
	subject_ref = os.environ["PAMHA_SUBJECT_REF"]
	consent_ref = os.environ["PAMHA_CONSENT_REF"]
	needs = [
		value.strip() for value in os.environ["PAMHA_USER_REPORTED_NEEDS"].split(",")
		if value.strip()
	]
	now = datetime.now(timezone.utc).isoformat()
	request = {
		"subject_ref": subject_ref,
		"consent_ref": consent_ref,
		"focus_pillars": focus_pillars,
		"facts": [{
			"fact_id": f"platform:user-reported-need:{index}",
			"key": "need",
			"values": [need],
			"source_module": "user",
			"classification": "direct_report",
			"source_ref": "platform:user-reported",
			"observed_at": now,
			"consent_ref": consent_ref,
		} for index, need in enumerate(needs)],
	}
	age = os.environ.get("PAMHA_AGE")
	if age is not None:
		request["facts"].append({
			"fact_id": "platform:user-reported-age",
			"key": "age",
			"values": [age],
			"source_module": "platform",
			"classification": "direct_report",
			"source_ref": "platform:user-reported",
			"observed_at": now,
			"consent_ref": consent_ref,
		})
	return client_from_environment().generate(request)


def print_result(result: dict[str, Any]) -> None:
	print(json.dumps(result, indent=2, ensure_ascii=False))
