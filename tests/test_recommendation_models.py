import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.recommendations import (
	ApprovalActor,
	ApprovalRole,
	ContentDifficulty,
	ContentFormat,
	ContentRecommendation,
	CopingToolRecommendation,
	DurableRecommendationApprovalService,
	EligibilityContext,
	EligibilityRules,
	EvidenceQuality,
	EvidenceReference,
	EvidenceType,
	FeedbackType,
	ModerationStatus,
	PermissionStatus,
	ProfessionalCredentialStatus,
	ProfessionalHelpRecommendation,
	ProfessionalVerifier,
	Recommendation,
	RecommendationApprovalWorkflow,
	RecommendationBundle,
	RecommendationFeedback,
	RecommendationSource,
	RecommendationStatus,
	RecommendationValidationService,
	ReviewStatus,
	SafetyLevel,
	SafetyMetadata,
	SourceType,
	SQLiteRecommendationRepository,
	SupportGroupFormat,
	SupportGroupRecommendation,
)
from pamha_core.recommendations.models import (
	INITIAL_COPING_TOOL_TYPES,
	EngagementStatus,
)
from pamha_core.recommendations.registry import RecommendationRegistry

ROOT = Path(__file__).parents[1]
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def registry() -> RecommendationRegistry:
	return RecommendationRegistry.load(ROOT / "recommendations")


@pytest.fixture
def validator(registry: RecommendationRegistry) -> RecommendationValidationService:
	return RecommendationValidationService(registry)


def build_recommendation(
	registry: RecommendationRegistry,
	recommendation_id: str = "rec-001",
	type_id: str = "educational_article",
	*,
	status: RecommendationStatus = RecommendationStatus.DRAFT,
	source_id: str | None = None,
	evidence_ids: tuple[str, ...] = (),
) -> Recommendation:
	type_record = registry.types[type_id]
	category = registry.categories[type_record["category_id"]]
	subcategory_id = next(
		subcategory_id for subcategory_id, subcategory in registry.subcategories.items()
		if type_id in subcategory["recommendation_type_ids"]
	)
	return Recommendation(
		recommendation_id=recommendation_id,
		pillar_id=category["pillar_id"],
		category_id=category["id"],
		subcategory_id=subcategory_id,
		title="Synthetic example",
		description="Synthetic fixture; not a real recommendation or evidence claim.",
		recommendation_type=type_id,
		recommendation_reason="Synthetic test reason.",
		created_at=NOW,
		updated_at=NOW,
		status=status,
		target_population=("adults",),
		source_id=source_id or f"source-{recommendation_id}",
		evidence_references=evidence_ids,
		eligibility_requirements=tuple(
			type_record.get("eligibility_rule_ids", category["eligibility_rule_ids"])
		),
		delivery_method=category["delivery_methods"][0],
	)


def build_source(
	recommendation: Recommendation,
	*,
	commercial: PermissionStatus = PermissionStatus.PERMITTED,
) -> RecommendationSource:
	return RecommendationSource(
		source_id=recommendation.source_id,
		source_type=SourceType.PLATFORM_CATALOG,
		source_name="Synthetic catalog source",
		author_or_organisation="Synthetic test fixture",
		source_url="https://example.invalid/synthetic",
		publication_date=None,
		licence_type="Synthetic test terms",
		commercial_use_permission=commercial,
		training_permission=PermissionStatus.UNKNOWN,
		redistribution_permission=PermissionStatus.PERMITTED,
		delivery_permission=PermissionStatus.PERMITTED,
		attribution_requirements="Synthetic test fixture",
		verification_status=ReviewStatus.APPROVED,
		last_reviewed_at=NOW,
	)


def build_safety(recommendation: Recommendation, *, professional_review: bool = False) -> SafetyMetadata:
	return SafetyMetadata(
		safety_id=f"safety-{recommendation.recommendation_id}",
		recommendation_id=recommendation.recommendation_id,
		safety_level=SafetyLevel.STANDARD,
		potential_risks=(),
		contraindications=(),
		safeguarding_requirements=(),
		professional_review_required=professional_review,
		escalation_required=False,
		safety_review_status=ReviewStatus.APPROVED,
		reviewed_by="reviewer:synthetic",
		last_reviewed_at=NOW,
	)


