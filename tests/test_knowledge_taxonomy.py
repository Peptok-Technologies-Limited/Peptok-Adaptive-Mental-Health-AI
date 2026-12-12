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
	assert len(registry.domains) == 21
	assert len(registry.capabilities) == 9
	assert len(registry.collections) == 6
	assert len(registry.subdomains) >= len(registry.domains)
	assert registry.relationships
	assert set(registry.sources) == set()


def test_mental_health_issue_catalogue_preserves_titles_and_separates_listing_labels(
	registry: TaxonomyRegistry,
):
	catalogue = registry.issue_catalog
	categories = catalogue["categories"]
	issues = [issue for category in categories for issue in category["issues"]]
	labels = catalogue["listing_labels"]
	assert "coping strategies" in catalogue["intended_use"]
	assert "not clinical guidance" in catalogue["scope_note"]
	expected_titles = {
		"Academic and Student Support": [
			"Reports for Students with Mental Health Difficulties",
		],
		"Addictions and Compulsive Behaviours": [
			"Addictions Treatment", "Alcohol Addiction Treatment", "Binge Drinking",
			"Gambling Addiction", "Support for Problematic Pornography Use",
			"Compulsive Sexual Behaviour Concerns", "Smoking Cessation",
			"Substance Use and Addictive Disorders",
		],
		"Anger, Impulse and Behavioural Disorders": [
			"Anger Management", "Impulse control disorders", "Limerence",
			"Trichotillomania Treatment",
		],
		"Anxiety and Stress-Related Conditions": [
			"Anxiety", "Depersonalisation and Derealisation (DPDR)",
			"Fear of Public Speaking", "Generalised Anxiety Disorder (GAD)",
			"Panic Attacks", "Perfectionism", "Phobias",
			"Social Anxiety", "Stress",
		],
		"Eating and Body Image Disorders": [
			"Anorexia Nervosa", "Binge Eating Disorder", "Body Dysmorphic Disorder",
			"Bulimia Treatment", "Eating Disorders", "Weight Loss",
		],
		"Grief, Loss and Bereavement": ["Bereavement", "Grief"],
		"LGBTQ+ and Identity": ["LGBT"],
		"Mood and Personality Disorders": [
			"Bipolar Disorder", "Borderline Personality Disorder (BPD)",
			"Mood Related Difficulties", "Narcissistic Personality Disorder",
			"Paranoid personality disorder", "Personality Disorders (PD)",
		],
		"Neurodevelopmental and Learning Disorders": [
			"Attention-Deficit/Hyperactivity Disorder (ADHD)",
			"Autism Spectrum Disorder (ASD)", "Dyscalculia Assessment",
			"Dysgraphia Assessment", "Dyslexia", "Learning difficulties",
			"Neurobehavioral Disorders Treatment",
		],
		"Other Psychological Conditions": [
			"Dissociation", "Selective Mutism",
			"Seasonal Affective Disorder (SAD)", "Psychosomatic Symptoms",
			"Codependency", "Depression",
			"Developmental disorders", "Dissociative Identity Disorder (DID)",
			"Distress & Crisis information", "Pain Management", "Tic Disorders",
		],
		"Psychotic and Severe Mental Health Conditions": [
			"Psychosis", "Munchausen Syndrome",
		],
		"Self-esteem and Emotional Issues": [
			"Emotional difficulties", "Jealousy", "Narcissistic Abuse", "Self Harm",
			"Self-esteem related issues", "Shame",
		],
		"Sexual Health and Relationship Issues": [
			"Erectile dysfunction treatment", "Gender Dysphoria and Transgender Issues",
			"Infidelity", "Loss of Libido", "Premature Ejaculation (PE)",
			"Psychosexual Disorders", "Relationship Break up", "Relationship Issues",
			"Sexual Abuse / Rape", "Vaginismus Treatment",
		],
		"Sleep and Fatigue": [
			"Myalgic Encephalomyelitis/Chronic Fatigue Syndrome (ME/CFS)",
			"Insomnia", "Sleep Disorders",
		],
		"Trauma and PTSD": [
			"Post Traumatic Stress Disorder (PTSD)",
			"Psychological Treatment for Medical Trauma",
		],
	}
	expected_listing_titles = [
		"Anxiety Treatment",
		"Generalised Anxiety Disorder (GAD)/ Worry",
		"Obsessive Compulsive Disorder Treatment",
		"Post Traumatic Stress Disorder (PTSD) and Trauma",
		"Sexual Abuse & Rape",
		"Stress Management",
		"Depression Treatment",
		"Bipolar Disorder Treatment",
		"Postnatal Depression Treatment",
		"Attention Deficit Disorder ADD/ADHD – Assessments and Information",
		"Autism Spectrum Disorder (ASD)",
		"Grief and loss Therapy",
		"Relationship Breakup",
		"LGBT Counselling",
		"Anger Management Counselling",
		"Impulse control disorders",
		"Eating Disorders",
		"Insomnia Treatment",
		"Psychological Treatment for Medical Trauma",
		"Weight Loss",
		"Internet Gaming Addiction",
	]

	assert len(categories) == 26
	assert len(labels) == 21
	actual_titles = {
		category["name"]: [issue["canonical_name"] for issue in category["issues"]]
		for category in categories
	}
	assert set(expected_titles).issubset(actual_titles)
	for category_name, titles in expected_titles.items():
		assert set(titles).issubset(actual_titles[category_name])
	assert [label["title"] for label in labels] == expected_listing_titles
	assert len({issue["item_id"] for issue in issues}) == len(issues)
	assert len({issue["canonical_name"].casefold() for issue in issues}) == len(issues)
	assert {label["title"] for label in labels}.intersection(
		issue["canonical_name"] for issue in issues
	)
	assert all(issue["knowledge_status"] == "taxonomy_only" for issue in issues)
	assert all(issue["clinical_review_status"] == "pending" for issue in issues)
	assert "provenance" not in catalogue
	assert all("source_provenance" not in issue and "provenance_ref" not in issue for issue in issues)
	assert all("source_provenance" not in label for label in labels)
	corpus_item_required = set(registry.item_validator.schema["required"])
	assert {
		"source_id", "source_version", "content_sha256",
		"safety_review_status", "reviewer_refs",
	}.issubset(corpus_item_required)
	assert any(issue["record_type"] == "service" for issue in issues)
	assert any(issue["record_type"] == "professional_service" for issue in issues)
	assert any(issue["record_type"] == "assessment" for issue in issues)
	assert "medico_legal_service" in registry.issue_record_validator.schema["properties"]["record_type"]["enum"]
	assert all(
		related_id in {issue["item_id"] for issue in issues}
		for label in labels for related_id in label["related_issue_ids"]
	)
	title_by_id = {issue["item_id"]: issue["canonical_name"] for issue in issues}
	assert {
		label["title"]: [title_by_id[item_id] for item_id in label["related_issue_ids"]]
		for label in labels
	} == {
		"Anxiety Treatment": ["Anxiety"],
		"Generalised Anxiety Disorder (GAD)/ Worry": [
			"Generalised Anxiety Disorder (GAD)",
		],
		"Obsessive Compulsive Disorder Treatment": [
			"Obsessive-Compulsive Disorder (OCD)",
		],
		"Post Traumatic Stress Disorder (PTSD) and Trauma": [
			"Post Traumatic Stress Disorder (PTSD)",
		],
		"Sexual Abuse & Rape": ["Sexual Abuse / Rape"],
		"Stress Management": ["Stress"],
		"Depression Treatment": ["Depression"],
		"Bipolar Disorder Treatment": ["Bipolar Disorder"],
		"Postnatal Depression Treatment": ["Postpartum Depression"],
		"Attention Deficit Disorder ADD/ADHD – Assessments and Information": [
			"Attention-Deficit/Hyperactivity Disorder (ADHD)",
		],
		"Autism Spectrum Disorder (ASD)": ["Autism Spectrum Disorder (ASD)"],
		"Grief and loss Therapy": ["Grief", "Bereavement"],
		"Relationship Breakup": ["Relationship Break up"],
		"LGBT Counselling": ["LGBT"],
		"Anger Management Counselling": ["Anger Management"],
		"Impulse control disorders": ["Impulse control disorders"],
		"Eating Disorders": ["Eating Disorders"],
		"Insomnia Treatment": ["Insomnia"],
		"Psychological Treatment for Medical Trauma": [
			"Psychological Treatment for Medical Trauma",
		],
		"Weight Loss": ["Weight Loss"],
		"Internet Gaming Addiction": ["Gaming Disorder"],
	}


