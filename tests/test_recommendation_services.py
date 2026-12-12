import json
from datetime import datetime, timedelta, timezone

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.recommendations import (
	ContentCatalogService,
	CopingToolsService,
	ProfessionalHelpService,
	SQLiteRecommendationRepository,
	SupportGroupsService,
	SupportResourceDirectory,
)
from pamha_core.recommendations.services import (
	DATA_PURPOSE_COPING,
	DATA_PURPOSE_FEEDBACK,
	DATA_PURPOSE_GRATITUDE,
	DATA_PURPOSE_GROUP_MEMBERSHIP,
	DATA_PURPOSE_JOURNAL,
	DATA_PURPOSE_PROFESSIONAL_PREPARATION,
	DATA_PURPOSE_PROFESSIONAL_SHARE,
	DATA_PURPOSE_REFERRAL,
)

TENANT = "tenant-test"
SUBJECT = "subject:opaque"
CONSENT = "consent:synthetic"
NOW = datetime.now(timezone.utc)
ALL_SCOPES = frozenset({
	"recommendations:content:read", "recommendations:content:write",
	"recommendations:content:review", "recommendations:content:rights:review",
	"recommendations:content:source:verify", "recommendations:coping:read",
	"recommendations:coping:write", "recommendations:professionals:read",
	"recommendations:professionals:write", "recommendations:referrals:write",
	"recommendations:professionals:verification:import",
	"recommendations:groups:read", "recommendations:groups:write",
	"recommendations:groups:moderate", "recommendations:feedback:write",
	"recommendations:privacy:erase", "recommendations:audit:read",
})


class Consent:
	def __init__(self, purposes=None):
		self.purposes = set(purposes or {
			DATA_PURPOSE_COPING, DATA_PURPOSE_FEEDBACK, DATA_PURPOSE_GROUP_MEMBERSHIP,
			DATA_PURPOSE_GRATITUDE, DATA_PURPOSE_JOURNAL,
			DATA_PURPOSE_PROFESSIONAL_PREPARATION, DATA_PURPOSE_PROFESSIONAL_SHARE,
			DATA_PURPOSE_REFERRAL,
		})

	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		return (
			tenant_id == TENANT and subject_ref and consent_ref == CONSENT
			and purpose in self.purposes
		)


class VerificationLookup:
	def __init__(self, status="verified", expiry=None):
		self.status = status
		self.expiry = expiry or (NOW + timedelta(days=30))

	def status_for(self, tenant_id, professional_ref, jurisdiction):
		return {
			"status": self.status,
			"verification_source": "pamha_verify",
			"checked_at": NOW.isoformat(),
			"expires_at": self.expiry.isoformat(),
			"verified_qualifications": ["Verified synthetic qualification"],
			"verified_specialisations": ["anxiety"],
			"registration_required": True,
			"registration_status": "verified",
			"registration_authority": "Synthetic Authority",
			"registration_ref": "registration:verified",
		}


class BookingAvailability:
	def availability(self, tenant_id, professional_ref):
		return ({
			"slot_ref": "slot:future",
			"starts_at": (NOW + timedelta(days=2)).isoformat(),
		},)


class StaleBookingAvailability:
	def availability(self, tenant_id, professional_ref):
		return ({
			"slot_ref": "slot:stale",
			"starts_at": (NOW - timedelta(days=1)).isoformat(),
		},)


class UnregisteredVerification(VerificationLookup):
	def status_for(self, tenant_id, professional_ref, jurisdiction):
		result = super().status_for(tenant_id, professional_ref, jurisdiction)
		result["registration_status"] = "pending"
		return result


class FacilitatorCheck:
	def is_eligible(self, tenant_id, facilitator_ref, *, leadership_type):
		return facilitator_ref == "facilitator:verified"


class CommunitySafetyReview:
	def status_for(self, tenant_id, group_ref, *, leadership_type):
		return {
			"status": "approved", "decision_ref": "community-review:verified",
			"moderation_policy_ref": "moderation-policy:verified",
			"checked_at": NOW.isoformat(),
			"expires_at": (NOW + timedelta(days=30)).isoformat(),
		}


class PendingCommunitySafetyReview:
	def status_for(self, tenant_id, group_ref, *, leadership_type):
		return {"status": "pending"}