def build_eligibility(recommendation: Recommendation) -> EligibilityRules:
	return EligibilityRules(
		eligibility_id=f"eligibility-{recommendation.recommendation_id}",
		recommendation_id=recommendation.recommendation_id,
		minimum_age=18,
		maximum_age=120,
		applicable_populations=("adults",),
		required_user_consent=("recommendation_personalization",),
	)


def build_pillar_details(recommendation: Recommendation):
	type_id = recommendation.recommendation_type
	if recommendation.pillar_id == "REC-001":
		return ContentRecommendation(
			recommendation=recommendation,
			content_id=f"content-{recommendation.recommendation_id}",
			content_format=ContentFormat.ARTICLE,
			content_provider="Synthetic provider",
			resource_reference="catalog:synthetic-resource",
			subject_area="general wellbeing",
			language="en",
			content_difficulty=ContentDifficulty.BEGINNER,
			age_suitability=("adults",),
			content_review_status=ReviewStatus.APPROVED,
			licence_type="Synthetic permission",
			licence_permissions=PermissionStatus.PERMITTED,
			duration_minutes=5,
		)
	if recommendation.pillar_id == "REC-002":
		return CopingToolRecommendation(
			recommendation=recommendation,
			tool_id=f"tool-{recommendation.recommendation_id}",
			tool_type="journaling",
			activity_instructions="Synthetic instructions for tests only.",
			intended_purpose="self-reflection",
			estimated_duration_minutes=5,
			required_materials=(),
			difficulty_level=ContentDifficulty.BEGINNER,
			frequency_recommendation="Optional; user-directed.",
			completion_criteria="Stop when ready.",
			potential_contraindications=(),
			safety_instructions=("Stop if the activity feels distressing.",),
			adaptation_options=("Skip or shorten the activity.",),
		)
	if recommendation.pillar_id == "REC-003":
		return ProfessionalHelpRecommendation(
			recommendation=recommendation,
			professional_reference="professional:synthetic",
			professional_category="counsellor",
			credential_status=ProfessionalCredentialStatus.VERIFIED,
			verifier=ProfessionalVerifier.PAMHA_VERIFY,
			professional_specialisations=("general",),
			service_type="consultation",
			regulatory_authority="Synthetic regulator reference",
			verification_checked_at=NOW,
			service_region=("XX",),
			matching_criteria=("user-selected preference",),
		)
	if type_id == "peer_community":
		group_category = "peer"
	else:
		group_category = "topic"
	return SupportGroupRecommendation(
		recommendation=recommendation,
		group_reference=f"group-{recommendation.recommendation_id}",
		group_category=group_category,
		group_format=SupportGroupFormat.ONLINE,
		topic_or_focus="Synthetic topic",
		moderation_status=ModerationStatus.MODERATED,
		age_eligibility=build_eligibility(recommendation),
		language="en",
		membership_requirements=("Accept group rules.",),
		accessibility_information=(),
		safety_safeguarding_requirements=("Published moderation process.",),
	)


def build_bundle(
	registry: RecommendationRegistry,
	recommendation_id: str = "rec-001",
	type_id: str = "educational_article",
	*,
	commercial: PermissionStatus = PermissionStatus.PERMITTED,
	professional_review: bool = False,
	status: RecommendationStatus = RecommendationStatus.DRAFT,
) -> RecommendationBundle:
	recommendation = build_recommendation(registry, recommendation_id, type_id, status=status)
	return RecommendationBundle(
		recommendation=recommendation,
		source=build_source(recommendation, commercial=commercial),
		evidence_references=(),
		eligibility_rules=build_eligibility(recommendation),
		safety_metadata=build_safety(recommendation, professional_review=professional_review),
		pillar_details=build_pillar_details(recommendation),
	)


def test_core_recommendation_serializes_and_round_trips(registry: RecommendationRegistry):
	recommendation = build_recommendation(registry)
	serialized = recommendation.to_json()
	loaded = Recommendation.from_json(serialized)
	assert loaded == recommendation
	assert json.loads(serialized)["schema_version"] == "v1"
	assert loaded.status is RecommendationStatus.DRAFT


