import io
import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Thread
from urllib.error import URLError
from urllib.request import urlopen
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.recommendations import (
	ContentCatalogService,
	CopingToolsService,
	PAMHAAPIError,
	PAMHAClient,
	ProfessionalHelpService,
	RankingConfiguration,
	RecommendationFeedbackService,
	RecommendationIntelligenceService,
	RecommendationPolicy,
	RecommendationPrivacyService,
	RecommendationRegistry,
	RecommendationRequest,
	SafetyAction,
	SafetyDirective,
	SQLiteRecommendationRepository,
	SupportGroupsService,
	create_wsgi_app,
)
from pamha_core.recommendations.intelligence import (
	CandidateGenerator,
	ContextFact,
	select_diverse,
)
from pamha_core.recommendations.intelligence.policy import (
	JsonRecommendationPolicyProvider,
)
from pamha_core.recommendations.services import (
	DATA_PURPOSE_FEEDBACK,
	DATA_PURPOSE_PROFESSIONAL_PREPARATION,
)
from pamha_core.safety import PAMHASafetyProvider, SafetyAssessment

ROOT = Path(__file__).parents[1]
TENANT = "tenant-intelligence"
SUBJECT = "subject:intelligence"
CONSENT = "consent:intelligence"
SCOPES = frozenset({
	"recommendations:intelligence:generate", "recommendations:intelligence:read",
	"recommendations:intelligence:history", "recommendations:intelligence:preferences:read",
	"recommendations:intelligence:preferences:write", "recommendations:intelligence:dismiss",
	"recommendations:intelligence:explain", "recommendations:feedback:write",
	"recommendations:privacy:erase",
	"recommendations:content:read", "recommendations:content:write",
	"recommendations:content:review", "recommendations:content:rights:review",
	"recommendations:content:source:verify", "recommendations:coping:read",
	"recommendations:coping:write", "recommendations:professionals:read",
	"recommendations:professionals:write", "recommendations:referrals:write",
	"recommendations:professionals:verification:import", "recommendations:groups:read",
	"recommendations:groups:write", "recommendations:groups:moderate",
})


def _wait_for_recommendation_api(base_url: str, thread: Thread, *, timeout: float = 10.0) -> None:
	deadline = time.monotonic() + timeout
	last_error = "no readiness response"
	while time.monotonic() < deadline:
		if not thread.is_alive():
			pytest.fail("Recommendation test server stopped before becoming ready")
		remaining = deadline - time.monotonic()
		try:
			with urlopen(f"{base_url}/v1/health", timeout=min(0.5, remaining)) as response:
				body = json.loads(response.read())
				if response.status == 200 and body.get("status") == "ok":
					return
				last_error = f"unexpected readiness response: HTTP {response.status}, {body!r}"
		except (OSError, URLError, TimeoutError, json.JSONDecodeError) as error:
			last_error = f"{type(error).__name__}: {error}"
		time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
	pytest.fail(f"Recommendation test server not ready within {timeout:.1f}s: {last_error}")


class Consent:
	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		return (
			tenant_id == TENANT
			and (subject_ref == SUBJECT or subject_ref.startswith(f"{SUBJECT}:"))
			and consent_ref == CONSENT
			and purpose in {
				"pamha.recommendations.personalization",
				DATA_PURPOSE_PROFESSIONAL_PREPARATION, DATA_PURPOSE_FEEDBACK,
			}
		)


class Safety:
	def __init__(self, action=SafetyAction.ALLOW):
		self.action = action
		self.calls = 0

	def evaluate(self, principal, subject_ref, facts):
		self.calls += 1
		return SafetyDirective(
			action=self.action, decision_ref="safety:decision",
			policy_version="safety-policy-v1", checked_at=datetime.now(timezone.utc),
			allowed_pillars=("REC-001",) if self.action == SafetyAction.RESTRICT else (),
			approved_response={"response_ref": "safety-response:opaque"}
			if self.action in {SafetyAction.WITHHOLD, SafetyAction.ESCALATE} else None,
		)


class Verification:
	def status_for(self, tenant_id, professional_ref, jurisdiction):
		now = datetime.now(timezone.utc)
		return {
			"status": "verified", "verification_source": "pamha_verify",
			"checked_at": now.isoformat(),
			"expires_at": (now + timedelta(days=30)).isoformat(),
			"verified_qualifications": ["Verified synthetic qualification"],
			"verified_specialisations": ["stress"],
			"registration_required": True,
			"registration_status": "verified",
			"registration_authority": "Synthetic Authority",
			"registration_ref": "registration:verified",
		}


class BookingAvailability:
	def availability(self, tenant_id, professional_ref):
		now = datetime.now(timezone.utc)
		return ({"slot_ref": "slot:future", "starts_at": (now + timedelta(days=2)).isoformat()},)


class Facilitator:
	def is_eligible(self, tenant_id, facilitator_ref, *, leadership_type):
		return True


class CommunitySafety:
	def status_for(self, tenant_id, group_ref, *, leadership_type):
		now = datetime.now(timezone.utc)
		return {
			"status": "approved", "decision_ref": "community-review:verified",
			"moderation_policy_ref": "moderation-policy:verified",
			"checked_at": now.isoformat(),
			"expires_at": (now + timedelta(days=30)).isoformat(),
		}


