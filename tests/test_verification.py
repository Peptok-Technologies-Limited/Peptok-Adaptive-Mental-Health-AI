import io
import json
from datetime import datetime, timedelta, timezone

import pytest

from pamha_core.client import PAMHAClient
from pamha_core.integration import TenantPrincipal
from pamha_core.verification import (
	PROFESSIONAL_VERIFICATION_MONITOR_SCOPE,
	PROFESSIONAL_VERIFICATION_SUBMIT_SCOPE,
	EvidenceAnalysis,
	OverallDecision,
	ProfessionalCategory,
	ProfessionalClaim,
	ProfessionalVerificationService,
	StaticProfessionalCategoryRegistry,
	VerificationDimension,
	VerificationRequest,
	VerificationResult,
	VerificationSettings,
	VerificationStatus,
)
from pamha_core.verification.api import create_wsgi_app
from pamha_core.verification.service import VerificationSettingsProvider

NOW = datetime.now(timezone.utc)
REGULATED_CATEGORY = ProfessionalCategory(
	code="licensed-counsellor",
	name="Synthetic regulated counsellor",
	jurisdiction="GB",
	regulated=True,
	regulator_id="synthetic-regulator",
	regulator_name="Synthetic statutory regulator",
	registration_required=True,
	practising_licence_required=True,
	required_dimensions=frozenset({
		VerificationDimension.IDENTITY,
		VerificationDimension.ACADEMIC_QUALIFICATION,
		VerificationDimension.PROFESSIONAL_REGISTRATION,
		VerificationDimension.PRACTISING_LICENCE,
	}),
)
CERTIFICATE_CATEGORY = ProfessionalCategory(
	code="certificate-counsellor",
	name="Synthetic non-statutory counselling certificate holder",
	jurisdiction="GB",
	regulated=False,
	regulator_id=None,
	regulator_name=None,
	registration_required=False,
	practising_licence_required=False,
	required_dimensions=frozenset({VerificationDimension.IDENTITY, VerificationDimension.ACADEMIC_QUALIFICATION}),
)


class CategoryRegistry:
	def __init__(self, categories=(REGULATED_CATEGORY, CERTIFICATE_CATEGORY)):
		self.registry = StaticProfessionalCategoryRegistry(categories)

	def resolve(self, jurisdiction, category_code):
		return self.registry.resolve(jurisdiction, category_code)


class SettingsProvider(VerificationSettingsProvider):
	def __init__(self, categories=(REGULATED_CATEGORY, CERTIFICATE_CATEGORY)):
		self.categories = frozenset((item.jurisdiction, item.code) for item in categories)

	def for_tenant(self, tenant_id):
		return VerificationSettings(
			tenant_id,
			frozenset(VerificationDimension),
			frozenset({"GB"}),
			self.categories,
		)


class FixtureProvider:
	provider_id = "synthetic-provider"

	def __init__(self, statuses=None, raises=False):
		self.statuses = statuses or {}
		self.raises = raises
		self.calls = []

	def supports(self, dimension, category):
		return (dimension in (VerificationDimension.IDENTITY, VerificationDimension.ACADEMIC_QUALIFICATION)
				or category.regulated)

	def verify(self, tenant_id, subject_ref, claim, category, *, monitoring):
		self.calls.append((tenant_id, subject_ref, claim.claim_ref, category.code, monitoring))
		if self.raises:
			raise RuntimeError("synthetic provider outage")
		return VerificationResult(
			claim_ref=claim.claim_ref,
			dimension=claim.dimension,
			status=self.statuses.get(claim.claim_ref, VerificationStatus.VERIFIED),
			provider_id=self.provider_id,
			checked_at=NOW,
			expires_at=NOW - timedelta(days=1)
			if claim.dimension is VerificationDimension.PRACTISING_LICENCE else None,
		)


class FixtureAnalyzer:
	def analyze(self, tenant_id, subject_ref, claims, category):
		return tuple(EvidenceAnalysis(
			claim_ref=claim.claim_ref,
			risk_codes=("alteration_signal",) if claim.claim_ref == "degree" else (),
			qualification_matches_category=False if claim.claim_ref == "degree" else None,
			identity_consistent=False if claim.claim_ref == "degree" else None,
		) for claim in claims)


