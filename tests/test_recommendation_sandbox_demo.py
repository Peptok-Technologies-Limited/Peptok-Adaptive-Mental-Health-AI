from __future__ import annotations

import importlib.util
from pathlib import Path


def test_local_sdk_demo_uses_four_pillars_and_fail_closed_safety():
	demo_path = (
		Path(__file__).parents[1]
		/ "recommendations"
		/ "integrations"
		/ "examples"
		/ "sandbox_demo.py"
	)
	spec = importlib.util.spec_from_file_location("pamha_sandbox_demo", demo_path)
	assert spec is not None and spec.loader is not None
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)

	result = module.run_demo()

	assert result["generation_status"] == "generated"
	assert set(result["tenant_configuration"]["enabled_pillars"]) == {
		"REC-001", "REC-002", "REC-003", "REC-004",
	}
	assert {item["pillar_id"] for item in result["recommendations"]} == {
		"REC-001", "REC-002", "REC-003", "REC-004",
	}
	assert result["explanation_available"] is True
	assert result["feedback_recorded"] is True
	assert result["cross_tenant_lookup_hidden_as_not_found"] is True
	assert result["safety_withhold"] == {
		"status": "safety_withheld", "recommendation_count": 0,
	}
	assert result["usage_is_durable_or_billable"] is False
