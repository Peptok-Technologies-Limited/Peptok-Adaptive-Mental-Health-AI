from __future__ import annotations

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.api import EngineUnavailableError
from pamha_core.intelligence.contracts import EngineRequestContext, EngineResponseStatus
from pamha_core.intelligence.engines.social_support import (
	SOCIAL_SUPPORT_PURPOSE,
	SocialSupportEngine,
	SocialSupportRequest,
)
from pamha_core.recommendations.services import GROUP_READ_SCOPE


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


def _context(
	*, purpose=SOCIAL_SUPPORT_PURPOSE, scopes=None, consent_ref="consent-1",
	subject_ref="subject-1",
):
	return EngineRequestContext(
		TenantPrincipal("tenant-a", "member-1", frozenset(scopes or {GROUP_READ_SCOPE})),
		"request-1", purpose,
		subject_ref=subject_ref, consent_ref=consent_ref,
	)


def test_social_support_reuses_catalog_and_returns_only_eligible_references():
	consent = Consent()
	catalog = GroupCatalog((
		{"group_id": "group-1", "name": "Private group name", "description": "Hidden details"},
		{"group_id": "group-1", "name": "Duplicate"},
	))

	response = SocialSupportEngine(catalog, consent).discover(
		_context(),
		SocialSupportRequest(topic="anxiety", language="en", geography="region-1", age=30),
	)

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.result == {
		"resource_kind": "support_group",
		"eligible_resource_refs": ["group-1"],
	}
	assert "Private group name" not in repr(response.result)
	assert catalog.calls[0][1] == "tenant-a"
	assert catalog.calls[0][2] == {
		"topic": "anxiety", "language": "en", "geography": "region-1",
		"age": 30, "group_format": None, "limit": 20,
	}
	assert consent.calls == [(
		"tenant-a", "subject-1", "consent-1", SOCIAL_SUPPORT_PURPOSE,
	)]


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
		_context(), SocialSupportRequest(limit=1),
	)
	assert oversized.status is EngineResponseStatus.UNAVAILABLE
	assert oversized.result == {}


def test_social_support_provider_failures_and_bad_records_are_unavailable():
	outage = SocialSupportEngine(
		GroupCatalog(error=EngineUnavailableError()), Consent(),
	).discover(_context(), SocialSupportRequest())
	malformed = SocialSupportEngine(
		GroupCatalog(({"group_id": "unsafe reference!"},)), Consent(),
	).discover(_context(), SocialSupportRequest())
	no_catalog = SocialSupportEngine(None, Consent()).discover(
		_context(), SocialSupportRequest(),
	)

	assert all(response.status is EngineResponseStatus.UNAVAILABLE for response in (
		outage, malformed, no_catalog,
	))
	assert all(response.result == {} for response in (outage, malformed, no_catalog))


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
	response = operation.handler(_context(), {"topic": "wellbeing"})
	assert response.engine_id == operation.engine_id