def make_service(provider=None, analyzer=None):
	provider = provider or FixtureProvider()
	return ProfessionalVerificationService(
		(provider,), SettingsProvider(), CategoryRegistry(), evidence_analyzer=analyzer)


def make_principal(*scopes):
	return TenantPrincipal("tenant-a", "synthetic-integration", frozenset(scopes))


def test_category_policy_keeps_academic_award_separate_from_licence():
	provider = FixtureProvider()
	service = make_service(provider)
	claims = (
		ProfessionalClaim(VerificationDimension.IDENTITY, "identity", "synthetic-id-provider"),
		ProfessionalClaim(VerificationDimension.ACADEMIC_QUALIFICATION, "certificate", "synthetic-college"),
		ProfessionalClaim(VerificationDimension.PRACTISING_LICENCE, "licence", "synthetic-regulator"),
	)
	request = VerificationRequest("opaque-subject", "GB", CERTIFICATE_CATEGORY.code, claims)
	response = service.verify(make_principal(PROFESSIONAL_VERIFICATION_SUBMIT_SCOPE), "tenant-a", request)

	licence_result = next(item for item in response.results if item.claim_ref == "licence")
	assert licence_result.status is VerificationStatus.NOT_APPLICABLE
	assert licence_result.provider_id == "pamha.verify.category-policy"
	assert not any(call[2] == "licence" for call in provider.calls)
	assert response.professional_category == CERTIFICATE_CATEGORY
	assert response.overall_decision is OverallDecision.PENDING_HUMAN_APPROVAL


def test_category_requires_correct_checks_and_preserves_provider_statuses():
	provider = FixtureProvider({"registration": VerificationStatus.SUSPENDED})
	service = make_service(provider, FixtureAnalyzer())
	claims = (
		ProfessionalClaim(VerificationDimension.PROFESSIONAL_REGISTRATION, "registration", "synthetic-regulator"),
		ProfessionalClaim(VerificationDimension.PRACTISING_LICENCE, "licence", "synthetic-regulator"),
		ProfessionalClaim(VerificationDimension.ACADEMIC_QUALIFICATION, "degree", "synthetic-university",
						 ("vault://tenant-a/opaque-degree-reference",)),
	)
	request = VerificationRequest("opaque-subject", "GB", REGULATED_CATEGORY.code, claims)
	response = service.verify(make_principal(PROFESSIONAL_VERIFICATION_SUBMIT_SCOPE), "tenant-a", request)
	results = {item.claim_ref: item for item in response.results}

	assert results["registration"].status is VerificationStatus.SUSPENDED
	assert results["registration"].provider_status is VerificationStatus.SUSPENDED
	assert results["licence"].status is VerificationStatus.LICENCE_EXPIRED
	assert results["degree"].status is VerificationStatus.REVIEW_REQUIRED
	assert {"alteration_signal", "identity_mismatch", "qualification_category_mismatch"}.issubset(
		set(results["degree"].risk_codes))
	assert results["degree"].human_review_required
	assert results["degree"].evidence_refs == ("vault://tenant-a/opaque-degree-reference",)
	assert results["missing-identity"].status is VerificationStatus.PENDING_VERIFICATION
	assert response.overall_decision is OverallDecision.REVIEW_REQUIRED


def test_provider_failure_never_becomes_a_verified_or_failed_credential():
	response = make_service(FixtureProvider(raises=True)).verify(
		make_principal(PROFESSIONAL_VERIFICATION_SUBMIT_SCOPE), "tenant-a",
		VerificationRequest("subject", "GB", REGULATED_CATEGORY.code, (
			ProfessionalClaim(VerificationDimension.PROFESSIONAL_REGISTRATION, "registration", "regulator"),
		)),
	)
	assert response.results[0].status is VerificationStatus.UNABLE_TO_VERIFY
	assert response.overall_decision is OverallDecision.REVIEW_REQUIRED