def test_expanded_issue_catalogue_separates_conditions_topics_and_services(
	registry: TaxonomyRegistry,
):
	catalogue = registry.issue_catalog
	categories = {category["id"]: category for category in catalogue["categories"]}
	expected_categories = {
		"child_adolescent_mental_health",
		"caregiver_family_mental_health",
		"mens_mental_health",
		"mental_health_treatment_recovery",
		"neurocognitive_disorders",
		"obsessive_compulsive_related_disorders",
		"psychological_symptoms_experiences",
		"somatic_health_related_psychological_conditions",
		"trauma_abuse_adverse_experiences",
		"womens_reproductive_mental_health",
		"suicide_prevention_crisis_support",
	}
	assert expected_categories.issubset(categories)

	issues = {
		issue["item_id"]: (category["id"], issue)
		for category in categories.values()
		for issue in category["issues"]
	}
	expected_records = {
		"major-depressive-disorder": ("mood_personality_disorders", "condition"),
		"panic-disorder": ("anxiety_stress_related_conditions", "condition"),
		"prolonged-grief-disorder": ("grief_loss_bereavement", "condition"),
		"obsessive-compulsive-disorders": (
			"obsessive_compulsive_related_disorders", "condition",
		),
		"gaming-disorder": ("addictions_compulsive_behaviours", "condition"),
		"complex-post-traumatic-stress-disorder-c-ptsd": ("trauma_ptsd", "condition"),
		"emotional-numbness": ("psychological_symptoms_experiences", "topic"),
		"premenstrual-dysphoric-disorder-pmdd": (
			"womens_reproductive_mental_health", "condition",
		),
		"mild-cognitive-impairment": ("neurocognitive_disorders", "condition"),
		"suicidal-thoughts": ("suicide_prevention_crisis_support", "support_information"),
		"cognitive-behavioural-therapy": (
			"mental_health_treatment_recovery", "professional_service",
		),
	}
	for item_id, (category_id, record_type) in expected_records.items():
		actual_category, issue = issues[item_id]
		assert actual_category == category_id
		assert issue["record_type"] == record_type
	assert issues["sex-addiction"][1]["record_type"] == "topic"
	assert issues["compulsive-sexual-behaviour-disorder-csbd"][1]["record_type"] == "condition"
	assert issues["pornography-addiction-treatment"][1]["canonical_name"] == (
		"Support for Problematic Pornography Use"
	)
	assert "physical-conditions-treatment" not in issues
	assert all(issue["knowledge_status"] == "taxonomy_only" for _, issue in issues.values())


def test_issue_catalogue_records_validate_against_structured_record_schema(
	registry: TaxonomyRegistry,
):
	issue = registry.issue_catalog["categories"][0]["issues"][0]
	registry.validate_issue_record(issue)
	assert issue["clinical_review"]["assigned_reviewer"] is None
	assert issue["clinical_review"]["approval_timestamp"] is None
	clinical_record = dict(issue, knowledge_status="draft")
	with pytest.raises(ValueError, match="provenance_ref"):
		registry.validate_issue_record(clinical_record)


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
		"safety_review_status": "pending",
		"reviewer_refs": {"content": None, "clinical": None, "safety": None},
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
		"safety_review_status": "pending",
		"reviewer_refs": {"content": None, "clinical": None, "safety": None},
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