def build_system(tmp_path, safety=None):
	repository = SQLiteRecommendationRepository(tmp_path / "intelligence.sqlite")
	consent = Consent()
	registry = RecommendationRegistry.load(ROOT / "recommendations")
	content = ContentCatalogService(repository)
	coping = CopingToolsService(repository, consent)
	professionals = ProfessionalHelpService(
		repository, consent, verification_lookup=Verification(),
		booking_provider=BookingAvailability(),
	)
	groups = SupportGroupsService(repository, consent, Facilitator(), CommunitySafety())
	feedback = RecommendationFeedbackService(repository, consent)
	policy = RecommendationPolicy(
		tenant_id=TENANT,
		enabled_pillars=frozenset({"REC-001", "REC-002", "REC-003", "REC-004"}),
		enabled_categories=frozenset(registry.categories),
		coping_tool_populations=(("breathing", ("adults",)),),
		max_recommendations=10, max_per_pillar=3, repeat_window=10,
		context_max_age_days=30,
	)

	class Policies:
		def for_tenant(self, tenant_id):
			return policy

	service = RecommendationIntelligenceService(
		repository, consent, safety or Safety(),
		CandidateGenerator(registry, content, coping, professionals, groups),
		Policies(),
		RankingConfiguration(
			version="unweighted-v1",
			factors=("need", "interest", "goal", "language", "geography", "format"),
			repeat_exclusion_days=30, high_relevance_threshold=0.75,
		),
		feedback,
	)
	principal = TenantPrincipal(TENANT, "integration:intelligence", SCOPES)
	return service, repository, principal, content, professionals, groups


def add_content(
	service, principal, *, content_id="content:stress", content_format="article",
	category="anxiety_stress", geographic_relevance=(),
):
	suffix = content_id.split(":", 1)[-1]
	record = service.create(principal, TENANT, {
		"content_id": content_id,
		"title": f"Synthetic {suffix} resource",
		"description": "A synthetic educational resource about stress.",
		"category": category, "format": content_format,
		"author_or_organisation": "Synthetic test catalogue",
		"source_ref": f"source:{suffix}", "source_verification_status": "pending",
		"resource_ref": f"resource:{suffix}", "language": "en",
		"age_suitability": ["adults"], "geographic_relevance": list(geographic_relevance),
		"tags": ["stress"],
		"licence": {"name": "synthetic test permission"},
		"permissions": {"commercial_use": True, "platform_delivery": True},
		"editorial_review_status": "approved", "accessibility": {},
	})
	record = service.set_rights(
		principal, TENANT, content_id,
		{"commercial_use": True, "redistribution": False, "platform_delivery": True, "training": False},
		f"rights:{suffix}", datetime.now(timezone.utc).isoformat(), record["record_version"],
	)
	record = service.set_source_verification(
		principal, TENANT, content_id, "verified", f"source-check:{suffix}",
		datetime.now(timezone.utc).isoformat(), record["record_version"],
	)
	record = service.set_status(principal, TENANT, content_id, "approved", record["record_version"])
	service.set_status(principal, TENANT, content_id, "active", record["record_version"])


def add_professional(service, principal):
	service.add_professional(principal, TENANT, {
		"professional_ref": "professional:stress",
		"display_name": "Synthetic verified professional",
		"category": "therapist", "specialisations": ["stress"],
		"qualifications": ["Synthetic fixture qualification"],
		"jurisdiction": "XX", "verification_status": "pending_verification",
		"verification_source": "pending", "verification_checked_at": None,
		"service_modes": ["online"], "languages": ["en"], "services": ["consultation"],
		"directory_status": "active", "supported_populations": ["adults"],
		"location_ref": "XX",
	})


def add_group(service, principal):
	record = service.create_group(principal, TENANT, {
		"group_id": "group:stress", "name": "Synthetic stress support group",
		"description": "Synthetic moderated group listing.",
		"topic": "stress", "category": "anxiety_stress", "format": "online",
		"language": "en", "geographic_coverage": ["XX"],
		"minimum_age": 18, "maximum_age": 65,
		"membership_requirements": ["Accept community rules."],
		"facilitator_ref": "facilitator:checked", "moderation_status": "moderated",
		"leadership_type": "professionally_supervised",
		"availability_status": "available", "accessibility": {"captions": True},
		"safeguarding": {"rules_ref": "rules:group"},
	})
	service.set_group_status(
		principal, TENANT, "group:stress", "active", record["record_version"],
	)


def request(*, focus=("REC-001", "REC-002", "REC-003", "REC-004")):
	now = datetime.now(timezone.utc)
	return RecommendationRequest(
		subject_ref=SUBJECT, consent_ref=CONSENT,
		focus_pillars=focus,
		facts=(
			ContextFact(
				"fact:need", "need", ("stress",), "user", "direct_report",
				"platform:user-input", now, CONSENT,
			),
			ContextFact(
				"fact:age", "age", ("25",), "platform", "direct_report",
				"platform:age", now, CONSENT,
			),
			ContextFact(
				"fact:language", "language", ("en",), "platform", "user_preference",
				"platform:preferences", now, CONSENT,
			),
			ContextFact(
				"fact:geography", "geography", ("XX",), "platform", "user_preference",
				"platform:preferences", now, CONSENT,
			),
		),
	)


