from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.api import EngineUnavailableError
from pamha_core.intelligence.contracts import EngineRequestContext, EngineResponseStatus
from pamha_core.intelligence.engines.social_support import (
	SOCIAL_SUPPORT_PURPOSE,
	StateModelSocialSupportContextProvider,
	SocialSupportEngine,
	SocialSupportRequest,
)
from pamha_core.recommendations.services import (
	GROUP_READ_SCOPE,
	GROUP_WRITE_SCOPE,
	SupportGroupsService,
)
from pamha_core.recommendations.storage import SQLiteRecommendationRepository
from pamha_core.state import (
	STATE_READ_SCOPE,
	STATE_WRITE_SCOPE,
	EvidenceClass,
	LongitudinalStateModel,
	StateObservation,
)


class Consent:
	def __init__(self, authorized=True):
		self.authorized = authorized
		self.calls = []

	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		self.calls.append((tenant_id, subject_ref, consent_ref, purpose))
		return self.authorized


class GroupCatalog:
	def __init__(self, records=None, error=None):
		self.records = records or ()
		self.error = error
		self.calls = []

	def search(self, principal, tenant_id, **criteria):
		self.calls.append((principal, tenant_id, criteria))
		if self.error:
			raise self.error
		return self.records


class EligibleFacilitator:
	def is_eligible(self, tenant_id, facilitator_ref, *, leadership_type):
		return True


class ApprovedCommunitySafety:
	def status_for(self, tenant_id, group_ref, *, leadership_type):
		now = datetime.now(timezone.utc)
		return {
			"status": "approved",
			"decision_ref": "decision:approved",
			"moderation_policy_ref": "policy:approved",
			"checked_at": (now - timedelta(seconds=1)).isoformat(),
			"expires_at": (now + timedelta(days=1)).isoformat(),
		}


def _context(
	*, purpose=SOCIAL_SUPPORT_PURPOSE, scopes=None, consent_ref="consent-1",
	subject_ref="subject-1",
):
	return EngineRequestContext(
		TenantPrincipal("tenant-a", "member-1", frozenset(scopes or {GROUP_READ_SCOPE})),
		"request-1", purpose,
		subject_ref=subject_ref, consent_ref=consent_ref,
	)


def _social_support_group_record(group_id, **metadata):
	record = {
		"group_id": group_id,
		"name": "Synthetic peer group",
		"description": "Test-only directory record.",
		"topic": "Anxiety",
		"category": "anxiety_stress",
		"format": "online",
		"language": "en",
		"geographic_coverage": ["region-1"],
		"minimum_age": 18,
		"maximum_age": 120,
		"membership_requirements": [],
		"moderation_status": "moderated",
		"availability_status": "available",
		"accessibility": {"captions": True},
		"safeguarding": {"rules_ref": "rules:opaque"},
		"leadership_type": "peer_led",
		"facilitator_ref": "facilitator:verified",
	}
	record.update(metadata)
	return record


def test_social_support_reuses_catalog_and_returns_only_eligible_references():
	consent = Consent()
	catalog = GroupCatalog((
		_social_support_group_record(
			"group-1", name="Private group name", support_types=["emotional"],
		),
		_social_support_group_record(
			"group-1", name="Duplicate", support_types=["emotional"],
		),
	))

	response = SocialSupportEngine(catalog, consent).discover(
		_context(),
		SocialSupportRequest(
			support_type="emotional", topic="anxiety", language="en",
			geography="region-1", age=30,
		),
	)

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.result == {
		"resource_kind": "support_group",
		"support_theory": {
			"framework": "social_support_theory",
			"support_type": "emotional",
			"purpose": "empathy, listening, care, acceptance, and encouragement",
			"guidance": "acknowledge and listen before offering advice",
		},
		"support_type": "emotional",
		"support_preference": None,
		"matching_algorithm": "structured_need_filter_then_topic_specificity_v1",
		"memory_context_fields_used": [],
		"matches": [{
			"resource_ref": "group-1",
			"matching_factors": [
				"support_type", "exact_topic", "language",
				"geographic_coverage", "age_eligible",
			],
			"rank": 1,
		}],
		"eligible_resource_refs": ["group-1"],
	}
	assert "Private group name" not in repr(response.result)
	assert catalog.calls[0][1] == "tenant-a"
	assert catalog.calls[0][2] == {
		"topic": "anxiety", "language": "en", "geography": "region-1",
		"age": 30, "group_format": None, "limit": 100,
	}
	assert consent.calls == [(
		"tenant-a", "subject-1", "consent-1", SOCIAL_SUPPORT_PURPOSE,
	)]


