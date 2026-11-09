"""Evaluate transparent, assumption-only PAMHA commercial pricing scenarios."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

_FIXED_COST_KEYS = (
	"compute_and_network",
	"database_and_storage",
	"background_processing",
	"monitoring_and_security",
	"support_and_maintenance",
	"third_party_services",
)


def evaluate_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
	"""Return recurring economics for one scenario; values are assumptions, not facts."""
	if not isinstance(scenario, dict):
		raise ValueError("scenario must be an object")
	name = scenario.get("name")
	monthly_requests = scenario.get("monthly_requests")
	included_requests = scenario.get("included_requests")
	subscription = scenario.get("proposed_subscription_gbp")
	usage_price = scenario.get("usage_price_gbp_per_1000")
	overage_price = scenario.get("subscription_overage_gbp_per_1000")
	costs = scenario.get("estimated_costs_gbp")
	if not isinstance(name, str) or not name.strip():
		raise ValueError("scenario name is required")
	for field, value in (
		("monthly_requests", monthly_requests),
		("included_requests", included_requests),
	):
		if not isinstance(value, int) or isinstance(value, bool) or value < 0:
			raise ValueError(f"{field} must be a non-negative integer")
	if not isinstance(costs, dict):
		raise ValueError("estimated_costs_gbp must be an object")
	required_cost_keys = {*_FIXED_COST_KEYS, "api_processing_per_1000_requests", "one_time_onboarding"}
	if set(costs) != required_cost_keys:
		raise ValueError("estimated_costs_gbp must contain exactly the documented cost fields")
	numbers = {
		**costs,
		"subscription": subscription,
		"usage_price": usage_price,
		"overage_price": overage_price,
	}
	if any(
		isinstance(value, bool) or not isinstance(value, (int, float))
		or not math.isfinite(value) or value < 0
		for value in numbers.values()
	):
		raise ValueError("all prices and cost inputs must be finite and non-negative")

	fixed_monthly_cost = sum(costs[key] for key in _FIXED_COST_KEYS)
	variable_rate = costs["api_processing_per_1000_requests"]
	variable_cost = variable_rate * monthly_requests / 1000
	recurring_cost = fixed_monthly_cost + variable_cost
	overage_requests = max(0, monthly_requests - included_requests)
	subscription_revenue = subscription + overage_price * overage_requests / 1000
	usage_revenue = usage_price * monthly_requests / 1000

	if usage_price > variable_rate:
		usage_break_even_requests = math.ceil(
			fixed_monthly_cost / (usage_price - variable_rate) * 1000,
		)
	else:
		usage_break_even_requests = None
	if variable_rate > 0 and subscription >= fixed_monthly_cost:
		flat_subscription_capacity = math.floor(
			(subscription - fixed_monthly_cost) / variable_rate * 1000,
		)
	else:
		flat_subscription_capacity = None

	def margin(revenue: float) -> float | None:
		if revenue == 0:
			return None
		return round((revenue - recurring_cost) / revenue, 4)

	return {
		"name": name,
		"monthly_requests": monthly_requests,
		"cost_basis": "assumption_only",
		"estimated_fixed_monthly_cost_gbp": round(fixed_monthly_cost, 2),
		"estimated_variable_monthly_cost_gbp": round(variable_cost, 2),
		"estimated_recurring_cost_gbp": round(recurring_cost, 2),
		"one_time_onboarding_estimate_gbp": round(costs["one_time_onboarding"], 2),
		"subscription": {
			"revenue_gbp": round(subscription_revenue, 2),
			"gross_margin": margin(subscription_revenue),
			"flat_fee_break_even_capacity_requests": flat_subscription_capacity,
			"overage_requests": overage_requests,
		},
		"usage_based": {
			"revenue_gbp": round(usage_revenue, 2),
			"gross_margin": margin(usage_revenue),
			"break_even_requests": usage_break_even_requests,
		},
	}


def evaluate_file(path: Path) -> list[dict[str, Any]]:
	"""Load and evaluate the committed planning model."""
	try:
		data = json.loads(path.read_text(encoding="utf-8"))
	except (OSError, json.JSONDecodeError) as error:
		raise ValueError(f"Could not load pricing model: {path}") from error
	if not isinstance(data, dict) or data.get("model_version") != 1:
		raise ValueError("Unsupported pricing model document")
	scenarios = data.get("scenarios")
	if not isinstance(scenarios, list):
		raise ValueError("pricing model scenarios must be an array")
	return [evaluate_scenario(scenario) for scenario in scenarios]


def main() -> None:
	model = Path(__file__).with_name("pricing-model.json")
	print(json.dumps(evaluate_file(model), indent=2))


if __name__ == "__main__":
	main()
