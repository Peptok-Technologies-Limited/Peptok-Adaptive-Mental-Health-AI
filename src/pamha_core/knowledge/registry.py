from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

_SHA256 = re.compile(r"^[a-fA-F0-9]{64}$")
_EVIDENCE_CLASSES = {
	"clinical_guideline", "systematic_review", "randomized_controlled_trial",
	"observational_study", "qualitative_study", "expert_consensus",
	"educational_reference", "lived_experience", "other",
}
_CONFIDENCE_LEVELS = {"high", "moderate", "low", "not_assessed"}
_CLINICAL_REVIEW_STATES = {"not_required", "pending", "approved", "restricted", "rejected"}
_ITEM_REVIEW_STATES = {"draft", "pending", "approved", "restricted", "rejected", "withdrawn"}


def _read_json(path: Path) -> dict[str, Any]:
	try:
		value = json.loads(path.read_text(encoding="utf-8"))
	except (OSError, json.JSONDecodeError) as error:
		raise ValueError(f"Unable to read knowledge registry file: {path}") from error
	if not isinstance(value, dict):
		raise TypeError(f"Knowledge registry file must contain a JSON object: {path}")
	return value


def _require_unique_ids(
	records: list[dict[str, Any]], label: str, *, id_field: str = "id",
) -> dict[str, dict[str, Any]]:
	if not isinstance(records, list):
		raise TypeError(f"{label} registry must be a list")
	result: dict[str, dict[str, Any]] = {}
	for record in records:
		if not isinstance(record, dict):
			raise TypeError(f"{label} entries must be objects")
		record_id = record.get(id_field)
		if not isinstance(record_id, str) or not record_id.strip():
			raise ValueError(f"{label} entries require a non-empty {id_field}")
		if record_id in result:
			raise ValueError(f"Duplicate {label} id: {record_id}")
		result[record_id] = record
	return result


def _require_string_list(value: Any, field: str, *, non_empty: bool = False) -> list[str]:
	if not isinstance(value, list) or (non_empty and not value):
		raise ValueError(f"{field} must be a {'non-empty ' if non_empty else ''}list of strings")
	if any(not isinstance(item, str) or not item.strip() for item in value):
		raise ValueError(f"{field} must contain only non-empty strings")
	if len(set(value)) != len(value):
		raise ValueError(f"{field} must not contain duplicates")
	return value


def _require_date(value: Any, field: str, *, nullable: bool = False) -> None:
	if value is None and nullable:
		return
	if not isinstance(value, str):
		raise TypeError(f"{field} must be an ISO date")
	try:
		parsed = date.fromisoformat(value)
	except ValueError as error:
		raise ValueError(f"{field} must be an ISO date") from error
	if parsed.isoformat() != value:
		raise ValueError(f"{field} must be an ISO date")