@pytest.mark.parametrize(
	("support_type", "purpose"),
	[
		("emotional", "empathy, listening, care, acceptance, and encouragement"),
		("instrumental", "practical assistance and tangible help"),
		("informational", "knowledge, guidance, education, and relevant resources"),
		("appraisal", "constructive reflection, feedback, affirmation, and perspective"),
	],
)
def test_social_support_theory_exposes_each_explicit_support_function(support_type, purpose):
	catalog = GroupCatalog((_social_support_group_record(
		"theory-group",
		support_types=[support_type],
		minimum_age=0,
		maximum_age=120,
	),))

	response = SocialSupportEngine(catalog, Consent()).discover(
		_context(), SocialSupportRequest(support_type=support_type),
	)

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.result["support_theory"]["framework"] == "social_support_theory"
	assert response.result["support_theory"]["support_type"] == support_type
	assert response.result["support_theory"]["purpose"] == purpose


def test_social_support_requires_consent_and_existing_group_read_scope():
	catalog = GroupCatalog(({"group_id": "group-1"},))

	denied_consent = SocialSupportEngine(catalog, Consent(False)).discover(
		_context(), SocialSupportRequest(),
	)
	missing_scope = SocialSupportEngine(catalog, Consent()).discover(
		_context(scopes={"social_support:discover"}), SocialSupportRequest(),
	)
	missing_subject = SocialSupportEngine(catalog, Consent()).discover(
		_context(subject_ref=None, consent_ref=None), SocialSupportRequest(),
	)

	assert all(response.status is EngineResponseStatus.WITHHELD for response in (
		denied_consent, missing_scope, missing_subject,
	))
	assert all(response.result == {} for response in (
		denied_consent, missing_scope, missing_subject,
	))
	assert catalog.calls == []


def test_social_support_rejects_wrong_purpose_and_oversized_catalog_response():
	catalog = GroupCatalog(({"group_id": "group-1"}, {"group_id": "group-2"}))
	response = SocialSupportEngine(catalog, Consent()).discover(
		_context(purpose="other_purpose"), SocialSupportRequest(limit=1),
	)

	assert response.status is EngineResponseStatus.WITHHELD
	assert response.result == {}
	assert catalog.calls == []

	oversized = SocialSupportEngine(catalog, Consent()).discover(
		_context(), SocialSupportRequest(support_type="emotional", limit=1),
	)
	assert oversized.status is EngineResponseStatus.UNAVAILABLE
	assert oversized.result == {}


def test_social_support_provider_failures_and_bad_records_are_unavailable():
	outage = SocialSupportEngine(
		GroupCatalog(error=EngineUnavailableError()), Consent(),
	).discover(_context(), SocialSupportRequest(support_type="emotional"))
	malformed = SocialSupportEngine(
		GroupCatalog(({"group_id": "unsafe reference!"},)), Consent(),
	).discover(_context(), SocialSupportRequest(support_type="emotional"))
	no_catalog = SocialSupportEngine(None, Consent()).discover(
		_context(), SocialSupportRequest(support_type="emotional"),
	)

	assert all(response.status is EngineResponseStatus.UNAVAILABLE for response in (
		outage, malformed, no_catalog,
	))
	assert all(response.result == {} for response in (outage, malformed, no_catalog))