@pytest.fixture
def repository(tmp_path):
	return SQLiteRecommendationRepository(tmp_path / "recommendations.sqlite")


@pytest.fixture
def principal():
	return TenantPrincipal(TENANT, "integration:test", ALL_SCOPES)


@pytest.fixture
def consent():
	return Consent()


def content_record(content_id="content-1"):
	return {
		"content_id": content_id,
		"title": "Synthetic resource",
		"description": "Synthetic test fixture, not clinical advice.",
		"category": "mental_health_education",
		"subcategory": "general",
		"format": "article",
		"author_or_organisation": "Synthetic test author",
		"source_ref": "source:synthetic",
		"source_verification_status": "pending",
		"resource_url": "https://example.invalid/resource",
		"language": "en",
		"age_suitability": ["adults"],
		"geographic_relevance": ["XX"],
		"estimated_minutes": 5,
		"tags": ["stress"],
		"keywords": ["education"],
		"licence": {"name": "synthetic terms"},
		"permissions": {
			"commercial_use": True, "redistribution": True,
			"platform_delivery": True, "training": False,
		},
		"editorial_review_status": "approved",
		"accessibility": {"captions": True},
	}


def practical_support_record(resource_id="support-1", **overrides):
	record = {
		"resource_id": resource_id,
		"title": "Configured practical support",
		"description": "A test-only configured support resource.",
		"category": "housing",
		"language": "en",
		"locale": "en-GB",
		"jurisdiction": "GB",
		"region": "GB-ENG",
		"cultural_contexts": ["community:test"],
		"source": {"name": "Test authority", "reference": "source:test"},
		"verified_at": NOW.isoformat(),
		"verification_status": "verified",
		"verification_ref": "check:test",
		"eligibility": {"status": "eligible", "criteria": ["adults"]},
		"status": "active",
		"resource_url": "https://example.test/support",
	}
	record.update(overrides)
	return record


def test_content_catalogue_requires_independent_source_rights_and_editorial_gates(
	repository, principal,
):
	service = ContentCatalogService(repository)
	record = service.create(principal, TENANT, content_record())
	assert record["status"] == "draft"
	assert record["editorial_review_status"] == "pending"
	assert record["source_verification_status"] == "pending"
	assert record["permissions"]["commercial_use"] is False
	assert service.search(principal, TENANT) == ()

	record = service.set_rights(
		principal, TENANT, "content-1",
		{"commercial_use": True, "redistribution": False, "platform_delivery": True, "training": False},
		"rights-review:1", NOW.isoformat(), record["record_version"],
	)
	record = service.set_source_verification(
		principal, TENANT, "content-1", "verified", "source-check:1",
		NOW.isoformat(), record["record_version"],
	)
	record = service.set_status(principal, TENANT, "content-1", "approved", record["record_version"])
	record = service.set_status(principal, TENANT, "content-1", "active", record["record_version"])
	assert service.search(principal, TENANT, query="synthetic", format="article")[0]["content_id"] == "content-1"
	assert service.availability(principal, TENANT, "content-1")["available"]
	assert service.related(principal, TENANT, "content-1") == ()

	updated = content_record()
	updated["title"] = "Updated synthetic resource"
	record = service.update(principal, TENANT, "content-1", updated, record["record_version"])
	assert record["status"] == "draft"
	assert record["editorial_review_status"] == "pending"
	assert record["source_verification_status"] == "pending"
	assert record["permissions"]["platform_delivery"] is False
	assert service.search(principal, TENANT) == ()


def test_content_is_tenant_isolated_and_rejects_unsafe_urls(repository, principal):
	service = ContentCatalogService(repository)
	service.create(principal, TENANT, content_record())
	other = TenantPrincipal("tenant-other", "integration:other", ALL_SCOPES)
	with pytest.raises(ValueError, match="not found"):
		service.get(other, "tenant-other", "content-1")
	invalid = content_record("bad-url")
	invalid["resource_url"] = "http://example.test/"
	with pytest.raises(ValueError, match="HTTPS"):
		service.create(principal, TENANT, invalid)