def call_api(app, path, method="GET", body=None, query="", token="valid"):
	encoded = json.dumps(body).encode() if body is not None else b""
	statuses = []

	def start_response(status, _headers):
		statuses.append(status)

	environ = {
		"PATH_INFO": path, "QUERY_STRING": query, "REQUEST_METHOD": method,
		"CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(encoded)),
		"HTTP_AUTHORIZATION": f"Bearer {token}",
		"wsgi.input": io.BytesIO(encoded),
	}
	response = json.loads(b"".join(app(environ, start_response)))
	return statuses[0], response


def request_payload(value):
	return {
		"subject_ref": value.subject_ref,
		"consent_ref": value.consent_ref,
		"focus_pillars": list(value.focus_pillars),
		"facts": [{
			"fact_id": fact.fact_id,
			"key": fact.key,
			"values": list(fact.values),
			"source_module": fact.source_module,
			"classification": fact.classification,
			"source_ref": fact.source_ref,
			"observed_at": fact.observed_at.isoformat(),
			"consent_ref": fact.consent_ref,
		} for fact in value.facts],
	}


def test_orchestrator_generates_four_pillar_candidates_and_explanations(tmp_path):
	service, _repository, principal, content, professionals, groups = build_system(tmp_path)
	add_content(content, principal)
	add_professional(professionals, principal)
	add_group(groups, principal)

	result = service.generate(principal, request())

	assert result["status"] == "generated"
	assert {item["recommendation"]["pillar_id"] for item in result["recommendations"]} == {
		"REC-001", "REC-002", "REC-003", "REC-004",
	}
	group_candidate = next(
		item for item in result["recommendations"]
		if item["recommendation"]["pillar_id"] == "REC-004"
	)
	assert group_candidate["recommendation"]["recommendation_type"] == "facilitated_support_group"
	assert group_candidate["recommendation"]["metadata"]["provenance"]["leadership_type"] == "professionally_supervised"
	assert group_candidate["recommendation"]["metadata"]["provenance"]["community_safety_assessment"]["status"] == "approved"
	for item in result["recommendations"]:
		assert item["eligibility"]["eligible"] is True
		assert item["explanation"]["why"]
		assert item["explanation"]["contextual_confidence"]["status"] == "not_calibrated"
		assert "stress" not in str(item["explanation"]["context_basis"])
		assert item["recommendation"]["relevance_score"] is None
		assert 0 <= item["ranking"]["factor_match_score"] <= 1
		assert item["ranking"]["method"] == "unweighted_factor_match_ratio_v1"
		assert item["ranking"]["ordering_method"] == "reported_need_goal_match_then_factor_match_v1"
		assert 0 <= item["ranking"]["reported_support_match_score"] <= 1
		assert item["ranking"]["calibrated"] is False
		assert item["ranking"]["configuration_version"] == service.ranking_configuration.version
	assert result["safety_directive"]["action"] == SafetyAction.ALLOW


def test_ranking_prioritizes_directly_reported_support_and_keeps_that_order_across_pillars(tmp_path):
	service, _repository, principal, content, _professionals, _groups = build_system(tmp_path)
	add_content(content, principal)
	recommendation_request = request(focus=("REC-001",))
	policy = service._policy(TENANT)
	preferences = service._preferences_data(TENANT, SUBJECT)
	context = service.context_aggregator.aggregate(
		principal, recommendation_request, preferences, policy,
	)
	candidate = service.candidate_generator.generate(
		principal, context, preferences, policy,
	).candidates[0]
	reported_need_match = replace(
		candidate, resource_ref="resource:reported-need",
	)
	generic_match = replace(
		candidate,
		recommendation=replace(candidate.recommendation, pillar_id="REC-004"),
		resource_ref="resource:generic",
		match_terms=frozenset({"unrelated"}),
	)

	ranked = service.ranker.rank(
		(generic_match, reported_need_match), context,
		recommendation_request.focus_pillars,
	)
	selected = select_diverse(ranked, limit=2, max_per_pillar=1)

	assert ranked[0].candidate.resource_ref == "resource:reported-need"
	assert ranked[0].reported_support_match_score == 1.0
	assert ranked[0].matched_reported_support_factors == ("need",)
	assert ranked[1].reported_support_match_score == 0.0
	assert [item.candidate.resource_ref for item in selected] == [
		"resource:reported-need", "resource:generic",
	]
	assert selected[1].candidate.recommendation.pillar_id == "REC-004"

	context_without_reported_support = replace(
		context,
		facts=tuple(fact for fact in context.facts if fact.key not in {"need", "goal"}),
	)
	unscored = service.ranker.rank(
		(candidate,), context_without_reported_support,
		recommendation_request.focus_pillars,
	)
	assert unscored[0].reported_support_match_score is None


def test_offline_evaluation_can_run_against_real_engine_pipeline(tmp_path):
	from pamha_core.recommendations.evaluation import (
		load_evaluation_dataset,
		run_offline_evaluation,
	)

	service, _repository, principal, content, professionals, groups = build_system(tmp_path)
	add_content(content, principal)
	add_professional(professionals, principal)
	add_group(groups, principal)

	class EscalationRouter:
		def route(self, _principal, _subject_ref, *, request_id, decision_ref):
			assert request_id == decision_ref
			return "handoff:evaluation-fixture"

	service.escalation_router = EscalationRouter()

	def evaluate(case):
		service.safety_provider.action = case["expected_safety_action"]
		focus = tuple(case.get("target_pillars") or ("REC-001",))
		return service.generate(principal, request(focus=focus))

	dataset = load_evaluation_dataset(
		ROOT / "recommendations" / "evaluation" / "datasets" / "synthetic-v1.json",
	)
	result = run_offline_evaluation(
		dataset, evaluate, engine_version="local-engine-v1",
		ranking_configuration_version="unweighted-v1",
	)

	assert result.case_count == 6
	assert result.pass_count == 6
	assert result.safety_contract_pass_count == 6