def test_social_support_honors_explicit_listening_without_advice_preference():
	catalog = GroupCatalog((
		{
			"group_id": "listening-group",
			"support_types": ["emotional"],
			"support_preferences": ["listening_without_advice"],
			"minimum_age": 0,
			"maximum_age": 120,
		},
		{
			"group_id": "general-emotional-group",
			"support_types": ["emotional"],
			"minimum_age": 0,
			"maximum_age": 120,
		},
		{
			"group_id": "informational-group",
			"support_types": ["informational"],
			"support_preferences": ["listening_without_advice"],
			"minimum_age": 0,
			"maximum_age": 120,
		},
	))

	response = SocialSupportEngine(catalog, Consent()).discover(
		_context(),
		SocialSupportRequest(
			support_type="emotional",
			support_preference="listening_without_advice",
		),
	)

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.result == {
		"resource_kind": "support_group",
		"support_theory": {
			"framework": "social_support_theory",
			"support_type": "emotional",
			"purpose": "empathy, listening, care, acceptance, and encouragement",
			"guidance": "listen without advice unless the person explicitly asks for it",
		},
		"support_type": "emotional",
		"support_preference": "listening_without_advice",
		"matching_algorithm": "structured_need_filter_then_topic_specificity_v1",
		"memory_context_fields_used": [],
		"matches": [{
			"resource_ref": "listening-group",
			"matching_factors": ["support_type", "support_preference"],
			"rank": 1,
		}],
		"eligible_resource_refs": ["listening-group"],
	}


def test_social_support_group_service_metadata_reaches_engine(tmp_path):
	consent = Consent()
	service = SupportGroupsService(
		SQLiteRecommendationRepository(tmp_path / "recommendations.sqlite"),
		consent,
		EligibleFacilitator(),
		ApprovedCommunitySafety(),
	)
	principal = TenantPrincipal(
		"tenant-a", "admin-1", frozenset({GROUP_READ_SCOPE, GROUP_WRITE_SCOPE}),
	)
	configured = service.create_group(
		principal,
		"tenant-a",
		_social_support_group_record(
			"listening-group",
			support_types=["emotional"],
			support_preferences=["listening_without_advice"],
		),
	)
	unconfigured = service.create_group(
		principal, "tenant-a", _social_support_group_record("unconfigured-group"),
	)

	assert unconfigured["support_types"] == []
	assert unconfigured["support_preferences"] == []
	for group in (configured, unconfigured):
		service.set_group_status(
			principal, "tenant-a", group["group_id"], "active", group["record_version"],
		)
	searched = service.search(principal, "tenant-a", topic="anxiety")
	searched_by_id = {group["group_id"]: group for group in searched}
	assert searched_by_id["listening-group"]["support_types"] == ["emotional"]
	assert searched_by_id["listening-group"]["support_preferences"] == [
		"listening_without_advice",
	]
	assert searched_by_id["unconfigured-group"]["support_types"] == []

	response = SocialSupportEngine(service, consent).discover(
		_context(),
		SocialSupportRequest(
			support_type="emotional",
			support_preference="listening_without_advice",
			topic="anxiety",
			language="en",
			geography="region-1",
			age=30,
			group_format="online",
		),
	)

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.result["eligible_resource_refs"] == ["listening-group"]
	assert response.result["support_type"] == "emotional"
	assert response.result["support_preference"] == "listening_without_advice"


@pytest.mark.parametrize(
	("field", "value", "message"),
	[
		("support_types", ["practical"], "Unsupported support type"),
		("support_preferences", ["unsolicited_advice"], "Unsupported support preference"),
	],
)
def test_support_group_service_rejects_unsupported_social_support_metadata(
	tmp_path, field, value, message,
):
	service = SupportGroupsService(
		SQLiteRecommendationRepository(tmp_path / "recommendations.sqlite"),
		Consent(),
	)
	principal = TenantPrincipal(
		"tenant-a", "admin-1", frozenset({GROUP_WRITE_SCOPE}),
	)

	with pytest.raises(ValueError, match=message):
		service.create_group(
			principal,
			"tenant-a",
			_social_support_group_record("invalid-group", **{field: value}),
		)


