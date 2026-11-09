from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
import math
from pathlib import Path
import re
from typing import Any


REQUIRED_RECOMMENDATION_FIELDS = {
	"recommendation_id", "pillar_id", "category_id", "title", "description",
	"recommendation_type", "recommendation_reason", "created_at", "updated_at",
	"schema_version", "status",
}
LEGACY_RECOMMENDATION_REQUIRED_FIELDS = {
	"recommendation_id", "pillar_id", "category_id", "type_id", "title", "description",
	"recommendation_reason", "recommendation_source", "target_population",
	"eligibility_requirements", "contraindications", "safety_level", "relevance_score",
	"priority", "confidence", "delivery_method", "created_at", "updated_at", "version",
}
LEGACY_RECOMMENDATION_FIELDS = LEGACY_RECOMMENDATION_REQUIRED_FIELDS.union({
	"title", "description", "recommendation_reason", "recommendation_source", "target_population",
	"eligibility_requirements", "contraindications", "safety_level", "relevance_score",
	"priority", "confidence", "created_at", "updated_at", "version", "subcategory_id",
	"estimated_duration", "evidence_reference", "user_preferences", "eligibility_decision",
	"provenance_refs", "safety_disposition", "status",
})


def _read_records(path: Path, key: str, id_field: str) -> dict[str, dict[str, Any]]:
	try:
		payload = json.loads(path.read_text(encoding="utf-8"))
	except (OSError, json.JSONDecodeError) as error:
		raise ValueError(f"Unable to read recommendation registry file: {path}") from error
	records = payload.get(key) if isinstance(payload, dict) else None
	if not isinstance(records, list):
		raise ValueError(f"{key} must be a list in {path}")
	index: dict[str, dict[str, Any]] = {}
	for record in records:
		if not isinstance(record, dict):
			raise ValueError(f"{key} entries must be objects")
		record_id = record.get(id_field)
		if not isinstance(record_id, str) or not record_id.strip():
			raise ValueError(f"{key} entries require a non-empty {id_field}")
		if record_id in index:
			raise ValueError(f"Duplicate {key} id: {record_id}")
		index[record_id] = record
	return index


def _string_list(record: dict[str, Any], field: str, owner: str) -> list[str]:
	value = record.get(field)
	if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
		raise ValueError(f"{owner}.{field} must be a list of non-empty strings")
	if len(value) != len(set(value)):
		raise ValueError(f"{owner}.{field} must not contain duplicates")
	return value


def _validate_datetime(value: Any, field: str) -> datetime:
	if not isinstance(value, str):
		raise ValueError(f"{field} must be a timezone-aware ISO datetime")
	try:
		parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
	except ValueError as error:
		raise ValueError(f"{field} must be a timezone-aware ISO datetime") from error
	if parsed.tzinfo is None or parsed.utcoffset() is None:
		raise ValueError(f"{field} must be a timezone-aware ISO datetime")
	return parsed