@pytest.mark.parametrize(
	"type_id",
	[
		"educational_article",
		"guided_journaling",
		"therapist_match",
		"peer_community",
	],
)
def test_each_pillar_has_a_valid_model_and_bundle_round_trip(
	registry: RecommendationRegistry, validator: RecommendationValidationService, type_id: str,
):
	bundle = build_bundle(registry, type_id=type_id)
	validator.validate(bundle)
	round_trip = RecommendationBundle.from_json(bundle.to_json())
	assert round_trip == bundle
	validator.validate(round_trip)


def test_bundle_deserialization_rejects_missing_or_malformed_required_data(
	registry: RecommendationRegistry,
):
	bundle = build_bundle(registry)
	with pytest.raises(ValueError, match="missing required fields"):
		RecommendationBundle.from_dict({"evidence_references": []})
	with pytest.raises(ValueError, match="JSON array"):
		RecommendationBundle.from_dict({
			"recommendation": bundle.recommendation.to_dict(),
			"evidence_references": {},
		})


def test_all_initial_coping_tool_types_are_available():
	assert INITIAL_COPING_TOOL_TYPES == {"journaling", "gratitude", "breathing", "habit_tracking"}


def test_custom_coping_tool_types_can_be_registered(
	registry: RecommendationRegistry, validator: RecommendationValidationService,
):
	validator.register_coping_tool_type("body_scan")
	recommendation = build_recommendation(registry, type_id="mindfulness_exercise")
	details = build_pillar_details(recommendation)
	details = CopingToolRecommendation(
		recommendation=details.recommendation,
		tool_id=details.tool_id,
		tool_type="body_scan",
		activity_instructions=details.activity_instructions,
		intended_purpose=details.intended_purpose,
		estimated_duration_minutes=details.estimated_duration_minutes,
		required_materials=details.required_materials,
		difficulty_level=details.difficulty_level,
		frequency_recommendation=details.frequency_recommendation,
		completion_criteria=details.completion_criteria,
		potential_contraindications=details.potential_contraindications,
		safety_instructions=details.safety_instructions,
		adaptation_options=details.adaptation_options,
	)
	bundle = build_bundle(registry, type_id="mindfulness_exercise")
	validator.validate(RecommendationBundle(
		bundle.recommendation, bundle.source, bundle.evidence_references,
		bundle.eligibility_rules, bundle.safety_metadata, details,
	))


def test_duplicate_ids_unknown_pillars_and_schema_versions_are_rejected(
	registry: RecommendationRegistry, validator: RecommendationValidationService,
):
	bundle = build_bundle(registry)
	with pytest.raises(ValueError, match="Duplicate recommendation_id"):
		validator.validate(bundle, existing_recommendation_ids=("rec-001",))
	with pytest.raises(ValueError, match="Unknown pillar"):
		build_recommendation(registry, "rec-bad", status=RecommendationStatus.DRAFT).__class__(
			recommendation_id="rec-bad", pillar_id="REC-999", category_id="content_education",
			title="bad", description="bad", recommendation_type="educational_article",
			recommendation_reason="bad", created_at=NOW, updated_at=NOW,
		)
	with pytest.raises(ValueError, match="Unsupported schema_version"):
		Recommendation.from_dict({
			**build_recommendation(registry).to_dict(),
			"schema_version": "v99",
		})


def test_invalid_category_and_unknown_type_are_rejected(
	registry: RecommendationRegistry, validator: RecommendationValidationService,
):
	bundle = build_bundle(registry)
	invalid = Recommendation(
		**{
			**bundle.recommendation.__dict__,
			"category_id": "groups_discovery",
		}
	)
	with pytest.raises(ValueError, match="does not belong to pillar"):
		validator.validate(RecommendationBundle(
			invalid, bundle.source, bundle.evidence_references, bundle.eligibility_rules,
			bundle.safety_metadata, build_pillar_details(invalid),
		))
	with pytest.raises(ValueError, match="Unknown recommendation type"):
		invalid = Recommendation(**{
			**bundle.recommendation.__dict__,
			"recommendation_type": "unknown_type",
		})
		validator.validate(RecommendationBundle(
			invalid, bundle.source, bundle.evidence_references, bundle.eligibility_rules,
			bundle.safety_metadata, build_pillar_details(invalid),
		))