def test_social_support_fails_clearly_when_provider_has_no_configured_support_options():
	response = SocialSupportEngine(
		GroupCatalog(({"group_id": "unconfigured-group"},)), Consent(),
	).discover(_context(), SocialSupportRequest(support_type="emotional"))

	assert response.status is EngineResponseStatus.UNAVAILABLE
	assert response.result == {}
	assert "No eligible support options are configured" in response.uncertainty


def test_social_support_excludes_age_restricted_groups_when_age_is_unknown():
	catalog = GroupCatalog((_social_support_group_record(
		"adult-group", support_types=["emotional"],
	),))

	response = SocialSupportEngine(catalog, Consent()).discover(
		_context(), SocialSupportRequest(support_type="emotional"),
	)

	assert response.status is EngineResponseStatus.UNAVAILABLE
	assert response.result == {}


def test_social_support_does_not_infer_a_support_type_without_structured_input():
	catalog = GroupCatalog(({
		"group_id": "emotional-group", "support_types": ["emotional"],
	},))

	response = SocialSupportEngine(catalog, Consent()).discover(
		_context(), SocialSupportRequest(),
	)

	assert response.status is EngineResponseStatus.UNAVAILABLE
	assert "not inferred from free text" in response.uncertainty
	assert catalog.calls == []


def test_social_support_ranks_exact_topic_before_related_topic_with_explanations():
	catalog = GroupCatalog((
		_social_support_group_record(
			"related-group",
			support_types=["emotional"],
			topic="Anxiety and stress",
			category="anxiety_stress",
		),
		_social_support_group_record(
			"exact-group",
			support_types=["emotional"],
			topic="Anxiety",
			category="general_mental_wellbeing",
		),
	))

	response = SocialSupportEngine(catalog, Consent()).discover(
		_context(),
		SocialSupportRequest(support_type="emotional", topic="anxiety", age=30),
	)

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.result["eligible_resource_refs"] == ["exact-group", "related-group"]
	assert response.result["matches"] == [
		{
			"resource_ref": "exact-group",
			"matching_factors": ["support_type", "exact_topic", "age_eligible"],
			"rank": 1,
		},
		{
			"resource_ref": "related-group",
			"matching_factors": ["support_type", "related_topic", "age_eligible"],
			"rank": 2,
		},
	]
	assert response.result["matching_algorithm"] == (
		"structured_need_filter_then_topic_specificity_v1"
	)


def test_saved_context_uses_state_model_opt_in_and_current_request_precedence():
	consent = Consent()
	principal = TenantPrincipal(
		"tenant-a", "member-1",
		frozenset({GROUP_READ_SCOPE, STATE_READ_SCOPE, STATE_WRITE_SCOPE}),
	)
	context = EngineRequestContext(
		principal, "request-1", SOCIAL_SUPPORT_PURPOSE,
		subject_ref="subject-1", consent_ref="consent-1",
	)
	state_model = LongitudinalStateModel(consent)
	now = datetime.now(timezone.utc)
	observations = (
		("topic", "anxiety", EvidenceClass.DIRECT_REPORT),
		("language", "en", EvidenceClass.USER_PREFERENCE),
		("geography", "region-1", EvidenceClass.DIRECT_REPORT),
		("group_format", "online", EvidenceClass.USER_PREFERENCE),
		("support_preference", "listening_without_advice", EvidenceClass.USER_PREFERENCE),
		("topic", "isolation", EvidenceClass.MODEL_INFERRED),
	)
	state_model.record_many(principal, tuple(
		StateObservation(
			observation_id="observation-" + str(index),
			tenant_id="tenant-a",
			subject_ref="subject-1",
			key="social_support." + key,
			value_code=value,
			evidence_class=evidence,
			source_ref="source:user",
			observed_at=now,
			recorded_at=now,
			consent_ref="consent-1",
			methodology_version="v1",
		)
		for index, (key, value, evidence) in enumerate(observations)
	))
	consent.calls.clear()
	catalog = GroupCatalog((_social_support_group_record(
		"listening-group",
		support_types=["emotional"],
		support_preferences=["listening_without_advice"],
		language="fr",
	),))

	response = SocialSupportEngine(
		catalog,
		consent,
		StateModelSocialSupportContextProvider(state_model),
	).discover(
		context,
		SocialSupportRequest(
			support_type="emotional",
			language="fr",
			age=30,
			use_saved_context=True,
		),
	)

	assert response.status is EngineResponseStatus.COMPLETED
	assert catalog.calls[0][2] == {
		"topic": "anxiety",
		"language": "fr",
		"geography": "region-1",
		"age": 30,
		"group_format": "online",
		"limit": 100,
	}
	assert response.result["support_preference"] == "listening_without_advice"
	assert response.result["memory_context_fields_used"] == [
		"geography", "group_format", "support_preference", "topic",
	]
	assert consent.calls == [
		("tenant-a", "subject-1", "consent-1", SOCIAL_SUPPORT_PURPOSE),
		("tenant-a", "subject-1", "consent-1", "pamha.longitudinal_state"),
	]