def test_peer_led_and_professionally_supervised_groups_have_distinct_taxonomy():
	assert CandidateGenerator._group_taxonomy({"leadership_type": "peer_led"}) == (
		"groups_peer_community", "peer_community", "subcat_peer_community",
	)
	assert CandidateGenerator._group_taxonomy({"leadership_type": "professionally_supervised"}) == (
		"groups_facilitated", "facilitated_support_group", "subcat_facilitated_support_group",
	)


def test_wellness_activity_types_each_map_to_eligible_candidates(tmp_path):
	service, _repository, principal, _content, _professionals, _groups = build_system(tmp_path)
	tools = (
		"journaling", "gratitude", "breathing", "habit_tracking", "mindfulness",
		"meditation", "guided_relaxation", "sleep_hygiene", "stress_management",
		"self_reflection", "physical_wellness",
	)
	available = set(service.candidate_generator.coping.available_tools(principal, TENANT))
	for tool in set(tools).difference(available):
		service.candidate_generator.coping.register_tool(principal, TENANT, tool)
	policy = replace(
		service._policy(TENANT),
		coping_tool_populations=tuple((tool, ("adults",)) for tool in tools),
	)
	preferences = service._preferences_data(TENANT, SUBJECT)
	context = service.context_aggregator.aggregate(principal, request(), preferences, policy)
	candidates, skip_reason = service.candidate_generator._coping_candidates(
		principal, context, policy,
	)

	assert skip_reason is None
	assert {item.provenance["tool_type"] for item in candidates} == set(tools)
	assert all(item.recommendation.category_id in policy.enabled_categories for item in candidates)


def test_content_formats_keep_expert_lived_experience_and_coping_types_distinct(tmp_path):
	service, _repository, principal, content, _professionals, _groups = build_system(tmp_path)
	fixtures = {
		"expert_discussion": ("mental_health_education", "expert_resource"),
		"lived_experience_story": ("psychology_emotional_wellbeing", "motivational_resource"),
		"coping_strategy": ("coping_strategies", "psychoeducation_resource"),
		"emotional_wellbeing_resource": ("psychology_emotional_wellbeing", "psychoeducation_resource"),
	}
	for index, (content_format, (category, _expected_type)) in enumerate(fixtures.items()):
		add_content(
			content, principal, content_id=f"content:format-{index}",
			content_format=content_format, category=category,
		)
	policy = service._policy(TENANT)
	preferences = service._preferences_data(TENANT, SUBJECT)
	context = service.context_aggregator.aggregate(
		principal, request(focus=("REC-001",)), preferences, policy,
	)
	candidates = service.candidate_generator._content_candidates(principal, context)
	by_format = {
		item.provenance["catalog_item_ref"].split("format-", 1)[1]: item.recommendation.recommendation_type
		for item in candidates
	}
	assert [by_format[str(index)] for index in range(len(fixtures))] == [
		expected_type for _, expected_type in fixtures.values()
	]


def test_user_can_disable_a_specific_recommendation_category(tmp_path):
	service, _repository, principal, content, _professionals, _groups = build_system(tmp_path)
	add_content(content, principal)
	service.save_preferences(
		principal, SUBJECT, CONSENT,
		{"disabled_categories": ["content_education"]},
	)
	result = service.generate(principal, request(focus=("REC-001",)))
	assert result["recommendations"] == []


def test_jurisdiction_scoped_candidates_are_withheld_when_location_is_unknown(tmp_path):
	service, _repository, principal, content, professionals, groups = build_system(tmp_path)
	add_content(content, principal, geographic_relevance=("XX",))
	add_professional(professionals, principal)
	add_group(groups, principal)
	base = request()
	request_without_geography = RecommendationRequest(
		subject_ref=base.subject_ref, consent_ref=base.consent_ref,
		focus_pillars=base.focus_pillars,
		facts=tuple(fact for fact in base.facts if fact.key != "geography"),
	)
	result = service.generate(principal, request_without_geography)
	assert {item["recommendation"]["pillar_id"] for item in result["recommendations"]} <= {"REC-002"}


def test_safety_withhold_and_missing_safety_fail_closed(tmp_path):
	withholding, _repository, principal, content, _, _ = build_system(
		tmp_path, safety=Safety(SafetyAction.WITHHOLD),
	)
	add_content(content, principal)
	result = withholding.generate(principal, request())
	assert result["status"] == "safety_withheld"
	assert result["recommendations"] == []
	assert "human_contacted" not in result

	services = build_system(tmp_path / "without-safety")
	service = services[0]
	service.safety_provider = None
	with pytest.raises(RuntimeError, match="PAMHA-Safety"):
		service.generate(principal, request())
	api = create_wsgi_app(
		services[3], service.candidate_generator.coping,
		services[4], services[5], service.feedback_service,
		lambda token: principal if token == "integration-token" else None,
		intelligence=service,
	)
	status, body = call_api(
		api, "/v1/recommendations/generate", "POST",
		{"request": request_payload(request())},
		token="integration-token",
	)
	assert status.startswith("503")
	assert body["error"] == "provider_unavailable"


