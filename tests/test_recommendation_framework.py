import json
import shutil
from pathlib import Path

import pytest

from pamha_core.recommendations import RecommendationRegistry


RECOMMENDATIONS_DIR = Path(__file__).parents[1] / "recommendations"


@pytest.fixture
def registry() -> RecommendationRegistry:
	return RecommendationRegistry.load(RECOMMENDATIONS_DIR)


def test_official_pillars_categories_and_types_are_connected(registry: RecommendationRegistry):
	assert set(registry.pillars) == {"REC-001", "REC-002", "REC-003", "REC-004"}
	assert len(registry.categories) >= 15
	assert len(registry.subcategories) >= 30
	assert len(registry.types) >= 30
	assert registry.pillar_for_type("verified_professional_listing") == "REC-003"
	assert registry.pillar_for_type("breathing_exercise") == "REC-002"
	assert registry.pillar_for_type("online_support_group") == "REC-004"
	assert registry.pillar_for_type("educational_article") == "REC-001"
	with pytest.raises(ValueError, match="Unknown recommendation type"):
		registry.pillar_for_type("unknown")


def test_pillars_define_populations_purpose_safety_and_integrations(registry: RecommendationRegistry):
	for pillar in registry.pillars.values():
		assert pillar["purpose"]
		assert pillar["applicable_populations"]
		assert pillar["safety_considerations"]
		assert pillar["potential_integrations"]
		assert all(category_id in registry.categories for category_id in pillar["category_ids"])


def test_safety_and_professional_verification_are_explicit(registry: RecommendationRegistry):
	assert registry.pillars["REC-003"]["eligibility_rule_ids"].count(
		"professional_verification_required"
	) == 1
	assert registry.pillars["REC-002"]["eligibility_rule_ids"].count("safety_permitted") == 1
	assert registry.eligibility_rules["safety_permitted"]["decision"] == "safety_gate"
	assert "professional_verification_required" in registry.categories["professional_matching"]["eligibility_rule_ids"]
	assert "facilitator_verified" in registry.categories["groups_facilitated"]["eligibility_rule_ids"]
	assert "safety_escalation_authorized" in registry.types["safety_human_escalation"]["eligibility_rule_ids"]


def test_machine_readable_schemas_are_valid_json():
	schema_paths = sorted((RECOMMENDATIONS_DIR / "schemas").glob("*.schema.json"))
	assert schema_paths
	schemas = {
		path.name: json.loads(path.read_text(encoding="utf-8"))
		for path in schema_paths
	}
	assert all(schema["$schema"].endswith("2020-12/schema") for schema in schemas.values())
	schema = json.loads(
		(RECOMMENDATIONS_DIR / "schemas" / "recommendation.schema.json").read_text(encoding="utf-8")
	)
	assert {
		"recommendation_id", "pillar_id", "category_id", "title", "description",
		"recommendation_type", "recommendation_reason", "created_at", "updated_at",
		"schema_version", "status",
	}.issubset(schema["required"])
	assert {
		"event_id", "recommendation_id", "from_status", "to_status", "decision",
		"reviewer_ref", "reviewer_role", "occurred_at", "reason",
	}.issubset(schemas["approval-event.schema.json"]["required"])


def valid_recommendation() -> dict:
	return {
		"recommendation_id": "rec-example-001",
		"pillar_id": "REC-001",
		"category_id": "content_education",
		"subcategory_id": "subcat_educational_article",
		"type_id": "educational_article",
		"title": "Example resource",
		"description": "A test-only platform catalog entry.",
		"recommendation_reason": "Matches an explicitly selected topic.",
		"recommendation_source": {"source_type": "platform_catalog", "source_ref": "catalog:item-001"},
		"target_population": ["adults"],
		"eligibility_requirements": ["content_rights_approved", "content_review_approved"],
		"contraindications": [],
		"safety_level": "standard",
		"safety_disposition": {
			"source_module": "pamha_safety",
			"decision": "permitted",
			"policy_version": "1.0.0",
			"signal_ref": None,
		},
		"evidence_reference": [],
		"relevance_score": 0.7,
		"priority": 0.5,
		"confidence": 0.6,
		"estimated_duration": {"value": 5, "unit": "minutes"},
		"delivery_method": "catalog_reference",
		"user_preferences": {"topic": "explicitly_selected"},
		"created_at": "2026-01-01T10:00:00Z",
		"updated_at": "2026-01-01T10:00:00Z",
		"version": "1.0.0",
	}