@dataclass(frozen=True)
class TaxonomyRegistry:
	"""Validated view of the repository's machine-readable knowledge taxonomy."""

	domains: dict[str, dict[str, Any]]
	subdomains: dict[str, dict[str, Any]]
	collections: dict[str, dict[str, Any]]
	capabilities: dict[str, dict[str, Any]]
	relationships: tuple[dict[str, Any], ...]
	sources: dict[str, dict[str, Any]]
	modules: dict[str, dict[str, Any]]
	issue_catalog: dict[str, Any]
	item_validator: Draft202012Validator
	source_validator: Draft202012Validator
	issue_record_validator: Draft202012Validator

	@classmethod
	def load(cls, knowledge_dir: str | Path) -> TaxonomyRegistry:
		root = Path(knowledge_dir)
		domain_file = _read_json(root / "taxonomy" / "domains.json")
		subdomain_file = _read_json(root / "taxonomy" / "subdomains.json")
		collection_file = _read_json(root / "taxonomy" / "collections.json")
		capability_file = _read_json(root / "taxonomy" / "capabilities.json")
		relationship_file = _read_json(root / "taxonomy" / "domain_relationships.json")
		module_file = _read_json(root / "taxonomy" / "module_mappings.json")
		issue_catalog = _read_json(root / "taxonomy" / "mental_health_issues_conditions.json")
		source_file = _read_json(root / "sources" / "source_registry.json")
		item_schema = _read_json(root / "schemas" / "knowledge-item.schema.json")
		source_schema = _read_json(root / "schemas" / "source.schema.json")
		issue_record_schema = _read_json(root / "schemas" / "mental-health-issue-record.schema.json")
		item_validator = Draft202012Validator(item_schema, format_checker=FormatChecker())
		source_validator = Draft202012Validator(source_schema, format_checker=FormatChecker())
		issue_record_validator = Draft202012Validator(
			issue_record_schema, format_checker=FormatChecker(),
		)

		domains = _require_unique_ids(domain_file.get("domains", []), "domain")
		subdomains = _require_unique_ids(subdomain_file.get("subdomains", []), "subdomain")
		collections = _require_unique_ids(collection_file.get("collections", []), "collection")
		capabilities = _require_unique_ids(capability_file.get("capabilities", []), "capability")
		modules = _require_unique_ids(module_file.get("modules", []), "module")
		sources = _require_unique_ids(source_file.get("sources", []), "source", id_field="source_id")
		for source in sources.values():
			_validate_schema(source_validator, source, "Knowledge source")
		relationships = relationship_file.get("relationships", [])
		if not isinstance(relationships, list) or any(not isinstance(item, dict) for item in relationships):
			raise ValueError("Domain relationships must be a list of objects")

		for subdomain in subdomains.values():
			if subdomain.get("domain_id") not in domains:
				raise ValueError(f"Unknown domain for subdomain {subdomain['id']}")
		for collection in collections.values():
			for domain_id in _require_string_list(collection.get("domain_ids"), "collection.domain_ids", non_empty=True):
				if domain_id not in domains:
					raise ValueError(f"Unknown domain in collection {collection['id']}: {domain_id}")
		for relationship in relationships:
			for field in ("from_domain_id", "to_domain_id"):
				if relationship.get(field) not in domains:
					raise ValueError(f"Unknown {field} in domain relationship")
			for field in ("type", "rationale"):
				if not isinstance(relationship.get(field), str) or not relationship[field].strip():
					raise ValueError(f"Domain relationships require a non-empty {field}")
		for module in modules.values():
			if module.get("implementation_status") not in {"implemented_mapping_only", "planned"}:
				raise ValueError(f"Unsupported implementation status for module {module['id']}")
			if not isinstance(module.get("retrieval_scope"), str) or not module["retrieval_scope"].strip():
				raise ValueError(f"Module {module['id']} requires a retrieval_scope")
			for domain_id in _require_string_list(module.get("domain_ids"), "module.domain_ids", non_empty=True):
				if domain_id not in domains:
					raise ValueError(f"Unknown domain in module {module['id']}: {domain_id}")
			for capability_id in _require_string_list(module.get("capability_ids"), "module.capability_ids"):
				if capability_id not in capabilities:
					raise ValueError(f"Unknown capability in module {module['id']}: {capability_id}")

		_validate_issue_catalog(
			issue_catalog, domains, subdomains, issue_record_validator,
		)

		return cls(
			domains, subdomains, collections, capabilities, tuple(relationships), sources, modules,
			issue_catalog, item_validator, source_validator, issue_record_validator,
		)

	def validate_source(self, source: dict[str, Any]) -> None:
		"""Validate source metadata against the versioned schema."""
		_validate_schema(self.source_validator, source, "Knowledge source")

	def validate_issue_record(self, record: dict[str, Any]) -> None:
		"""Validate a structured condition-domain record without implying clinical approval."""
		_validate_schema(self.issue_record_validator, record, "Mental-health issue record")

	def validate_item(self, item: dict[str, Any]) -> None:
		"""Validate required item metadata and preserve source/taxonomy provenance."""
		if not isinstance(item, dict):
			raise TypeError("Knowledge item must be an object")
		required = {
			"item_id", "title", "content_ref", "content_sha256", "domain_id", "subdomain_ids",
			"source_id", "source_version", "evidence_classification", "confidence", "applicable_populations",
			"geographic_relevance", "languages", "clinical_review_status", "safety_review_status",
			"reviewer_refs", "review_status",
			"record_version", "updated_on",
		}
		missing = required.difference(item)
		if missing:
			raise ValueError(f"Knowledge item is missing required fields: {', '.join(sorted(missing))}")
		for field in ("item_id", "title", "content_ref", "record_version"):
			if not isinstance(item[field], str) or not item[field].strip():
				raise ValueError(f"{field} must be a non-empty string")
		if not isinstance(item["content_sha256"], str) or not _SHA256.fullmatch(item["content_sha256"]):
			raise ValueError("content_sha256 must be a 64-character hexadecimal SHA-256")
		if not isinstance(item["domain_id"], str) or item["domain_id"] not in self.domains:
			raise ValueError(f"Unknown domain_id: {item['domain_id']}")
		subdomain_ids = _require_string_list(item["subdomain_ids"], "subdomain_ids", non_empty=True)
		for subdomain_id in subdomain_ids:
			if subdomain_id not in self.subdomains:
				raise ValueError(f"Unknown subdomain_id: {subdomain_id}")
			if self.subdomains[subdomain_id]["domain_id"] != item["domain_id"]:
				raise ValueError(f"Subdomain {subdomain_id} does not belong to {item['domain_id']}")
		if not isinstance(item["source_id"], str) or item["source_id"] not in self.sources:
			raise ValueError(f"Unknown source_id: {item['source_id']}")
		if item["evidence_classification"] not in _EVIDENCE_CLASSES:
			raise ValueError("Unsupported evidence_classification")
		if item["confidence"] not in _CONFIDENCE_LEVELS:
			raise ValueError("Unsupported confidence")
		if item["clinical_review_status"] not in _CLINICAL_REVIEW_STATES:
			raise ValueError("Unsupported clinical_review_status")
		if item["review_status"] not in _ITEM_REVIEW_STATES:
			raise ValueError("Unsupported review_status")
		_require_string_list(item["applicable_populations"], "applicable_populations", non_empty=True)
		_require_string_list(item["geographic_relevance"], "geographic_relevance")
		_require_string_list(item["languages"], "languages", non_empty=True)
		if "collection_ids" in item:
			for collection_id in _require_string_list(item["collection_ids"], "collection_ids"):
				if collection_id not in self.collections:
					raise ValueError(f"Unknown collection_id: {collection_id}")
				if item["domain_id"] not in self.collections[collection_id]["domain_ids"]:
					raise ValueError(f"Domain {item['domain_id']} is not a member of {collection_id}")
		_require_date(item["updated_on"], "updated_on")
		for field in ("published_on", "last_reviewed_on"):
			if field in item:
				_require_date(item[field], field, nullable=True)
		for field in ("review_due_on",):
			if field in item:
				_require_date(item[field], field, nullable=True)
		_validate_schema(self.item_validator, item, "Knowledge item")

	def source_for_item(self, item: dict[str, Any]) -> dict[str, Any]:
		"""Return the registered provenance record after validating its item reference."""
		self.validate_item(item)
		return self.sources[item["source_id"]]

	def domains_for_module(self, module_id: str) -> tuple[str, ...]:
		try:
			return tuple(self.modules[module_id]["domain_ids"])
		except KeyError as error:
			raise ValueError(f"Unknown module_id: {module_id}") from error


