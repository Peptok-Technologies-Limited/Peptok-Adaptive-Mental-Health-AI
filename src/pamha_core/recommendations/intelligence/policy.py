from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .contracts import RecommendationPolicy


class JsonRecommendationPolicyProvider:
	"""Loads per-platform policy from a deployment-managed JSON file."""

	def __init__(self, path: str | Path):
		try:
			payload: Any = json.loads(Path(path).read_text(encoding="utf-8"))
		except (OSError, json.JSONDecodeError) as error:
			raise ValueError("Unable to load platform recommendation policies") from error
		if not isinstance(payload, dict) or set(payload).difference({"default", "tenants"}):
			raise ValueError("Platform policy configuration must contain default and tenants only")
		default = payload.get("default")
		tenants = payload.get("tenants", {})
		if not isinstance(default, dict) or not isinstance(tenants, dict):
			raise ValueError("default and tenants policies must be objects")
		self._default = self._normalize(default)
		self._tenants = {
			tenant_id: self._normalize(policy)
			for tenant_id, policy in tenants.items()
			if isinstance(tenant_id, str) and tenant_id.strip() and isinstance(policy, dict)
		}
		if len(self._tenants) != len(tenants):
			raise ValueError("Each tenant policy must map an identifier to an object")

	def for_tenant(self, tenant_id: str) -> RecommendationPolicy:
		policy_data = self._tenants.get(tenant_id, self._default)
		return RecommendationPolicy(tenant_id=tenant_id, **policy_data)

	@staticmethod
	def _normalize(data: dict[str, Any]) -> dict[str, Any]:
		allowed = {
			"enabled_pillars", "enabled_categories", "coping_tool_populations",
			"max_recommendations", "max_per_pillar", "repeat_window", "context_max_age_days",
		}
		if set(data).difference(allowed):
			raise ValueError("Platform recommendation policy contains unsupported fields")
		pillars = data.get("enabled_pillars")
		categories = data.get("enabled_categories")
		tool_populations = data.get("coping_tool_populations", {})
		if not isinstance(pillars, list) or not isinstance(categories, list) or not isinstance(tool_populations, dict):
			raise ValueError("Policy pillars/categories must be arrays and tool populations an object")
		if any(not isinstance(value, list) for value in tool_populations.values()):
			raise ValueError("Coping-tool populations must be arrays")
		return {
			"enabled_pillars": frozenset(pillars),
			"enabled_categories": frozenset(categories),
			"coping_tool_populations": tuple(sorted(
				(tool_id, tuple(populations)) for tool_id, populations in tool_populations.items()
			)),
			"max_recommendations": data.get("max_recommendations", 5),
			"max_per_pillar": data.get("max_per_pillar", 3),
			"repeat_window": data.get("repeat_window", 10),
			"context_max_age_days": data.get("context_max_age_days", 90),
		}
