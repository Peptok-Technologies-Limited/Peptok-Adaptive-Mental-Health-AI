from __future__ import annotations

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.api import EngineUnavailableError
from pamha_core.intelligence.contracts import EngineRequestContext, EngineResponseStatus
from pamha_core.intelligence.engines.clinical import (
	CLINICAL_REVIEW_PURPOSE,
	CLINICAL_REVIEW_SCOPE,
	VERIFIED_CLINICAL_ROLE,
	ClinicalEngine,
	ClinicalReviewArtifact,
	ClinicalReviewRequest,
)


class Consent:
	def __init__(self, authorized=True):
		self.authorized = authorized
		self.calls = []

	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		self.calls.append((tenant_id, subject_ref, consent_ref, purpose))
		return self.authorized


class ReviewProvider:
	def __init__(self, artifact=None, error=None):
		self.artifact = artifact or ClinicalReviewArtifact(
			"review-1", ("evidence-1",),
		)
		self.error = error
		self.calls = []

	def create_review(self, tenant_id, subject_ref, request):
		self.calls.append((tenant_id, subject_ref, request))
		if self.error:
			raise self.error
		return self.artifact


def _context(*, roles=None, scopes=None, consent_ref="consent-1", subject_ref="subject-1"):
	return EngineRequestContext(
		TenantPrincipal(
			"tenant-a", "professional-1",
			frozenset(scopes or {CLINICAL_REVIEW_SCOPE}),
			frozenset(roles or {VERIFIED_CLINICAL_ROLE}),
		),
		"request-1", CLINICAL_REVIEW_PURPOSE,
		subject_ref=subject_ref, consent_ref=consent_ref,
	)


def _request():
	return ClinicalReviewRequest("question-1", ("evidence-1",))


def test_clinical_review_is_verified_consent_gated_and_reviewable_only():
	consent = Consent()
	provider = ReviewProvider()

	response = ClinicalEngine(provider, consent).review(_context(), _request())

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.result == {
		"review_artifact_ref": "review-1",
		"human_review_required": True,
		"automated_diagnosis": False,
		"automated_filing": False,
	}
	assert response.evidence_refs == ("evidence-1",)
	assert provider.calls[0][:2] == ("tenant-a", "subject-1")
	assert consent.calls == [(
		"tenant-a", "subject-1", "consent-1", CLINICAL_REVIEW_PURPOSE,
	)]


@pytest.mark.parametrize(
	("context", "consent"),
	[
		(_context(roles={"member"}), Consent()),
		(_context(scopes={"clinical:read"}), Consent()),
		(_context(), Consent(authorized=False)),
		(_context(subject_ref=None, consent_ref=None), Consent()),
	],
)
def test_clinical_policy_failures_withhold_and_never_call_provider(context, consent):
	provider = ReviewProvider()

	response = ClinicalEngine(provider, consent).review(context, _request())

	assert response.status is EngineResponseStatus.WITHHELD
	assert response.result == {}
	assert response.evidence_refs == ()
	assert provider.calls == []


def test_clinical_provider_outage_or_unrequested_evidence_fails_closed():
	outage = ClinicalEngine(ReviewProvider(error=EngineUnavailableError()), Consent()).review(
		_context(), _request(),
	)
	untrusted = ClinicalEngine(
		ReviewProvider(ClinicalReviewArtifact("review-1", ("other-evidence",))),
		Consent(),
	).review(_context(), _request())

	assert outage.status is EngineResponseStatus.UNAVAILABLE
	assert untrusted.status is EngineResponseStatus.UNAVAILABLE
	assert outage.result == untrusted.result == {}
	assert outage.evidence_refs == untrusted.evidence_refs == ()
	assert ClinicalEngine(None, Consent()).review(
		_context(), _request(),
	).status is EngineResponseStatus.UNAVAILABLE


def test_clinical_request_types_and_evidence_references_are_validated():
	with pytest.raises(TypeError, match="ClinicalReviewRequest"):
		ClinicalEngine(ReviewProvider(), Consent()).review(_context(), {})
	with pytest.raises(ValueError, match="1 to 20"):
		ClinicalReviewRequest("question-1", ())
	with pytest.raises(ValueError, match="opaque"):
		ClinicalReviewRequest("free-text question", ("evidence-1",))


def test_clinical_operations_mount_exact_subject_scoped_route_and_policy():
	from pamha_core.intelligence.api import EngineOperation

	operation, = ClinicalEngine(ReviewProvider(), Consent()).operations()

	assert isinstance(operation, EngineOperation)
	assert operation.path == "/v1/engines/clinical_intelligence/summaries"
	assert operation.engine_id == "clinical_intelligence"
	assert operation.required_scope == CLINICAL_REVIEW_SCOPE
	assert operation.purpose == CLINICAL_REVIEW_PURPOSE
	assert operation.subject_scoped is True
	assert operation.consent_verifier is not None
	response = operation.handler(
		_context(), {"review_question_ref": "question-1", "evidence_refs": ["evidence-1"]},
	)
	assert response.engine_id == operation.engine_id
	with pytest.raises(PermissionError, match="verified clinical"):
		operation.handler(
			_context(roles={"member"}),
			{"review_question_ref": "question-1", "evidence_refs": ["evidence-1"]},
		)
