import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.recommendations import (
	ContentCatalogService,
	CopingToolsService,
	ProfessionalHelpService,
	RankingConfiguration,
	RecommendationFeedbackService,
	RecommendationIntelligenceService,
	RecommendationPolicy,
	RecommendationRegistry,
	RecommendationRequest,
	SafetyAction,
	SafetyDirective,
	SQLiteRecommendationRepository,
	SupportGroupsService,
	create_wsgi_app,
)
from pamha_core.recommendations.intelligence import CandidateGenerator, ContextFact
from pamha_core.recommendations.intelligence.policy import (
	JsonRecommendationPolicyProvider,
)
from pamha_core.recommendations.services import (
	DATA_PURPOSE_FEEDBACK,
	DATA_PURPOSE_PROFESSIONAL_PREPARATION,
)

ROOT = Path(__file__).parents[1]
TENANT = "tenant-intelligence"
SUBJECT = "subject:intelligence"
CONSENT = "consent:intelligence"
SCOPES = frozenset({
	"recommendations:intelligence:generate", "recommendations:intelligence:read",
	"recommendations:intelligence:history", "recommendations:intelligence:preferences:read",
	"recommendations:intelligence:preferences:write", "recommendations:intelligence:dismiss",
	"recommendations:intelligence:explain", "recommendations:feedback:write",
	"recommendations:content:read", "recommendations:content:write",
	"recommendations:content:review", "recommendations:content:rights:review",
	"recommendations:content:source:verify", "recommendations:coping:read",
	"recommendations:coping:write", "recommendations:professionals:read",
	"recommendations:professionals:write", "recommendations:referrals:write",
	"recommendations:professionals:verification:import", "recommendations:groups:read",
	"recommendations:groups:write", "recommendations:groups:moderate",
})


class Consent:
	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		return (
			tenant_id == TENANT and subject_ref == SUBJECT and consent_ref == CONSENT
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
		}


class Facilitator:
	def is_eligible(self, tenant_id, facilitator_ref):
		return True


def build_system(tmp_path, safety=None):
	repository = SQLiteRecommendationRepository(tmp_path / "intelligence.sqlite")
	consent = Consent()
	registry = RecommendationRegistry.load(ROOT / "recommendations")
	content = ContentCatalogService(repository)
	coping = CopingToolsService(repository, consent)
	professionals = ProfessionalHelpService(
		repository, consent, verification_lookup=Verification(),
	)
	groups = SupportGroupsService(repository, consent, Facilitator())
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


def add_content(service, principal):
	record = service.create(principal, TENANT, {
		"content_id": "content:stress",
		"title": "Stress education",
		"description": "A synthetic educational resource about stress.",
		"category": "anxiety_stress", "format": "article",
		"author_or_organisation": "Synthetic test catalogue",
		"source_ref": "source:stress", "source_verification_status": "pending",
		"resource_ref": "resource:stress", "language": "en",
		"age_suitability": ["adults"], "tags": ["stress"],
		"licence": {"name": "synthetic test permission"},
		"permissions": {"commercial_use": True, "platform_delivery": True},
		"editorial_review_status": "approved", "accessibility": {},
	})
	record = service.set_rights(
		principal, TENANT, "content:stress",
		{"commercial_use": True, "redistribution": False, "platform_delivery": True, "training": False},
		"rights:stress", datetime.now(timezone.utc).isoformat(), record["record_version"],
	)
	record = service.set_source_verification(
		principal, TENANT, "content:stress", "verified", "source-check:stress",
		datetime.now(timezone.utc).isoformat(), record["record_version"],
	)
	record = service.set_status(principal, TENANT, "content:stress", "approved", record["record_version"])
	service.set_status(principal, TENANT, "content:stress", "active", record["record_version"])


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


def call_api(app, path, method="GET", body=None, query=""):
	encoded = json.dumps(body).encode() if body is not None else b""
	statuses = []

	def start_response(status, _headers):
		statuses.append(status)

	environ = {
		"PATH_INFO": path, "QUERY_STRING": query, "REQUEST_METHOD": method,
		"CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(encoded)),
		"HTTP_AUTHORIZATION": "Bearer valid",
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
	for item in result["recommendations"]:
		assert item["eligibility"]["eligible"] is True
		assert item["explanation"]["why"]
		assert item["explanation"]["contextual_confidence"]["status"] == "not_calibrated"
		assert "stress" not in str(item["explanation"]["context_basis"])
		assert item["recommendation"]["relevance_score"] is not None
	assert result["safety_directive"]["action"] == SafetyAction.ALLOW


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