def test_age_range_validation_and_exclusion_criteria(
	registry: RecommendationRegistry, validator: RecommendationValidationService,
):
	with pytest.raises(ValueError, match="minimum_age"):
		EligibilityRules("elig-1", "rec-1", minimum_age=20, maximum_age=18)
	bundle = build_bundle(registry)
	rules = EligibilityRules(
		eligibility_id="eligibility-rec-001",
		recommendation_id="rec-001",
		minimum_age=18,
		maximum_age=25,
		applicable_populations=("adults",),
		exclusion_criteria=("excluded-condition",),
		required_user_consent=("recommendation_personalization",),
	)
	bundle = RecommendationBundle(
		bundle.recommendation, bundle.source, bundle.evidence_references,
		rules, bundle.safety_metadata, bundle.pillar_details,
	)
	with pytest.raises(ValueError, match="outside the eligibility range"):
		validator.validate(bundle, eligibility_context=EligibilityContext(age=30))
	with pytest.raises(ValueError, match="Required user consent"):
		validator.validate(bundle, eligibility_context=EligibilityContext(age=20))
	with pytest.raises(ValueError, match="exclusion criterion"):
		validator.validate(bundle, eligibility_context=EligibilityContext(
			age=20,
			consents=frozenset({"recommendation_personalization"}),
			matched_exclusion_criteria=frozenset({"excluded-condition"}),
		))


def test_source_provenance_and_commercial_permission_are_not_assumed(
	registry: RecommendationRegistry, validator: RecommendationValidationService,
):
	bundle = build_bundle(
		registry,
		commercial=PermissionStatus.UNKNOWN,
		status=RecommendationStatus.PENDING_REVIEW,
	)
	validator.validate(bundle)
	with pytest.raises(ValueError, match="Commercial-use permission"):
		validator.validate(bundle, require_approval_ready=True)
	with pytest.raises(ValueError, match="match the source record"):
		validator.validate(RecommendationBundle(
			bundle.recommendation,
			build_source(bundle.recommendation).__class__(
				**{**build_source(bundle.recommendation).__dict__, "source_id": "different-source"}
			),
			bundle.evidence_references, bundle.eligibility_rules,
			bundle.safety_metadata, bundle.pillar_details,
		))


def test_evidence_references_must_resolve_and_retain_provenance(
	registry: RecommendationRegistry, validator: RecommendationValidationService,
):
	recommendation = build_recommendation(registry, evidence_ids=("evidence-1",))
	bundle = build_bundle(registry)
	bundle = RecommendationBundle(
		recommendation, build_source(recommendation), (),
		build_eligibility(recommendation), build_safety(recommendation),
		build_pillar_details(recommendation),
	)
	with pytest.raises(ValueError, match="resolve to registered evidence"):
		validator.validate(bundle)
	evidence = EvidenceReference(
		"evidence-1", EvidenceType.EDUCATIONAL_RESOURCE, "Synthetic evidence fixture",
		"Synthetic institution", None, "opaque:evidence-reference",
		EvidenceQuality.NOT_ASSESSED, ("adults",), ("Not evidence of clinical effectiveness.",),
		ReviewStatus.APPROVED, "reviewer:synthetic", NOW,
	)
	valid = RecommendationBundle(
		recommendation, build_source(recommendation), (evidence,),
		build_eligibility(recommendation), build_safety(recommendation),
		build_pillar_details(recommendation),
	)
	validator.validate(valid)


def test_invalid_safety_metadata_and_unreviewed_content_block_activation(
	registry: RecommendationRegistry, validator: RecommendationValidationService,
):
	with pytest.raises(ValueError, match="escalation_conditions"):
		SafetyMetadata(
			"safety-x", "rec-x", SafetyLevel.SAFETY_CONTROLLED,
			escalation_required=True,
		)
	bundle = build_bundle(registry)
	unreviewed_details = ContentRecommendation(
		**{
			**bundle.pillar_details.__dict__,
			"content_review_status": ReviewStatus.PENDING,
		}
	)
	ready = RecommendationBundle(
		bundle.recommendation, bundle.source, bundle.evidence_references,
		bundle.eligibility_rules, bundle.safety_metadata, unreviewed_details,
	)
	with pytest.raises(ValueError, match="Content review must be approved"):
		validator.validate(ready, require_approval_ready=True)