def test_unavailable_regulator_and_unprocessed_evidence_remain_distinct():
	service = ProfessionalVerificationService((), SettingsProvider(), CategoryRegistry())
	request = VerificationRequest("subject", "GB", REGULATED_CATEGORY.code, (
		ProfessionalClaim(VerificationDimension.ACADEMIC_QUALIFICATION, "degree", "university",
						 ("vault://tenant-a/degree",)),
	))
	response = service.verify(make_principal(PROFESSIONAL_VERIFICATION_SUBMIT_SCOPE), "tenant-a", request)
	result = next(item for item in response.results if item.claim_ref == "degree")
	assert result.status is VerificationStatus.UNABLE_TO_VERIFY
	assert result.risk_codes == ("evidence_not_screened",)
	assert result.human_review_required
	assert response.overall_decision is OverallDecision.REVIEW_REQUIRED


def test_verification_requires_tenant_scope_and_enabled_category():
	service = make_service()
	request = VerificationRequest("subject", "GB", REGULATED_CATEGORY.code, (
		ProfessionalClaim(VerificationDimension.PROFESSIONAL_REGISTRATION, "registration", "regulator"),
	))
	with pytest.raises(PermissionError, match="Tenant scope mismatch"):
		service.verify(make_principal(PROFESSIONAL_VERIFICATION_SUBMIT_SCOPE), "tenant-b", request)
	with pytest.raises(PermissionError, match="Missing required scope"):
		service.verify(make_principal(), "tenant-a", request)
	restricted_service = ProfessionalVerificationService(
		(FixtureProvider(),), SettingsProvider((CERTIFICATE_CATEGORY,)), CategoryRegistry())
	with pytest.raises(PermissionError, match="category is not enabled"):
		restricted_service.verify(make_principal(PROFESSIONAL_VERIFICATION_SUBMIT_SCOPE), "tenant-a", request)


def test_monitoring_has_a_separate_scope_and_calls_provider_in_monitor_mode():
	provider = FixtureProvider()
	service = make_service(provider)
	request = VerificationRequest("subject", "GB", REGULATED_CATEGORY.code, (
		ProfessionalClaim(VerificationDimension.PROFESSIONAL_REGISTRATION, "registration", "regulator"),
	))
	with pytest.raises(PermissionError, match="Missing required scope"):
		service.monitor(make_principal(PROFESSIONAL_VERIFICATION_SUBMIT_SCOPE), "tenant-a", request)
	response = service.monitor(make_principal(PROFESSIONAL_VERIFICATION_MONITOR_SCOPE), "tenant-a", request)
	assert response.monitoring
	assert provider.calls[0][-1] is True


def test_regulated_category_requires_regulator_and_required_checks():
	with pytest.raises(ValueError, match="authoritative regulator mapping"):
		ProfessionalCategory("bad", "Bad category", "GB", True, None, None, True, False,
							 frozenset({VerificationDimension.PROFESSIONAL_REGISTRATION}))
	with pytest.raises(ValueError, match="require practising-licence verification"):
		ProfessionalCategory("bad", "Bad category", "GB", True, "reg", "Regulator", True, True,
							 frozenset({VerificationDimension.PROFESSIONAL_REGISTRATION}))


def test_category_registry_loads_trusted_config_and_rejects_demo_config(tmp_path):
	entry = {
		"code": "certificate-counsellor", "name": "Synthetic counselling certificate holder",
		"jurisdiction": "EXAMPLE", "regulated": False, "regulator_id": None,
		"regulator_name": None, "registration_required": False,
		"practising_licence_required": False,
		"required_dimensions": ["identity", "academic_qualification"],
	}
	config = tmp_path / "categories.json"
	config.write_text(json.dumps({"schema_version": 1, "categories": [entry]}), encoding="utf-8")
	registry = StaticProfessionalCategoryRegistry.from_json(config)
	assert registry.resolve("example", "CERTIFICATE-COUNSELLOR").regulated is False
	config.write_text(json.dumps({"schema_version": 1, "demonstration_only": True, "categories": [entry]}),
					  encoding="utf-8")
	with pytest.raises(ValueError, match="Demonstration category data"):
		StaticProfessionalCategoryRegistry.from_json(config)