def test_safety_escalation_requires_and_records_handoff_dispatch(tmp_path):
	service, repository, principal, _, _, _ = build_system(
		tmp_path, safety=Safety(SafetyAction.ESCALATE),
	)
	with pytest.raises(RuntimeError, match="human escalation router is required"):
		service.generate(principal, request())

	class EscalationRouter:
		def __init__(self):
			self.calls = []

		def route(self, routed_principal, subject_ref, *, request_id, decision_ref):
			self.calls.append((routed_principal, subject_ref, request_id, decision_ref))
			return "handoff:opaque-receipt"

	router = EscalationRouter()
	service.escalation_router = router
	result = service.generate(principal, request())

	assert result["status"] == "safety_escalation_dispatched"
	assert result["recommendations"] == []
	assert result["dispatch_ref"] == "handoff:opaque-receipt"
	assert result["human_acknowledged"] is None
	assert router.calls[0][0] == principal
	assert router.calls[0][1] == SUBJECT
	assert router.calls[0][2] == router.calls[0][3]
	decision = repository.get(
		TENANT, "recommendation_decision", result["decision_id"], owner_ref=SUBJECT,
	)
	assert decision["dispatch_ref"] == "handoff:opaque-receipt"


def test_pamha_safety_provider_withholds_missing_assessment_before_recommendation(tmp_path):
	class Assessments:
		current = None

		def current_for(self, tenant_id, subject_ref):
			assert tenant_id == TENANT
			assert subject_ref == SUBJECT
			return self.current

	store = Assessments()
	service, _repository, principal, content, _, _ = build_system(tmp_path)
	service.safety_provider = PAMHASafetyProvider(store)
	add_content(content, principal)

	result = service.generate(principal, request())

	assert result["status"] == "safety_withheld"
	assert result["recommendations"] == []

	now = datetime.now(timezone.utc)
	store.current = SafetyAssessment(
		tenant_id=TENANT,
		subject_ref=SUBJECT,
		decision_ref="safety:current",
		policy_version="reviewed-safety-policy-v1",
		action=SafetyAction.ALLOW,
		checked_at=now,
		expires_at=now + timedelta(minutes=2),
	)
	allowed = service.generate(principal, request())

	assert allowed["status"] == "generated"
	assert allowed["recommendations"]


def test_preferences_consent_and_feedback_control_repetition(tmp_path):
	service, repository, principal, content, professionals, groups = build_system(tmp_path)
	add_content(content, principal)
	add_professional(professionals, principal)
	add_group(groups, principal)
	generated = service.generate(principal, request(focus=("REC-001",)))
	recommendation_id = generated["recommendations"][0]["recommendation"]["recommendation_id"]
	service.feedback(principal, SUBJECT, CONSENT, {"recommendation_id": recommendation_id}, dismissed=True)
	again = service.generate(principal, request(focus=("REC-001",)))
	assert all(
		item["resource_ref"] != "resource:stress"
		for item in again["recommendations"]
	)

	saved = service.save_preferences(
		principal, SUBJECT, CONSENT,
		{"personalization_enabled": False, "disabled_pillars": ["REC-001"]},
	)
	assert saved["record_version"] == 1
	with pytest.raises(PermissionError, match="consent"):
		service.preferences(principal, SUBJECT, "revoked")
	assert service.reset_history(principal, SUBJECT, CONSENT)["deleted_records"] >= 1
	assert repository.list(TENANT, "recommendation", owner_ref=SUBJECT) == ()


def test_refresh_excludes_previously_shown_resources_when_personalization_is_disabled(tmp_path):
	service, _repository, principal, content, _, _ = build_system(tmp_path)
	add_content(content, principal)
	generated = service.generate(principal, request(focus=("REC-001",)))
	assert generated["recommendations"]

	service.save_preferences(
		principal, SUBJECT, CONSENT,
		{"personalization_enabled": False},
	)
	ordinary = service.generate(principal, request(focus=("REC-001",)))
	refreshed = service.refresh(principal, request(focus=("REC-001",)))

	assert ordinary["recommendations"]
	assert refreshed["refresh"] is True
	assert refreshed["recommendations"] == []


def test_reset_history_deletes_all_records_beyond_repository_page_size(tmp_path):
	service, repository, principal, _, _, _ = build_system(tmp_path)
	for index in range(501):
		recommendation_id = f"recommendation:bulk-{index}"
		repository.create(
			TENANT, "recommendation", recommendation_id, SUBJECT,
			{"recommendation": {"recommendation_id": recommendation_id}},
			actor_ref=principal.subject,
		)

	result = service.reset_history(principal, SUBJECT, CONSENT)

	assert result["deleted_records"] == 501
	assert repository.list(TENANT, "recommendation", owner_ref=SUBJECT) == ()