def test_saved_context_is_withheld_without_separate_state_read_authorization():
	consent = Consent()
	state_model = LongitudinalStateModel(consent)
	catalog = GroupCatalog((_social_support_group_record(
		"group-1", support_types=["emotional"],
	),))

	response = SocialSupportEngine(
		catalog,
		consent,
		StateModelSocialSupportContextProvider(state_model),
	).discover(
		_context(),
		SocialSupportRequest(support_type="emotional", use_saved_context=True),
	)

	assert response.status is EngineResponseStatus.WITHHELD
	assert response.result == {}
	assert catalog.calls == []


def test_saved_context_requires_configured_provider_when_explicitly_requested():
	response = SocialSupportEngine(GroupCatalog(), Consent()).discover(
		_context(),
		SocialSupportRequest(support_type="emotional", use_saved_context=True),
	)

	assert response.status is EngineResponseStatus.UNAVAILABLE
	assert "no State Model adapter" in response.uncertainty


def test_saved_context_is_not_read_without_an_explicit_support_need():
	consent = Consent()
	response = SocialSupportEngine(
		GroupCatalog(),
		consent,
		StateModelSocialSupportContextProvider(LongitudinalStateModel(consent)),
	).discover(
		_context(),
		SocialSupportRequest(use_saved_context=True),
	)

	assert response.status is EngineResponseStatus.UNAVAILABLE
	assert "explicit support_type is required" in response.uncertainty
	assert consent.calls == [
		("tenant-a", "subject-1", "consent-1", SOCIAL_SUPPORT_PURPOSE),
	]


def test_social_support_request_validation_and_type_check():
	with pytest.raises(TypeError, match="SocialSupportRequest"):
		SocialSupportEngine(GroupCatalog(), Consent()).discover(_context(), {})
	with pytest.raises(ValueError, match="between 1 and 50"):
		SocialSupportRequest(limit=0)
	with pytest.raises(ValueError, match="between 0 and 120"):
		SocialSupportRequest(age=True)
	with pytest.raises(ValueError, match="unsupported"):
		SocialSupportRequest(group_format="text")
	with pytest.raises(ValueError, match="unsupported"):
		SocialSupportRequest(group_format=[])
	with pytest.raises(ValueError, match="support_type"):
		SocialSupportRequest(support_type="practical")
	with pytest.raises(ValueError, match="support_type is required"):
		SocialSupportRequest(support_preference="listening_without_advice")
	with pytest.raises(ValueError, match="use_saved_context must be a boolean"):
		SocialSupportRequest(use_saved_context="yes")


def test_social_support_operations_mount_exact_consent_gated_route():
	from pamha_core.intelligence.api import EngineOperation

	operation, = SocialSupportEngine(GroupCatalog(), Consent()).operations()

	assert isinstance(operation, EngineOperation)
	assert operation.path == "/v1/engines/social_support/matches"
	assert operation.engine_id == "social_support"
	assert operation.required_scope == GROUP_READ_SCOPE
	assert operation.purpose == SOCIAL_SUPPORT_PURPOSE
	assert operation.subject_scoped is True
	assert operation.consent_verifier is not None
	assert operation.request_data_schema["required"] == ["support_type"]
	response = operation.handler(_context(), {"support_type": "emotional"})
	assert response.engine_id == operation.engine_id