@dataclass(frozen=True)
class RecommendationRegistry:
	"""Validated view of the four-pillar recommendation specification."""

	pillars: dict[str, dict[str, Any]]
	categories: dict[str, dict[str, Any]]
	subcategories: dict[str, dict[str, Any]]
	types: dict[str, dict[str, Any]]
	eligibility_rules: dict[str, dict[str, Any]]
	record_properties: frozenset[str]

	@classmethod
	def load(cls, recommendations_dir: str | Path) -> RecommendationRegistry:
		root = Path(recommendations_dir)
		pillars = _read_records(root / "taxonomy" / "recommendation_pillars.json", "pillars", "id")
		categories = _read_records(root / "taxonomy" / "recommendation_categories.json", "categories", "id")
		subcategories = _read_records(root / "taxonomy" / "recommendation_subcategories.json", "subcategories", "id")
		types = _read_records(root / "taxonomy" / "recommendation_types.json", "types", "id")
		rules = _read_records(root / "taxonomy" / "eligibility_rules.json", "rules", "id")
		record_schema = json.loads((root / "schemas" / "recommendation.schema.json").read_text(encoding="utf-8"))
		if not isinstance(record_schema, dict) or set(record_schema.get("required", [])) != REQUIRED_RECOMMENDATION_FIELDS:
			raise ValueError("Recommendation schema required fields do not match the record validator")
		record_properties = record_schema.get("properties")
		if not isinstance(record_properties, dict) or not REQUIRED_RECOMMENDATION_FIELDS.issubset(record_properties):
			raise ValueError("Recommendation schema is missing validated properties")
		record_property_names = frozenset(record_properties).union(LEGACY_RECOMMENDATION_FIELDS)
		identifier_sets = [set(pillars), set(categories), set(subcategories), set(types), set(rules)]
		for index, identifiers in enumerate(identifier_sets):
			if any(identifiers.intersection(other) for other in identifier_sets[index + 1:]):
				raise ValueError("Recommendation identifiers must be unique across taxonomy registries")
		if len(pillars) != 4 or {item.get("id") for item in pillars.values()} != {
			"REC-001", "REC-002", "REC-003", "REC-004",
		}:
			raise ValueError("Recommendation taxonomy must define REC-001 through REC-004")

		for pillar in pillars.values():
			pillar_id = pillar["id"]
			if not isinstance(pillar.get("purpose"), str) or not pillar["purpose"].strip():
				raise ValueError(f"{pillar_id} must declare purpose")
			for field in ("applicable_populations", "safety_considerations", "potential_integrations"):
				if not _string_list(pillar, field, pillar_id):
					raise ValueError(f"{pillar_id} must declare {field}")
			category_ids = _string_list(pillar, "category_ids", pillar_id)
			if not category_ids:
				raise ValueError(f"{pillar_id} must have at least one category")
			for field in ("eligibility_rule_ids", "delivery_methods"):
				if not _string_list(pillar, field, pillar_id):
					raise ValueError(f"{pillar_id} must declare {field}")
			for category_id in category_ids:
				if category_id not in categories:
					raise ValueError(f"Unknown category in {pillar_id}: {category_id}")
				if categories[category_id].get("pillar_id") != pillar_id:
					raise ValueError(f"Category {category_id} has a mismatched pillar")

		for category in categories.values():
			category_id = category["id"]
			if category.get("pillar_id") not in pillars:
				raise ValueError(f"Unknown pillar for category {category_id}")
			if category_id not in pillars[category["pillar_id"]]["category_ids"]:
				raise ValueError(f"Category {category_id} is not referenced by its pillar")
			subcategory_ids = _string_list(category, "subcategory_ids", category_id)
			if not subcategory_ids:
				raise ValueError(f"{category_id} must declare subcategories")
			if not _string_list(category, "recommendation_type_ids", category_id):
				raise ValueError(f"{category_id} must declare recommendation types")
			for field in ("eligibility_rule_ids", "delivery_methods"):
				if not _string_list(category, field, category_id):
					raise ValueError(f"{category_id} must declare {field}")
			for type_id in category["recommendation_type_ids"]:
				if type_id not in types:
					raise ValueError(f"Unknown recommendation type in {category_id}: {type_id}")
				if types[type_id].get("category_id") != category_id:
					raise ValueError(f"Recommendation type {type_id} has a mismatched category")
			for subcategory_id in subcategory_ids:
				if subcategory_id not in subcategories:
					raise ValueError(f"Unknown subcategory in {category_id}: {subcategory_id}")
				if subcategories[subcategory_id].get("category_id") != category_id:
					raise ValueError(f"Subcategory {subcategory_id} has a mismatched category")

		for subcategory in subcategories.values():
			subcategory_id = subcategory["id"]
			category_id = subcategory.get("category_id")
			if category_id not in categories or subcategory_id not in categories[category_id]["subcategory_ids"]:
				raise ValueError(f"Subcategory {subcategory_id} has an invalid category reference")
			type_ids = _string_list(subcategory, "recommendation_type_ids", subcategory_id)
			if not type_ids or not set(type_ids).issubset(categories[category_id]["recommendation_type_ids"]):
				raise ValueError(f"Subcategory {subcategory_id} has invalid recommendation type references")

		for recommendation_type in types.values():
			type_id = recommendation_type["id"]
			category_id = recommendation_type.get("category_id")
			if category_id not in categories or type_id not in categories[category_id]["recommendation_type_ids"]:
				raise ValueError(f"Recommendation type {type_id} has an invalid category reference")
			if not _string_list(recommendation_type, "required_data", type_id):
				raise ValueError(f"{type_id} must declare required_data")
			if "eligibility_rule_ids" in recommendation_type:
				for rule_id in _string_list(recommendation_type, "eligibility_rule_ids", type_id):
					if rule_id not in rules:
						raise ValueError(f"Unknown eligibility rule for {type_id}: {rule_id}")
			if not _string_list(recommendation_type, "delivery_methods", type_id):
				raise ValueError(f"{type_id} must declare delivery_methods")
			category_methods = set(categories[category_id]["delivery_methods"])
			if not set(recommendation_type["delivery_methods"]).issubset(category_methods):
				raise ValueError(f"{type_id} declares a delivery method not supported by {category_id}")
		referenced_subcategory_types = [
			type_id for subcategory in subcategories.values()
			for type_id in subcategory["recommendation_type_ids"]
		]
		if set(referenced_subcategory_types) != set(types) or len(referenced_subcategory_types) != len(set(referenced_subcategory_types)):
			raise ValueError("Every recommendation type must belong to exactly one subcategory")
		referenced_types = {
			type_id for category in categories.values() for type_id in category["recommendation_type_ids"]
		}
		if referenced_types != set(types):
			raise ValueError("Every recommendation type must be referenced by exactly one category")

		for record in [*pillars.values(), *categories.values()]:
			for rule_id in _string_list(record, "eligibility_rule_ids", record.get("id", "record")):
				if rule_id not in rules:
					raise ValueError(f"Unknown eligibility rule: {rule_id}")
		for rule in rules.values():
			if rule.get("decision") not in {"require", "safety_gate"}:
				raise ValueError(f"Unsupported eligibility decision for {rule['id']}")

		return cls(pillars, categories, subcategories, types, rules, record_property_names)

	def pillar_for_type(self, type_id: str) -> str:
		if not isinstance(type_id, str):
			raise ValueError("type_id must be a string")
		try:
			category_id = self.types[type_id]["category_id"]
			return self.categories[category_id]["pillar_id"]
		except KeyError as error:
			raise ValueError(f"Unknown recommendation type: {type_id}") from error

	def validate_recommendation(self, record: dict[str, Any]) -> None:
		"""Validate the legacy Stage 1 response shape; use validation service for Stage 2 models."""
		if not isinstance(record, dict):
			raise ValueError("Recommendation must be an object")
		unknown_fields = set(record).difference(LEGACY_RECOMMENDATION_FIELDS)
		if unknown_fields:
			raise ValueError(f"Recommendation contains unsupported fields: {', '.join(sorted(unknown_fields))}")
		missing = LEGACY_RECOMMENDATION_REQUIRED_FIELDS.difference(record)
		if missing:
			raise ValueError(f"Recommendation is missing required fields: {', '.join(sorted(missing))}")
		if "contraindications" not in record or not isinstance(record["contraindications"], list):
			raise ValueError("contraindications must be a list")
		if "contraindications" in record and any(set(item).difference({"code", "description", "source_ref"}) for item in record["contraindications"] if isinstance(item, dict)):
			raise ValueError("contraindications contains unsupported fields")
		if "recommendation_source" in record and isinstance(record["recommendation_source"], dict) and set(
			record["recommendation_source"]
		).difference({"source_type", "source_ref", "source_version"}):
			raise ValueError("recommendation_source contains unsupported fields")
		for field in (
			"recommendation_id", "title", "description", "recommendation_reason", "delivery_method",
		):
			value = record[field]
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{field} must be a non-empty string")
		pillar_id = record["pillar_id"]
		category_id = record["category_id"]
		type_id = record["type_id"]
		if not isinstance(pillar_id, str) or pillar_id not in self.pillars:
			raise ValueError(f"Unknown pillar_id: {pillar_id}")
		if not isinstance(category_id, str) or category_id not in self.categories or self.categories[category_id]["pillar_id"] != pillar_id:
			raise ValueError(f"Category {category_id} does not belong to {pillar_id}")
		if not isinstance(type_id, str) or type_id not in self.types or self.types[type_id]["category_id"] != category_id:
			raise ValueError(f"Recommendation type {type_id} does not belong to {category_id}")
		required_rules = self.types[type_id].get(
			"eligibility_rule_ids", self.categories[category_id]["eligibility_rule_ids"]
		)
		subcategory_id = record.get("subcategory_id")
		if subcategory_id is not None:
			if not isinstance(subcategory_id, str) or subcategory_id not in self.subcategories:
				raise ValueError(f"Unknown subcategory_id: {subcategory_id}")
			if self.subcategories[subcategory_id]["category_id"] != category_id:
				raise ValueError(f"Subcategory {subcategory_id} does not belong to {category_id}")
			if type_id not in self.subcategories[subcategory_id]["recommendation_type_ids"]:
				raise ValueError(f"Recommendation type {type_id} does not belong to {subcategory_id}")

		source = record["recommendation_source"]
		if not isinstance(source, dict) or not isinstance(source.get("source_type"), str) or source.get("source_type") not in {
			"platform_catalog", "knowledge_item", "pamha_module",
			"professional_registry", "support_group_registry", "other",
		} or not isinstance(source.get("source_ref"), str) or not source["source_ref"].strip():
			raise ValueError("recommendation_source requires a supported source_type and non-empty source_ref")
		populations = record["target_population"]
		if not isinstance(populations, list) or not populations or any(
			not isinstance(value, str) or not value.strip() for value in populations
		) or len(populations) != len(set(populations)):
			raise ValueError("target_population must be a non-empty list of unique strings")
		for field in ("eligibility_requirements",):
			value = record[field]
			if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
				raise ValueError(f"{field} must be a list of non-empty strings")
			if len(value) != len(set(value)):
				raise ValueError(f"{field} must not contain duplicates")
			if field == "eligibility_requirements" and any(item not in self.eligibility_rules for item in value):
				raise ValueError("eligibility_requirements must reference registered eligibility rule IDs")
			if field == "eligibility_requirements" and not set(required_rules).issubset(value):
				raise ValueError("eligibility_requirements must include all registered requirements for this recommendation type")
		contraindications = record["contraindications"]
		if not isinstance(contraindications, list) or any(
			not isinstance(item, dict) or not isinstance(item.get("description"), str)
			or not item["description"].strip() for item in contraindications
		):
			raise ValueError("contraindications must be a list of objects with non-empty descriptions")
		if not isinstance(record["safety_level"], str) or record["safety_level"] not in {
			"standard", "caution", "restricted", "safety_controlled",
		}:
			raise ValueError("Unsupported safety_level")
		for field in ("relevance_score", "priority", "confidence"):
			value = record[field]
			if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
				raise ValueError(f"{field} must be a finite number between 0 and 1")
		if record["safety_level"] in {"restricted", "safety_controlled"} and not isinstance(
			record.get("safety_disposition"), dict
		):
			raise ValueError("restricted recommendations require safety_disposition")
		safety_decision = None
		if "safety_disposition" in record:
			disposition = record["safety_disposition"]
			if not isinstance(disposition, dict) or set(disposition).difference(
				{"source_module", "decision", "policy_version", "signal_ref"}
			) or disposition.get("source_module") != "pamha_safety" or not isinstance(
				disposition.get("decision"), str
			) or disposition["decision"] not in {"permitted", "restricted", "withheld", "escalation_required"}:
				raise ValueError("safety_disposition must contain a supported PAMHA-Safety decision")
			safety_decision = disposition["decision"]
			if safety_decision != "permitted" and (
				record.get("status") == "eligible" or record.get("eligibility_decision") == "eligible"
			):
				raise ValueError("A restrictive PAMHA-Safety decision cannot accompany an eligible recommendation")
		if type_id == "safety_human_escalation":
			disposition = record.get("safety_disposition")
			if record["safety_level"] != "safety_controlled" or not isinstance(
				disposition, dict
			) or disposition.get("decision") != "escalation_required":
				raise ValueError("Human escalation requires a Safety-controlled escalation_required disposition")
			if source["source_type"] != "pamha_module" or not source["source_ref"].startswith("pamha-safety:"):
				raise ValueError("Human escalation must originate from PAMHA-Safety")
		if "evidence_reference" in record:
			evidence = record["evidence_reference"]
			if not isinstance(evidence, list) or any(
				not isinstance(item, dict) or not isinstance(item.get("source_ref"), str)
				or not item["source_ref"].strip()
				or set(item).difference({"source_ref", "locator", "published_at", "reviewed_at", "evidence_classification"})
				for item in evidence
			):
				raise ValueError("evidence_reference must be a list of objects with non-empty source_ref")
		if "estimated_duration" in record and record["estimated_duration"] is not None:
			duration = record["estimated_duration"]
			if not isinstance(duration, dict) or set(duration).difference({"value", "unit"}) or isinstance(duration.get("value"), bool) or not isinstance(
				duration.get("value"), (int, float)
			) or not math.isfinite(duration["value"]) or duration["value"] < 0 or not isinstance(
				duration.get("unit"), str
			) or duration["unit"] not in {"minutes", "hours", "days"}:
				raise ValueError("estimated_duration must have a non-negative value and supported unit")
		if "user_preferences" in record and not isinstance(record["user_preferences"], dict):
			raise ValueError("user_preferences must be an object")
		if "eligibility_decision" in record and (
			not isinstance(record["eligibility_decision"], str) or record["eligibility_decision"] not in {
				"eligible", "ineligible", "unknown", "human_review",
			}
		):
			raise ValueError("Unsupported eligibility_decision")
		if "status" in record and (
			not isinstance(record["status"], str) or record["status"] not in {
				"eligible", "ineligible", "withheld", "requires_human_review",
			}
		):
			raise ValueError("Unsupported recommendation status")
		method = record["delivery_method"]
		if method not in self.categories[category_id]["delivery_methods"]:
			raise ValueError(f"Unsupported delivery_method for {category_id}: {method}")
		created_at = _validate_datetime(record["created_at"], "created_at")
		updated_at = _validate_datetime(record["updated_at"], "updated_at")
		if updated_at < created_at:
			raise ValueError("updated_at must not precede created_at")
		if not isinstance(record["version"], str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", record["version"]):
			raise ValueError("version must use semantic version format MAJOR.MINOR.PATCH")