def _validate_schema(
	validator: Draft202012Validator, value: dict[str, Any], label: str,
) -> None:
	errors = sorted(validator.iter_errors(value), key=lambda error: tuple(str(part) for part in error.absolute_path))
	if errors:
		error = errors[0]
		location = ".".join(str(part) for part in error.absolute_path) or "<root>"
		raise ValueError(f"{label} schema validation failed at {location}: {error.message}")


def _validate_issue_catalog(
	catalog: dict[str, Any],
	domains: dict[str, dict[str, Any]],
	subdomains: dict[str, dict[str, Any]],
	record_validator: Draft202012Validator,
) -> None:
	if not isinstance(catalog.get("catalogue_version"), str) or not catalog["catalogue_version"].strip():
		raise ValueError("Mental-health issue catalogue requires a catalogue_version")
	domain_id = catalog.get("domain_id")
	if domain_id not in domains:
		raise ValueError(f"Unknown domain for mental-health issue catalogue: {domain_id}")
	if catalog.get("status") != "taxonomy_only":
		raise ValueError("Mental-health issue catalogue must remain taxonomy_only")
	knowledge_domain = catalog.get("knowledge_domain")
	if (not isinstance(knowledge_domain, dict)
			or knowledge_domain.get("id") != "mental_health_knowledge"
			or knowledge_domain.get("name") != "Mental Health Knowledge"):
		raise ValueError("Mental-health issue catalogue requires the Mental Health Knowledge root")
	categories = _require_unique_ids(catalog.get("categories", []), "issue category")
	issue_ids: dict[str, dict[str, Any]] = {}
	canonical_names: set[str] = set()
	for category_id, category in categories.items():
		subdomain = subdomains.get(category_id)
		if subdomain is None or subdomain.get("domain_id") != domain_id:
			raise ValueError(f"Issue category {category_id} is not a subdomain of {domain_id}")
		if not isinstance(category.get("name"), str) or not category["name"].strip():
			raise ValueError(f"Issue category {category_id} requires a name")
		if category["name"] != subdomain["name"]:
			raise ValueError(f"Issue category {category_id} must match its registered subdomain name")
		issues = category.get("issues")
		if not isinstance(issues, list):
			raise ValueError(f"Issue category {category_id} requires an issues list")
		for issue in issues:
			if not isinstance(issue, dict):
				raise ValueError(f"Issue category {category_id} entries must be objects")
			item_id = issue.get("id")
			canonical_name = issue.get("canonical_name")
			if not isinstance(item_id, str) or not item_id.strip():
				raise ValueError(f"Issue category {category_id} entries require a non-empty id")
			if item_id in issue_ids:
				raise ValueError(f"Duplicate mental-health issue id: {item_id}")
			if not isinstance(canonical_name, str) or not canonical_name.strip():
				raise ValueError(f"Mental-health issue {item_id} requires a canonical_name")
			normalized_name = canonical_name.casefold()
			if normalized_name in canonical_names:
				raise ValueError(f"Duplicate mental-health issue title: {canonical_name}")
			canonical_names.add(normalized_name)
			record = {
				"item_id": item_id,
				"canonical_name": canonical_name,
				"alternative_names": issue.get("alternative_names", []),
				"category_id": category_id,
				"subcategory_id": None,
				"record_type": issue.get("record_type"),
				"knowledge_status": "taxonomy_only",
				"clinical_review_status": "pending",
				"clinical_review": {
					"status": "pending",
					"assigned_reviewer": None,
					"approval_timestamp": None,
					"last_reviewed_on": None,
					"review_due_on": None,
					"expires_on": None,
					"revoked_on": None,
					"review_notes_ref": None,
				},
				"knowledge_version": catalog.get("catalogue_version"),
			}
			_validate_schema(record_validator, record, "Mental-health issue record")
			issue.clear()
			issue.update(record)
			issue_ids[item_id] = issue

	listing_labels = _require_unique_ids(catalog.get("listing_labels", []), "listing label")
	allowed_record_types = {
		"condition", "topic", "identity_topic", "service", "professional_service",
		"medico_legal_service", "assessment", "support_information",
	}
	allowed_label_relationships = {
		"service_for", "expanded_label_for", "alternative_title_for",
		"assessment_for", "same_title_as",
	}
	for label_id, label in listing_labels.items():
		if not isinstance(label.get("title"), str) or not label["title"].strip():
			raise ValueError(f"Listing label {label_id} requires a title")
		if label.get("record_type") not in allowed_record_types:
			raise ValueError(f"Listing label {label_id} has an unsupported record_type")
		related_ids = _require_string_list(
			label.get("related_issue_ids"), f"listing label {label_id}.related_issue_ids",
			non_empty=True,
		)
		for related_id in related_ids:
			if related_id not in issue_ids:
				raise ValueError(f"Listing label {label_id} references unknown issue {related_id}")
		if label.get("relationship") not in allowed_label_relationships:
			raise ValueError(f"Listing label {label_id} requires an explicit relationship")