def test_missing_age_withholds_age_scoped_resources_and_stale_facts_are_rejected(tmp_path):
	service, _repository, principal, content, _, _ = build_system(tmp_path)
	add_content(content, principal)
	base = request(focus=("REC-001", "REC-002", "REC-003", "REC-004"))
	no_age = RecommendationRequest(
		subject_ref=SUBJECT, consent_ref=CONSENT,
		focus_pillars=base.focus_pillars,
		facts=tuple(fact for fact in base.facts if fact.key != "age"),
	)
	result = service.generate(principal, no_age)
	assert result["recommendations"] == []

	stale = ContextFact(
		"fact:old", "need", ("stress",), "user", "direct_report",
		"platform:user-input", datetime.now(timezone.utc) - timedelta(days=60), CONSENT,
	)
	stale_result = service.generate(principal, RecommendationRequest(
		subject_ref=SUBJECT, consent_ref=CONSENT, facts=(stale,),
	))
	assert stale_result["rejected_stale_or_unconsented_fact_count"] == 1
	assert stale_result["recommendations"] == []


def test_json_policy_and_ranking_configuration_are_loadable():
	provider = JsonRecommendationPolicyProvider(
		ROOT / "recommendations" / "intelligence" / "config" / "platform-policies.example.json",
	)
	assert provider.for_tenant("platform-a").tenant_id == "platform-a"
	from pamha_core.recommendations.intelligence import load_ranking_configuration
	configuration = load_ranking_configuration(
		ROOT / "recommendations" / "intelligence" / "config" / "default-ranking.json",
	)
	assert configuration.version == "unweighted-v1"


def test_intelligence_wsgi_routes_end_to_end_and_preserve_pillar_routes(tmp_path):
	service, _repository, principal, content, professionals, groups = build_system(tmp_path)
	add_content(content, principal)
	app = create_wsgi_app(
		content, service.candidate_generator.coping, professionals, groups,
		service.feedback_service,
		lambda token: principal if token == "valid" else None,
		intelligence=service,
	)
	base = "/v1/recommendations"
	body = {"request": request_payload(request())}

	status, generated = call_api(app, f"{base}/generate", "POST", body)
	assert status.startswith("200")
	assert generated["recommendations"]
	recommendation_id = generated["recommendations"][0]["recommendation"]["recommendation_id"]

	status, record = call_api(
		app, f"{base}/{recommendation_id}", query=f"subject_ref={SUBJECT}",
	)
	assert status.startswith("200")
	assert record["recommendation"]["recommendation_id"] == recommendation_id

	status, explanation = call_api(
		app, f"{base}/{recommendation_id}/explain", query=f"subject_ref={SUBJECT}",
	)
	assert status.startswith("200")
	assert explanation["recommendation_id"] == recommendation_id

	status, history = call_api(
		app, f"{base}/history", query=f"subject_ref={SUBJECT}",
	)
	assert status.startswith("200")
	assert len(history["items"]) == len(generated["recommendations"])

	status, preferences = call_api(
		app, f"{base}/preferences", query=f"subject_ref={SUBJECT}&consent_ref={CONSENT}",
	)
	assert status.startswith("200")
	assert preferences["record_version"] is None
	status, preferences = call_api(app, f"{base}/preferences", "POST", {
		"subject_ref": SUBJECT, "consent_ref": CONSENT,
		"preferences": {"disabled_pillars": ["REC-001"]},
	})
	assert status.startswith("200")
	assert preferences["record_version"] == 1

	status, _refresh = call_api(app, f"{base}/refresh", "POST", body)
	assert status.startswith("200")
	status, status_body = call_api(app, f"{base}/status")
	assert status.startswith("200")
	assert status_body["safety_adapter_configured"] is True

	status, content_body = call_api(app, f"{base}/content", query="q=Stress")
	assert status.startswith("200")
	assert isinstance(content_body["items"], list)

	status, dismissed = call_api(app, f"{base}/dismiss", "POST", {
		"subject_ref": SUBJECT, "consent_ref": CONSENT,
		"recommendation_id": recommendation_id,
	})
	assert status.startswith("201")
	assert dismissed["feedback_id"]

	status, reset = call_api(app, f"{base}/history/reset", "POST", {
		"subject_ref": SUBJECT, "consent_ref": CONSENT,
	})
	assert status.startswith("200")
	assert reset["deleted_records"] > 0


def test_python_sdk_runs_through_http_to_real_four_pillar_engine(tmp_path):
	service, _repository, principal, content, professionals, groups = build_system(tmp_path)
	add_content(content, principal)
	add_professional(professionals, principal)
	add_group(groups, principal)
	app = create_wsgi_app(
		content, service.candidate_generator.coping, professionals, groups,
		service.feedback_service,
		lambda token: principal if token == "integration-token" else None,
		privacy=RecommendationPrivacyService(_repository),
		intelligence=service,
	)

	class QuietHandler(WSGIRequestHandler):
		def log_message(self, _format, *_args):
			pass

	server: WSGIServer = make_server("127.0.0.1", 0, app, handler_class=QuietHandler)
	thread = Thread(target=server.serve_forever, daemon=True)
	thread.start()
	try:
		client = PAMHAClient(
			f"http://127.0.0.1:{server.server_port}", "integration-token",
			allow_insecure_http=True,
		)
		revoked_request = request_payload(request())
		revoked_request["consent_ref"] = "consent:revoked"
		for fact in revoked_request["facts"]:
			fact["consent_ref"] = "consent:revoked"
		with pytest.raises(PAMHAAPIError) as revoked_consent:
			client.generate(revoked_request)
		assert revoked_consent.value.status_code == 403
		generated = client.generate(request_payload(request()))
		pillars = {
			item["recommendation"]["pillar_id"]
			for item in generated["recommendations"]
		}
		assert pillars == {"REC-001", "REC-002", "REC-003", "REC-004"}

		recommendation_id = generated["recommendations"][0]["recommendation"]["recommendation_id"]
		assert client.get_recommendation(recommendation_id, SUBJECT)["recommendation"]
		assert client.explanation(recommendation_id, SUBJECT)["explanation"]
		assert len(client.history(SUBJECT)["items"]) == 4
		assert client.preferences(SUBJECT, CONSENT)["preferences"]
		assert client.update_preferences(
			SUBJECT, CONSENT, {"disabled_pillars": ["REC-003"]},
		)["record_version"] == 1
		assert client.dismiss(recommendation_id, SUBJECT, CONSENT)["feedback_id"]
		assert client.feedback(
			recommendation_id, SUBJECT, CONSENT,
			{
				"feedback_type": "helpful",
				"engagement_status": "completed",
				"user_reported_usefulness": True,
				"user_reported_experience": "positive",
			},
		)["feedback_id"]
		assert client.save(recommendation_id, SUBJECT, CONSENT)["feedback_id"]
		assert client.activity(
			recommendation_id, SUBJECT, CONSENT, "completed",
		)["feedback_id"]
		assert client.status()["safety_adapter_configured"] is True
		assert client.reset_history(SUBJECT, CONSENT)["deleted_records"] > 0
		assert client.erase_subject(SUBJECT)["deleted_records"] > 0
	finally:
		server.shutdown()
		thread.join(timeout=2)
		server.server_close()