def test_professional_verification_cannot_be_asserted_by_ai(registry: RecommendationRegistry):
	recommendation = build_recommendation(registry, type_id="therapist_match")
	with pytest.raises(ValueError, match="authorized verifier"):
		ProfessionalHelpRecommendation(
			recommendation=recommendation,
			professional_reference="professional:synthetic",
			professional_category="counsellor",
			credential_status=ProfessionalCredentialStatus.VERIFIED,
			verifier=ProfessionalVerifier.NOT_VERIFIED,
			verification_checked_at=NOW,
			service_type="consultation",
		)


def test_feedback_is_pseudonymous_consent_aware_and_json_serializable():
	feedback = RecommendationFeedback(
		feedback_id="feedback:opaque",
		recommendation_id="rec-001",
		user_reference="tenant-user:opaque",
		feedback_type=FeedbackType.COMPLETED,
		engagement_status=EngagementStatus.COMPLETED,
		user_reported_usefulness=True,
		user_reported_experience="positive",
		feedback_timestamp=NOW,
		consent_status=True,
	)
	assert RecommendationFeedback.from_json(feedback.to_json()) == feedback
	with pytest.raises(ValueError, match="requires consent"):
		RecommendationFeedback(
			"feedback:2", "rec-001", "opaque-user", FeedbackType.HELPFUL,
			None, True, "positive", NOW, False,
		)


def test_workflow_requires_authorization_review_and_audits_transitions(
	registry: RecommendationRegistry, validator: RecommendationValidationService,
):
	bundle = build_bundle(registry)
	workflow = RecommendationApprovalWorkflow(validator)
	workflow.register(bundle)
	with pytest.raises(ValueError, match="Duplicate recommendation_id"):
		workflow.register(bundle)
	with pytest.raises(PermissionError, match="Only an editor"):
		workflow.submit_for_review(
			"rec-001", ApprovalActor("reviewer:unauthorized", ApprovalRole.REVIEWER),
			NOW, reason="Not authorized",
		)
	with pytest.raises(ValueError, match="actor must be an ApprovalActor"):
		workflow.submit_for_review("rec-001", "unauthenticated", NOW, reason="Invalid actor")
	with pytest.raises(PermissionError, match="Only a publisher"):
		workflow.activate(
			"rec-001", ApprovalActor("editor:synthetic", ApprovalRole.EDITOR),
			NOW, reason="Not authorized",
		)
	workflow.submit_for_review(
		"rec-001", ApprovalActor("editor:synthetic", ApprovalRole.EDITOR),
		NOW, reason="Synthetic submission", change_refs=("change:1",),
	)
	workflow.approve(
		"rec-001", ApprovalActor("reviewer:synthetic", ApprovalRole.REVIEWER),
		NOW, reason="Synthetic review", change_refs=("review:1",),
	)
	workflow.activate(
		"rec-001", ApprovalActor("publisher:synthetic", ApprovalRole.PUBLISHER),
		NOW, reason="Synthetic activation", change_refs=("release:1",),
	)
	assert workflow.get("rec-001").recommendation.status is RecommendationStatus.ACTIVE
	assert [event.decision.value for event in workflow.events] == ["submitted", "approved", "activated"]
	exported = json.loads(workflow.export_events_json())
	assert exported[1]["reviewer_ref"] == "reviewer:synthetic"
	assert exported[2]["change_refs"] == ["release:1"]
	workflow.suspend(
		"rec-001", ApprovalActor("safety-reviewer:synthetic", ApprovalRole.SAFETY_REVIEWER),
		NOW, reason="Synthetic safety pause",
	)
	workflow.approve(
		"rec-001", ApprovalActor("reviewer:synthetic", ApprovalRole.REVIEWER),
		NOW, reason="Synthetic re-review",
	)
	assert workflow.get("rec-001").recommendation.status is RecommendationStatus.APPROVED


def test_workflow_blocks_unreviewed_or_unlicensed_activation(
	registry: RecommendationRegistry, validator: RecommendationValidationService,
):
	bundle = build_bundle(registry, commercial=PermissionStatus.UNKNOWN)
	workflow = RecommendationApprovalWorkflow(validator)
	workflow.register(bundle)
	workflow.submit_for_review(
		"rec-001", ApprovalActor("editor:synthetic", ApprovalRole.EDITOR),
		NOW, reason="Synthetic submission",
	)
	with pytest.raises(ValueError, match="Commercial-use permission"):
		workflow.approve(
			"rec-001", ApprovalActor("reviewer:synthetic", ApprovalRole.REVIEWER),
			NOW, reason="Cannot approve unknown rights",
		)