def test_practical_support_resources_match_language_jurisdiction_and_region(principal):
	service = SupportResourceDirectory([
		practical_support_record(),
		practical_support_record(
			"support-wrong-region", region="GB-SCT",
		),
		practical_support_record(
			"support-wrong-language", language="cy", locale="cy-GB",
		),
	])
	result = service.search(
		principal, TENANT, language="en", locale="en-GB",
		jurisdiction="GB", region="GB-ENG", cultural_context="community:test",
	)
	assert result["status"] == "available"
	assert [item["resource_id"] for item in result["items"]] == ["support-1"]
	assert service.search(
		principal, TENANT, language="en", locale="en-GB",
		jurisdiction="GB", region="GB-ENG", cultural_context="community:other",
	)["items"] == []


def test_practical_support_excludes_stale_unverified_and_ineligible_records(principal):
	service = SupportResourceDirectory([
		practical_support_record(),
		practical_support_record(
			"support-stale",
			verified_at=(NOW - timedelta(days=91)).isoformat(),
		),
		practical_support_record(
			"support-unverified", verification_status="unverified",
		),
		practical_support_record("support-inactive", status="inactive"),
		practical_support_record(
			"support-ineligible",
			eligibility={"status": "unknown", "criteria": ["adults"]},
		),
	])
	result = service.search(
		principal, TENANT, language="en", locale="en-GB",
		jurisdiction="GB", region="GB-ENG",
	)
	assert [item["resource_id"] for item in result["items"]] == ["support-1"]


def test_practical_support_empty_configuration_is_an_explicit_no_match(principal):
	result = SupportResourceDirectory().search(
		principal, TENANT, language="en", locale="en-GB",
		jurisdiction="GB", region="GB-ENG",
	)
	assert result == {
		"status": "no_match",
		"reason": "no_eligible_matches",
		"items": [],
	}


def test_practical_support_directory_loads_operator_json_configuration(tmp_path, principal):
	config_path = tmp_path / "resources.json"
	config_path.write_text(json.dumps({
		"max_verification_age_days": 90,
		"resources": [practical_support_record()],
	}), encoding="utf-8")
	service = SupportResourceDirectory.from_json(config_path)
	result = service.search(
		principal, TENANT, language="en", locale="en-GB",
		jurisdiction="GB", region="GB-ENG",
	)
	assert [item["resource_id"] for item in result["items"]] == ["support-1"]


def test_coping_tools_are_consent_gated_private_editable_and_deletable(
	repository, principal, consent,
):
	service = CopingToolsService(repository, consent, default_retention_days=30)
	journal = service.create_journal_entry(
		principal, TENANT, SUBJECT, CONSENT,
		{"title": "Reflection", "text": "Private synthetic journal text."},
	)
	assert service.get_private_record(
		principal, TENANT, SUBJECT, CONSENT, "journal_entry", journal["entry_id"],
	)["text"] == "Private synthetic journal text."
	updated = service.update_journal_entry(
		principal, TENANT, SUBJECT, CONSENT, journal["entry_id"],
		{"text": "Edited private note."}, journal["record_version"],
	)
	assert updated["record_version"] == 2
	assert service.journal_history(principal, TENANT, SUBJECT, CONSENT)[0]["text"] == "Edited private note."
	other = "subject:other"
	with pytest.raises(ValueError, match="not found"):
		service.get_private_record(principal, TENANT, other, CONSENT, "journal_entry", journal["entry_id"])
	with pytest.raises(PermissionError, match="consent"):
		service.create_journal_entry(principal, TENANT, SUBJECT, "revoked", {"text": "no consent"})
	assert service.delete_private_record(principal, TENANT, SUBJECT, "journal_entry", journal["entry_id"])

	prompt = service.create_journal_prompt(principal, TENANT, SUBJECT, CONSENT, "What mattered today?")
	assert prompt["prompt"].startswith("What mattered")
	gratitude_prompt = service.create_gratitude_prompt(principal, TENANT, SUBJECT, CONSENT, "Name one good thing.")
	assert gratitude_prompt["prompt"]
	entry = service.create_gratitude_entry(
		principal, TENANT, SUBJECT, CONSENT, {"items": ["Synthetic gratitude example"]},
	)
	assert service.gratitude_history(principal, TENANT, SUBJECT, CONSENT)[0]["entry_id"] == entry["entry_id"]
	goal = service.set_gratitude_goal(principal, TENANT, SUBJECT, CONSENT, "Optional daily reflection", "09:00")
	assert goal["reminder_delivery"] == "not_configured"