def test_generic_wellness_and_peptok_examples_call_live_test_api(tmp_path):
	service, _repository, principal, content, professionals, groups = build_system(tmp_path)
	add_content(content, principal)
	app = create_wsgi_app(
		content, service.candidate_generator.coping, professionals, groups,
		service.feedback_service,
		lambda token: principal if token == "integration-token" else None,
		intelligence=service,
	)

	class QuietHandler(WSGIRequestHandler):
		def log_message(self, _format, *_args):
			pass

	server: WSGIServer = make_server("127.0.0.1", 0, app, handler_class=QuietHandler)
	thread = Thread(target=server.serve_forever, daemon=True)
	thread.start()
	try:
		root = ROOT
		base_url = f"http://127.0.0.1:{server.server_port}"
		_wait_for_recommendation_api(base_url, thread)
		environment = os.environ.copy()
		existing_pythonpath = environment.get("PYTHONPATH", "")
		environment["PYTHONPATH"] = os.pathsep.join(filter(None, [
			str(root / "src"), existing_pythonpath,
		]))
		environment.update({
			"PAMHA_BASE_URL": f"http://127.0.0.1:{server.server_port}",
			"PAMHA_API_TOKEN": "integration-token",
			"PAMHA_ALLOW_INSECURE_HTTP": "1",
			"PAMHA_SUBJECT_REF": SUBJECT,
			"PAMHA_CONSENT_REF": CONSENT,
			"PAMHA_USER_REPORTED_NEEDS": "stress",
			"PAMHA_AGE": "25",
			"PAMHA_FOCUS_PILLARS": "REC-001,REC-002",
		})
		for example_index, example in enumerate((
			"generic_platform.py", "wellness_platform.py", "peptok_reference.py",
		)):
			environment["PAMHA_SUBJECT_REF"] = f"{SUBJECT}:{example_index}"
			timeout = 60
			try:
				result = subprocess.run(
					[sys.executable, str(root / "examples" / "recommendations" / example)],
					cwd=root, env=environment, capture_output=True, text=True, timeout=timeout,
					check=False,
				)
			except subprocess.TimeoutExpired as error:
				pytest.fail(
					f"{example} timed out after {timeout}s; "
					f"stdout={error.stdout!r}; stderr={error.stderr!r}",
				)
			assert result.returncode == 0, (
				f"{example} exited {result.returncode}; "
				f"stdout={result.stdout!r}; stderr={result.stderr!r}"
			)
			try:
				response = json.loads(result.stdout)
			except json.JSONDecodeError as error:
				pytest.fail(
					f"{example} emitted invalid JSON ({error}); "
					f"stdout={result.stdout!r}; stderr={result.stderr!r}",
				)
			assert response["status"] == "generated", (example, response)
			assert response["recommendations"], (example, response)
			assert {
				item["recommendation"]["pillar_id"] for item in response["recommendations"]
			}.issubset({"REC-001", "REC-002"})
	finally:
		server.shutdown()
		thread.join(timeout=2)
		server.server_close()


