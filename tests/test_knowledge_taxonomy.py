import json
import shutil
from pathlib import Path

import pytest

from pamha_core.knowledge import TaxonomyRegistry

KNOWLEDGE_DIR = Path(__file__).parents[1] / "knowledge"


@pytest.fixture
def registry() -> TaxonomyRegistry:
	return TaxonomyRegistry.load(KNOWLEDGE_DIR)


def test_taxonomy_has_twenty_domains_and_valid_references(registry: TaxonomyRegistry):
	assert len(registry.domains) == 20
	assert len(registry.capabilities) == 9
	assert len(registry.collections) == 6
	assert len(registry.subdomains) >= len(registry.domains)
	assert registry.relationships
	assert set(registry.sources) == set()


def test_cross_cutting_collection_covers_all_domains_without_duplicate_records(
	registry: TaxonomyRegistry,
):
	contextual_domains = set(registry.collections["cultural_contextual"]["domain_ids"])
	assert contextual_domains == set(registry.domains)
	assert registry.domains["mental_health_research_evidence"]["family"] == "clinical_scientific"
	assert "mental_health_research_evidence" not in registry.collections[
		"assessment_measurement"
	]["domain_ids"]


def test_module_routes_are_explicit_about_implementation_status(registry: TaxonomyRegistry):
	assert registry.modules["pamha_insights"]["implementation_status"] == "implemented_mapping_only"
	assert registry.modules["pamha_score"]["implementation_status"] == "implemented_mapping_only"
	for module_id in ("pamha_converse", "pamha_safety", "pamha_adapt"):
		assert registry.modules[module_id]["implementation_status"] == "planned"
		assert registry.domains_for_module(module_id)
	with pytest.raises(ValueError, match="Unknown module_id"):
		registry.domains_for_module("unknown")


def test_taxonomy_metadata_schemas_are_valid_json():
	for schema_path in (KNOWLEDGE_DIR / "schemas").glob("*.schema.json"):
		schema = json.loads(schema_path.read_text(encoding="utf-8"))
		assert schema["$schema"].endswith("2020-12/schema")
		assert schema["required"]


def test_item_classification_requires_registered_source_and_matching_subdomain(
	registry: TaxonomyRegistry, tmp_path: Path,
):
	source = {
		"source_id": "synthetic-test-source",
		"title": "Synthetic test source",
		"source_type": "other",
		"publisher": "Test fixture",
		"acquired_on": "2026-01-01",
		"license": {
			"name": "test-only",
			"version": "1",
			"commercial_ai_use_permission": "unknown",
			"knowledge_retrieval_permission": "unknown",
			"redistribution_permission": "unknown",
			"model_training_permission": "unknown",
			"attribution_requirements": "test",
			"modification_restrictions": "test",
			"redistribution_restrictions": "test",
		},
		"rights_review": {"status": "pending", "reviewer_role": "test", "reviewed_on": None},
		"evidence_classification": "educational_reference",
		"evidence_quality": "not_assessed",
		"confidence": "not_assessed",
		"applicable_populations": ["adults"],
		"geographic_relevance": [],
		"cultural_relevance": [],
		"language": "en",
		"clinical_review": {"status": "pending"},
		"last_reviewed_on": None,
		"review_due_on": None,
		"update_status": "unknown",
		"review_status": "pending",
		"record_version": "1",
	}
	tmp_knowledge = tmp_path / "knowledge"
	shutil.copytree(KNOWLEDGE_DIR, tmp_knowledge)
	source_registry_path = tmp_knowledge / "sources" / "source_registry.json"
	source_registry_path.write_text(
		json.dumps({"registry_version": "test", "sources": [source]}),
		encoding="utf-8",
	)
	registry = TaxonomyRegistry.load(tmp_knowledge)
	item = {
		"item_id": "synthetic-item",
		"title": "Synthetic item",
		"content_ref": "opaque://test/item",
		"content_sha256": "a" * 64,
		"domain_id": "psychology",
		"subdomain_ids": ["psychology_cognition"],
		"source_id": source["source_id"],
		"source_version": "1",
		"evidence_classification": "educational_reference",
		"confidence": "not_assessed",
		"applicable_populations": ["adults"],
		"geographic_relevance": [],
		"languages": ["en"],
		"clinical_review_status": "pending",
		"review_status": "pending",
		"record_version": "1",
		"updated_on": "2026-01-01",
		"limitations": [],
		"age_groups": ["adults"],
	}

	registry.validate_item(item)
	assert registry.source_for_item(item) == source

	item["subdomain_ids"] = ["sleep_science"]
	with pytest.raises(ValueError, match="does not belong"):
		registry.validate_item(item)
	item["subdomain_ids"] = ["psychology_cognition"]
	item["source_id"] = "unregistered"
	with pytest.raises(ValueError, match="Unknown source_id"):
		registry.validate_item(item)


def test_runtime_item_schema_requires_limits_and_age_groups(registry: TaxonomyRegistry):
	item = {
		"item_id": "item",
		"title": "Title",
		"content_ref": "knowledge://item",
		"content_sha256": "a" * 64,
		"domain_id": "psychology",
		"subdomain_ids": ["psychology_cognition"],
		"source_id": "source",
		"source_version": "1",
		"evidence_classification": "educational_reference",
		"confidence": "not_assessed",
		"applicable_populations": ["adults"],
		"age_groups": ["adults"],
		"geographic_relevance": [],
		"languages": ["en"],
		"limitations": [],
		"clinical_review_status": "pending",
		"review_status": "pending",
		"record_version": "1",
		"updated_on": "2026-01-01",
	}
	with pytest.raises(ValueError, match="Unknown source_id"):
		registry.validate_item(item)
	item["source_id"] = "registered"
	registry.sources["registered"] = {
		"source_id": "registered",
	}
	item.pop("limitations")
	with pytest.raises(ValueError, match="limitations"):
		registry.validate_item(item)