def test_breathing_and_habit_tracking_have_bounded_inputs_and_user_control(
	repository, principal, consent,
):
	service = CopingToolsService(repository, consent)
	with pytest.raises(ValueError, match="cycle"):
		service.start_breathing_session(principal, TENANT, SUBJECT, CONSENT, {
			"inhale_seconds": 10, "hold_seconds": 5, "exhale_seconds": 12,
			"duration_seconds": 60,
		})
	session = service.start_breathing_session(principal, TENANT, SUBJECT, CONSENT, {
		"inhale_seconds": 4, "exhale_seconds": 5, "duration_seconds": 60,
	})
	assert "stop if uncomfortable" in session["safety_guidance"]
	completed = service.complete_breathing_session(
		principal, TENANT, SUBJECT, CONSENT, session["session_id"], "comfortable",
	)
	assert completed["status"] == "completed" and completed["record_version"] == 2

	habit = service.create_habit(principal, TENANT, SUBJECT, CONSENT, {
		"name": "Walk", "category": "movement", "target_per_week": 3,
	})
	habit = service.complete_habit(
		principal, TENANT, SUBJECT, CONSENT, habit["habit_id"], "2026-11-09",
	)
	assert habit["progress_summary"]["completion_count"] == 1
	habit = service.update_habit(
		principal, TENANT, SUBJECT, CONSENT, habit["habit_id"],
		{"name": "Gentle walk", "category": "movement", "target_per_week": 4},
		habit["record_version"],
	)
	assert habit["completion_dates"] == ["2026-11-09"]
	assert habit["progress_summary"]["current_week_streak"] == 1


def professional_record(professional_ref="professional-1"):
	return {
		"professional_ref": professional_ref,
		"display_name": "Synthetic provider",
		"category": "therapist",
		"specialisations": ["anxiety"],
		"qualifications": ["Synthetic qualification label"],
		"jurisdiction": "XX",
		"verification_status": "pending_verification",
		"verification_source": "unknown",
		"verification_checked_at": None,
		"service_modes": ["online"],
		"languages": ["en"],
		"services": ["consultation"],
		"directory_status": "active",
		"location_ref": "XX",
	}


def test_professional_discovery_requires_current_verifier_and_prep_sharing_consent(
	repository, principal, consent,
):
	lookup = VerificationLookup()
	service = ProfessionalHelpService(
		repository, consent, verification_lookup=lookup,
		booking_provider=BookingAvailability(),
	)
	service.add_professional(principal, TENANT, professional_record())
	assert service.search_professionals(principal, TENANT)  # only because trusted lookup says verified
	match = service.match(
		principal, TENANT, needs=("anxiety",), consent_ref=CONSENT,
		subject_ref=SUBJECT, language="en",
	)[0]
	assert match["matching_factors"] == [
		"user_stated_specialisation", "language_preference", "current_availability",
	]
	assert "clinical-fit" in match["choice_note"]

	prep = service.create_preparation(
		principal, TENANT, SUBJECT, CONSENT,
		{"concerns": ["I want to discuss a personal concern."], "questions": ["What should I ask?"]},
	)
	with pytest.raises(PermissionError):
		service.prepare_share(
			principal, TENANT, SUBJECT, CONSENT, "revoked-share", prep["preparation_id"],
			("concerns",),
		)
	share = service.prepare_share(
		principal, TENANT, SUBJECT, CONSENT, CONSENT, prep["preparation_id"], ("questions",),
	)
	assert share["transmitted"] is False
	assert set(share["share_payload"]) == {"questions"}

	stale = ProfessionalHelpService(
		repository, consent,
		verification_lookup=VerificationLookup(expiry=NOW - timedelta(days=1)),
	)
	assert stale.search_professionals(principal, TENANT) == ()


def test_professional_matching_requires_verified_registration_and_future_availability(
	repository, principal, consent,
):
	unregistered = ProfessionalHelpService(
		repository, consent, verification_lookup=UnregisteredVerification(),
		booking_provider=BookingAvailability(),
	)
	unregistered.add_professional(principal, TENANT, professional_record())
	assert unregistered.search_professionals(principal, TENANT) == ()
	stale_slots = ProfessionalHelpService(
		repository, consent, verification_lookup=VerificationLookup(),
		booking_provider=StaleBookingAvailability(),
	)
	assert stale_slots.match(
		principal, TENANT, needs=("anxiety",), consent_ref=CONSENT,
		subject_ref=SUBJECT, language="en",
	) == ()