def test_verification_wsgi_api_rejects_tenant_overrides_and_uses_monitor_scope():
	service = make_service()
	principals = {
		"submit": make_principal(PROFESSIONAL_VERIFICATION_SUBMIT_SCOPE),
		"monitor": make_principal(PROFESSIONAL_VERIFICATION_MONITOR_SCOPE),
	}
	app = create_wsgi_app(service, lambda token: principals[token])
	body = json.dumps({
		"contract_version": "v1", "subject_ref": "opaque-subject", "jurisdiction": "GB",
		"category_code": REGULATED_CATEGORY.code,
		"claims": [{"dimension": "professional_registration", "claim_ref": "registration",
			"issuer": "synthetic-regulator"}],
	}).encode("utf-8")

	def request(path, payload, token):
		status = []
		def start_response(value, _headers):
			status.append(value)
		environ = {
			"PATH_INFO": path, "REQUEST_METHOD": "POST", "CONTENT_TYPE": "application/json",
			"CONTENT_LENGTH": str(len(payload)), "HTTP_AUTHORIZATION": f"Bearer {token}",
			"wsgi.input": io.BytesIO(payload),
		}
		response = json.loads(b"".join(app(environ, start_response)))
		return status[0], response

	status, report = request("/v1/verifications", body, "submit")
	assert status.startswith("200")
	assert report["professional_category"]["regulator_id"] == "synthetic-regulator"
	assert report["overall_decision"] == "review_required"
	status, _ = request("/v1/verifications/monitor", body, "submit")
	assert status.startswith("403")
	spoofed = json.dumps({**json.loads(body), "tenant_id": "tenant-b"}).encode("utf-8")
	status, _ = request("/v1/verifications", spoofed, "submit")
	assert status.startswith("422")
	assert report["overall_decision"] == "review_required"


def test_python_sdk_decodes_verification_report_and_uses_monitor_route(monkeypatch):
	request = VerificationRequest("opaque-subject", "GB", REGULATED_CATEGORY.code, (
		ProfessionalClaim(VerificationDimension.PROFESSIONAL_REGISTRATION, "registration", "regulator"),
	))
	now = NOW.isoformat()
	response_payload = {
		"contract_version": "v1", "request_id": "synthetic-request", "subject_ref": "opaque-subject",
		"checked_at": now, "monitoring": True, "overall_decision": "pending_human_approval",
		"professional_category": {
			"code": REGULATED_CATEGORY.code, "name": REGULATED_CATEGORY.name,
			"jurisdiction": REGULATED_CATEGORY.jurisdiction, "regulated": True,
			"regulator_id": REGULATED_CATEGORY.regulator_id, "regulator_name": REGULATED_CATEGORY.regulator_name,
			"registration_required": True, "practising_licence_required": True,
			"required_dimensions": [dimension.value for dimension in REGULATED_CATEGORY.required_dimensions],
		},
		"results": [{
			"claim_ref": "registration", "dimension": "professional_registration", "status": "verified",
			"provider_id": "synthetic-provider", "checked_at": now, "reason_codes": [],
			"explanation": "Synthetic provider result", "expires_at": None, "evidence_refs": [],
			"risk_codes": [], "human_review_required": False, "provider_status": "verified",
		}],
	}
	captured = {}

	class FakeResponse:
		def __enter__(self):
			return self

		def __exit__(self, *_args):
			return False

		def read(self):
			return json.dumps(response_payload).encode("utf-8")

	def fake_urlopen(http_request, timeout):
		captured["url"] = http_request.full_url
		captured["body"] = json.loads(http_request.data)
		return FakeResponse()

	monkeypatch.setattr("pamha_core.client._urlopen_without_redirects", fake_urlopen)
	result = PAMHAClient("https://api.example.test", lambda: "short-lived-token").monitor_professional(request)
	assert captured["url"].endswith("/v1/verifications/monitor")
	assert captured["body"]["category_code"] == REGULATED_CATEGORY.code
	assert "tenant_id" not in captured["body"]
	assert result.monitoring
	assert result.results[0].status is VerificationStatus.VERIFIED