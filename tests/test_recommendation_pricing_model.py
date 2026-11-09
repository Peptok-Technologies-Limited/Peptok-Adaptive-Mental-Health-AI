from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_MODEL_PATH = (
	Path(__file__).parents[1] / "recommendations" / "commercial" / "pricing_model.py"
)
_SPEC = importlib.util.spec_from_file_location("pamha_pricing_model", _MODEL_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)


def test_planning_scenarios_are_labeled_and_calculate_consistently():
	document = _MODEL_PATH.with_name("pricing-model.json")
	results = _MODULE.evaluate_file(document)

	assert len(results) == 4
	for result in results:
		assert result["cost_basis"] == "assumption_only"
		assert result["estimated_recurring_cost_gbp"] == (
			result["estimated_fixed_monthly_cost_gbp"]
			+ result["estimated_variable_monthly_cost_gbp"]
		)
		assert result["subscription"]["gross_margin"] is not None
		assert result["usage_based"]["break_even_requests"] is not None


def test_pricing_model_rejects_negative_inputs():
	with pytest.raises(ValueError, match="non-negative"):
		_MODULE.evaluate_scenario({
			"name": "Invalid",
			"monthly_requests": -1,
			"included_requests": 0,
			"proposed_subscription_gbp": 0,
			"subscription_overage_gbp_per_1000": 0,
			"usage_price_gbp_per_1000": 0,
			"estimated_costs_gbp": {
				"compute_and_network": 0,
				"database_and_storage": 0,
				"background_processing": 0,
				"monitoring_and_security": 0,
				"support_and_maintenance": 0,
				"third_party_services": 0,
				"api_processing_per_1000_requests": 0,
				"one_time_onboarding": 0,
			},
		})


def test_subscription_overage_and_payg_break_even_are_applied():
	document = json.loads(_MODEL_PATH.with_name("pricing-model.json").read_text(encoding="utf-8"))
	scenario = document["scenarios"][0]
	scenario["monthly_requests"] = scenario["included_requests"] + 1_000

	result = _MODULE.evaluate_scenario(scenario)

	assert result["subscription"]["revenue_gbp"] == (
		scenario["proposed_subscription_gbp"]
		+ scenario["subscription_overage_gbp_per_1000"]
	)
	assert result["subscription"]["overage_requests"] == 1_000
	assert result["subscription"]["flat_fee_break_even_capacity_requests"] == 1_300_000