def test_referral_stays_requested_until_trusted_status_transition(repository, principal, consent):
	service = ProfessionalHelpService(repository, consent)
	referral = service.create_referral(principal, TENANT, SUBJECT, CONSENT, "service:opaque", "user_requested")
	assert referral["status"] == "requested"
	with pytest.raises(ValueError, match="transition"):
		service.update_referral_status(
			principal, TENANT, SUBJECT, CONSENT, referral["referral_id"],
			"appointment_confirmed", referral["record_version"], "external:confirmation",
		)
	acknowledged = service.update_referral_status(
		principal, TENANT, SUBJECT, CONSENT, referral["referral_id"],
		"destination_acknowledged", referral["record_version"], "external:ack",
	)
	assert acknowledged["status"] == "destination_acknowledged"


def group_record(group_id="group-1", capacity=1):
	return {
		"group_id": group_id, "name": "Synthetic peer group",
		"description": "Test-only directory record.",
		"topic": "General wellbeing", "category": "general_mental_wellbeing",
		"format": "online", "language": "en", "geographic_coverage": [],
		"minimum_age": 18, "maximum_age": 120,
		"membership_requirements": ["Accept community rules."],
		"facilitator_ref": "facilitator:verified",
		"leadership_type": "peer_led",
		"moderation_status": "moderated", "availability_status": "available",
		"accessibility": {"captions": True},
		"safeguarding": {"rules_ref": "rules:opaque"},
		"capacity": capacity, "community_rules": ["No identifying details."],
	}


def test_support_group_discovery_age_safeguarding_and_capacity(repository, principal, consent):
	service = SupportGroupsService(
		repository, consent, FacilitatorCheck(), CommunitySafetyReview(),
	)
	group = service.create_group(principal, TENANT, group_record())
	group = service.set_group_status(principal, TENANT, "group-1", "active", group["record_version"])
	assert service.search(principal, TENANT, age=25)[0]["group_id"] == "group-1"
	assert service.get_group(principal, TENANT, "group-1", age=25)["leadership_type"] == "peer_led"
	assert service.search(principal, TENANT, age=25, geography="XX") == ()
	with pytest.raises(ValueError, match="age is required"):
		service.get_group(principal, TENANT, "group-1")
	with pytest.raises(PermissionError, match="age eligibility"):
		service.get_group(principal, TENANT, "group-1", age=17)

	member = service.request_membership(principal, TENANT, SUBJECT, CONSENT, "group-1", 25)
	member = service.transition_membership(
		principal, TENANT, member["membership_id"], "approved",
		member["record_version"], subject_ref=SUBJECT,
	)
	member = service.transition_membership(
		principal, TENANT, member["membership_id"], "joined",
		member["record_version"], subject_ref=SUBJECT, consent_ref=CONSENT,
	)
	assert member["status"] == "joined"
	second_subject = "subject:second"
	second = service.request_membership(principal, TENANT, second_subject, CONSENT, "group-1", 25)
	second = service.transition_membership(
		principal, TENANT, second["membership_id"], "approved",
		second["record_version"], subject_ref=second_subject,
	)
	with pytest.raises(PermissionError, match="capacity"):
		service.transition_membership(
			principal, TENANT, second["membership_id"], "joined",
			second["record_version"], subject_ref=second_subject, consent_ref=CONSENT,
		)
	report = service.report_safety_concern(
		principal, TENANT, SUBJECT, CONSENT, "group-1", "harassment", "event:opaque",
	)
	assert "private text" not in str(report)


def test_group_activation_fails_without_current_approved_community_review(repository, principal, consent):
	service = SupportGroupsService(
		repository, consent, FacilitatorCheck(), PendingCommunitySafetyReview(),
	)
	group = service.create_group(principal, TENANT, group_record())
	with pytest.raises(PermissionError, match="safety assessment"):
		service.set_group_status(
			principal, TENANT, "group-1", "active", group["record_version"],
		)