def test_clinical_review_requires_clinical_or_safety_reviewer(
	registry: RecommendationRegistry, validator: RecommendationValidationService,
):
	bundle = build_bundle(registry, professional_review=True)
	workflow = RecommendationApprovalWorkflow(validator)
	workflow.register(bundle)
	workflow.submit_for_review(
		"rec-001", ApprovalActor("editor:synthetic", ApprovalRole.EDITOR),
		NOW, reason="Synthetic submission",
	)
	with pytest.raises(PermissionError, match="Clinical or safety reviewer"):
		workflow.approve(
			"rec-001", ApprovalActor("reviewer:synthetic", ApprovalRole.REVIEWER),
			NOW, reason="Requires clinical review",
		)
	workflow.approve(
		"rec-001", ApprovalActor("safety:synthetic", ApprovalRole.SAFETY_REVIEWER),
		NOW, reason="Synthetic safety review",
	)


def test_durable_approval_service_authenticates_roles_and_persists_transitions(
	registry: RecommendationRegistry, validator: RecommendationValidationService,
	tmp_path: Path,
):
	repository = SQLiteRecommendationRepository(tmp_path / "approval.sqlite")
	service = DurableRecommendationApprovalService(repository, validator)
	editor = TenantPrincipal(
		"tenant:approval", "editor:authenticated",
		frozenset({"recommendations:approval:register", "recommendations:approval:submit"}),
		frozenset({ApprovalRole.EDITOR.value}),
	)
	reviewer = TenantPrincipal(
		"tenant:approval", "reviewer:authenticated",
		frozenset({"recommendations:approval:approve"}),
		frozenset({ApprovalRole.REVIEWER.value}),
	)
	publisher = TenantPrincipal(
		"tenant:approval", "publisher:authenticated",
		frozenset({"recommendations:approval:activate"}),
		frozenset({ApprovalRole.PUBLISHER.value}),
	)
	spoofed = TenantPrincipal(
		"tenant:approval", "user:authenticated",
		frozenset({"recommendations:approval:register"}),
	)
	bundle = build_bundle(registry)

	with pytest.raises(PermissionError, match="Authenticated recommendation approval role"):
		service.register(spoofed, bundle)

	service.register(editor, bundle)
	service.submit_for_review(editor, "rec-001", reason="Review requested")
	submitter_reviewer = TenantPrincipal(
		"tenant:approval", editor.subject,
		frozenset({"recommendations:approval:approve"}),
		frozenset({ApprovalRole.EDITOR.value, ApprovalRole.REVIEWER.value}),
	)
	with pytest.raises(PermissionError, match="other than its submitter"):
		service.approve(submitter_reviewer, "rec-001", reason="Self-approval")
	service.approve(reviewer, "rec-001", reason="Review completed")
	result = service.activate(publisher, "rec-001", reason="Approved release")
	assert RecommendationBundle.from_dict(result["bundle"]).recommendation.status is RecommendationStatus.ACTIVE
	assert [event["decision"] for event in result["events"]] == [
		"submitted", "approved", "activated",
	]

	restarted = DurableRecommendationApprovalService(repository, validator)
	persisted = restarted.get(
		TenantPrincipal(
			"tenant:approval", "reviewer:authenticated",
			frozenset({"recommendations:approval:read"}),
			frozenset({ApprovalRole.REVIEWER.value}),
		),
		"rec-001",
	)
	assert [event["reviewer_ref"] for event in persisted["events"]] == [
		"editor:authenticated", "reviewer:authenticated", "publisher:authenticated",
	]


def test_schema_contracts_are_loadable_and_model_required_fields_are_declared():
	schema_root = ROOT / "recommendations" / "schemas"
	files = list(schema_root.glob("*.schema.json"))
	assert len(files) >= 10
	for path in files:
		schema = json.loads(path.read_text(encoding="utf-8"))
		assert schema["$schema"].endswith("2020-12/schema")
		assert schema["required"]