def test_recommendation_record_validates_and_supports_safety_and_eligibility(registry: RecommendationRegistry):
	record = valid_recommendation()
	registry.validate_recommendation(record)

	record["safety_level"] = "safety_controlled"
	registry.validate_recommendation(record)
	record.pop("safety_disposition")
	with pytest.raises(ValueError, match="require safety_disposition"):
		registry.validate_recommendation(record)


@pytest.mark.parametrize(
	("field", "value", "message"),
	[
		("relevance_score", 1.1, "relevance_score"),
		("priority", True, "priority"),
		("confidence", -0.1, "confidence"),
		("safety_level", "critical", "safety_level"),
		("eligibility_requirements", ["unknown_rule"], "registered eligibility"),
		("type_id", "online_support_group", "does not belong"),
	],
)
def test_invalid_recommendation_records_are_rejected(
	registry: RecommendationRegistry, field: str, value, message: str,
):
	record = valid_recommendation()
	record[field] = value
	with pytest.raises(ValueError, match=message):
		registry.validate_recommendation(record)


def test_recommendation_record_rejects_missing_required_field(registry: RecommendationRegistry):
	record = valid_recommendation()
	del record["recommendation_reason"]
	with pytest.raises(ValueError, match="missing required fields"):
		registry.validate_recommendation(record)


def test_human_escalation_must_originate_from_pamha_safety(registry: RecommendationRegistry):
	record = valid_recommendation()
	record.update({
		"pillar_id": "REC-003",
		"category_id": "professional_referrals",
		"subcategory_id": "subcat_safety_human_escalation",
		"type_id": "safety_human_escalation",
		"recommendation_source": {"source_type": "pamha_module", "source_ref": "pamha-adapt:request"},
		"eligibility_requirements": [
			"safety_escalation_authorized", "referral_destination_verified", "age_and_locale_match",
		],
		"safety_level": "safety_controlled",
		"safety_disposition": {
			"source_module": "pamha_safety",
			"decision": "escalation_required",
		},
		"delivery_method": "human_escalation_handoff",
	})
	with pytest.raises(ValueError, match="must originate from PAMHA-Safety"):
		registry.validate_recommendation(record)
	record["recommendation_source"]["source_ref"] = "pamha-safety:opaque-event"
	registry.validate_recommendation(record)


def test_safety_restriction_overrides_eligible_status(registry: RecommendationRegistry):
	record = valid_recommendation()
	record["status"] = "eligible"
	record["eligibility_decision"] = "eligible"
	record["safety_disposition"] = {
		"source_module": "pamha_safety",
		"decision": "withheld",
	}
	with pytest.raises(ValueError, match="cannot accompany an eligible"):
		registry.validate_recommendation(record)


def test_registry_rejects_broken_pillar_category_reference(tmp_path: Path):
	copy = tmp_path / "recommendations"
	shutil.copytree(RECOMMENDATIONS_DIR, copy)
	path = copy / "taxonomy" / "recommendation_pillars.json"
	data = json.loads(path.read_text(encoding="utf-8"))
	data["pillars"][0]["category_ids"][0] = "unknown_category"
	path.write_text(json.dumps(data), encoding="utf-8")
	with pytest.raises(ValueError, match="Unknown category"):
		RecommendationRegistry.load(copy)
