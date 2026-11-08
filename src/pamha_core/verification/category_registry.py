from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .contracts import ProfessionalCategory, VerificationDimension


class StaticProfessionalCategoryRegistry:
	"""Resolve category/regulator policy from trusted, operator-maintained configuration."""

	def __init__(self, categories: Iterable[ProfessionalCategory]):
		self._categories: dict[tuple[str, str], ProfessionalCategory] = {}
		for category in categories:
			if not isinstance(category, ProfessionalCategory):
				raise ValueError("categories must contain ProfessionalCategory values")
			key = (category.jurisdiction.casefold(), category.code.casefold())
			if key in self._categories:
				raise ValueError(f"Duplicate professional category: {category.jurisdiction}/{category.code}")
			self._categories[key] = category

	@classmethod
	def from_json(cls, path: Path) -> StaticProfessionalCategoryRegistry:
		value: Any = json.loads(path.read_text(encoding="utf-8"))
		if not isinstance(value, dict) or value.get("schema_version") != 1:
			raise ValueError("Unsupported professional category configuration")
		if set(value) - {"schema_version", "demonstration_only", "categories"}:
			raise ValueError("Professional category configuration contains unknown fields")
		if value.get("demonstration_only") is True:
			raise ValueError("Demonstration category data cannot be used for verification")
		entries = value.get("categories")
		if not isinstance(entries, list) or not entries:
			raise ValueError("Category configuration must contain a non-empty categories array")
		categories = []
		for entry in entries:
			if not isinstance(entry, dict):
				raise ValueError("Each category configuration must be a JSON object")
			fields = {
				"code", "name", "jurisdiction", "regulated", "regulator_id", "regulator_name",
				"registration_required", "practising_licence_required", "required_dimensions",
			}
			if set(entry) != fields:
				raise ValueError("Professional category has missing or unknown fields")
			if not isinstance(entry["required_dimensions"], list):
				raise ValueError("required_dimensions must be an array")
			try:
				category = ProfessionalCategory(
					code=entry["code"],
					name=entry["name"],
					jurisdiction=entry["jurisdiction"],
					regulated=entry["regulated"],
					regulator_id=entry["regulator_id"],
					regulator_name=entry["regulator_name"],
					registration_required=entry["registration_required"],
					practising_licence_required=entry["practising_licence_required"],
					required_dimensions=frozenset(
						VerificationDimension(dimension) for dimension in entry["required_dimensions"]),
				)
			except (KeyError, TypeError, ValueError) as exc:
				raise ValueError("Invalid professional category configuration") from exc
			categories.append(category)
		return cls(categories)

	def resolve(self, jurisdiction: str, category_code: str) -> ProfessionalCategory | None:
		return self._categories.get((jurisdiction.strip().casefold(), category_code.strip().casefold()))