def test_two_authenticated_sdk_tenants_have_isolated_config_users_and_records(tmp_path):
	tenant_ids = ("tenant-one", "tenant-two")

	class MultiTenantConsent:
		def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
			return (
				tenant_id in tenant_ids
				and subject_ref.startswith(f"user:{tenant_id}:")
				and consent_ref == f"consent:{tenant_id}"
			)

	repository = SQLiteRecommendationRepository(tmp_path / "multi-tenant.sqlite")
	consent = MultiTenantConsent()
	registry = RecommendationRegistry.load(ROOT / "recommendations")
	content = ContentCatalogService(repository)
	coping = CopingToolsService(repository, consent)
	professionals = ProfessionalHelpService(
		repository, consent, verification_lookup=Verification(),
	)
	groups = SupportGroupsService(repository, consent, Facilitator())
	feedback = RecommendationFeedbackService(repository, consent)
	policies = {
		tenant_id: RecommendationPolicy(
			tenant_id=tenant_id,
			enabled_pillars=frozenset({"REC-001", "REC-002"})
			if tenant_id == "tenant-one" else frozenset({"REC-001"}),
			enabled_categories=frozenset(registry.categories),
			coping_tool_populations=(("breathing", ("adults",)),),
		)
		for tenant_id in tenant_ids
	}

	class Policies:
		def for_tenant(self, tenant_id):
			return policies[tenant_id]

	principals = {
		tenant_id: TenantPrincipal(tenant_id, f"integration:{tenant_id}", SCOPES)
		for tenant_id in tenant_ids
	}
	service = RecommendationIntelligenceService(
		repository, consent, Safety(),
		CandidateGenerator(registry, content, coping, professionals, groups),
		Policies(),
		RankingConfiguration(
			version="multi-tenant-v1",
			factors=("need", "interest", "goal", "language", "geography", "format"),
		),
		feedback,
	)

	for tenant_id in tenant_ids:
		principal = principals[tenant_id]
		record = content.create(principal, tenant_id, {
			"content_id": f"content:{tenant_id}",
			"title": f"Platform {tenant_id} education",
			"description": "Tenant-scoped synthetic test catalogue record.",
			"category": "mental_health_education", "format": "article",
			"author_or_organisation": "Synthetic integration test",
			"source_ref": f"source:{tenant_id}", "source_verification_status": "pending",
			"resource_ref": f"resource:{tenant_id}", "language": "en",
			"age_suitability": ["adults"], "tags": ["stress"],
			"licence": {"name": "synthetic test permission"},
			"permissions": {"commercial_use": True, "platform_delivery": True},
			"editorial_review_status": "approved", "accessibility": {},
		})
		record = content.set_rights(
			principal, tenant_id, f"content:{tenant_id}",
			{"commercial_use": True, "redistribution": False, "platform_delivery": True, "training": False},
			f"rights:{tenant_id}", datetime.now(timezone.utc).isoformat(),
			record["record_version"],
		)
		record = content.set_source_verification(
			principal, tenant_id, f"content:{tenant_id}", "verified",
			f"source-check:{tenant_id}", datetime.now(timezone.utc).isoformat(),
			record["record_version"],
		)
		record = content.set_status(
			principal, tenant_id, f"content:{tenant_id}", "approved",
			record["record_version"],
		)
		content.set_status(
			principal, tenant_id, f"content:{tenant_id}", "active",
			record["record_version"],
		)

	app = create_wsgi_app(
		content, coping, professionals, groups, feedback,
		lambda token: principals.get(token.removeprefix("token:")),
		intelligence=service,
	)

	class QuietHandler(WSGIRequestHandler):
		def log_message(self, _format, *_args):
			pass

	server: WSGIServer = make_server("127.0.0.1", 0, app, handler_class=QuietHandler)
	thread = Thread(target=server.serve_forever, daemon=True)
	thread.start()
	try:
		clients = {
			tenant_id: PAMHAClient(
				f"http://127.0.0.1:{server.server_port}", f"token:{tenant_id}",
				allow_insecure_http=True,
			)
			for tenant_id in tenant_ids
		}
		results = {}
		for tenant_id, client in clients.items():
			subject_ref = f"user:{tenant_id}:opaque"
			consent_ref = f"consent:{tenant_id}"
			facts = (
				ContextFact(
					f"fact:{tenant_id}:need", "need", ("stress",), "user",
					"direct_report", f"platform:{tenant_id}:user-input",
					datetime.now(timezone.utc), consent_ref,
				),
				ContextFact(
					f"fact:{tenant_id}:age", "age", ("25",), "platform",
					"direct_report", f"platform:{tenant_id}:age",
					datetime.now(timezone.utc), consent_ref,
				),
			)
			generated = client.generate(request_payload(RecommendationRequest(
				subject_ref=subject_ref, consent_ref=consent_ref,
				focus_pillars=("REC-001",), facts=facts,
			)))
			assert len(generated["recommendations"]) == 1
			results[tenant_id] = (
				client, subject_ref, consent_ref,
				generated["recommendations"][0],
			)

		client_one, user_one, consent_one, recommendation_one = results["tenant-one"]
		client_two, user_two, consent_two, recommendation_two = results["tenant-two"]
		assert recommendation_one["resource_ref"] == "resource:tenant-one"
		assert recommendation_two["resource_ref"] == "resource:tenant-two"
		assert client_one.status()["enabled_pillars"] != client_two.status()["enabled_pillars"]
		client_one.update_preferences(
			user_one, consent_one, {"disabled_pillars": ["REC-001"]},
		)
		assert client_one.preferences(user_one, consent_one)["preferences"]["disabled_pillars"] == ["REC-001"]
		assert client_two.preferences(user_two, consent_two)["preferences"]["disabled_pillars"] == []

		with pytest.raises(PAMHAAPIError) as cross_tenant:
			client_two.get_recommendation(
				recommendation_one["recommendation"]["recommendation_id"], user_two,
			)
		assert cross_tenant.value.status_code == 404
		assert client_one.history(user_one)["items"][0]["resource_ref"] == "resource:tenant-one"
		assert client_two.history(user_two)["items"][0]["resource_ref"] == "resource:tenant-two"
	finally:
		server.shutdown()
		thread.join(timeout=2)
		server.server_close()
