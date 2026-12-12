import io
import json
from datetime import datetime, timezone

from pamha_core.integration import TenantPrincipal
from pamha_core.recommendations import (
	ContentCatalogService,
	CopingToolsService,
	ProfessionalHelpService,
	RecommendationAuditService,
	RecommendationFeedbackService,
	RecommendationPrivacyService,
	SQLiteRecommendationRepository,
	SupportGroupsService,
	SupportResourceDirectory,
	create_wsgi_app,
)
from pamha_core.recommendations.services import (
	DATA_PURPOSE_COPING,
	DATA_PURPOSE_FEEDBACK,
	DATA_PURPOSE_GRATITUDE,
	DATA_PURPOSE_GROUP_MEMBERSHIP,
	DATA_PURPOSE_JOURNAL,
)

TENANT = "tenant-api"
SUBJECT = "subject:api"
CONSENT = "consent:api"
SCOPES = frozenset({
	"recommendations:content:read", "recommendations:content:write",
	"recommendations:content:review", "recommendations:content:rights:review",
	"recommendations:content:source:verify", "recommendations:coping:read",
	"recommendations:coping:write", "recommendations:professionals:read",
	"recommendations:professionals:write", "recommendations:referrals:write",
	"recommendations:groups:read", "recommendations:groups:write",
	"recommendations:groups:moderate", "recommendations:feedback:write",
	"recommendations:privacy:erase", "recommendations:audit:read",
})


class Consent:
	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		return (
			tenant_id == TENANT and subject_ref == SUBJECT and consent_ref == CONSENT
			and purpose in {
				DATA_PURPOSE_COPING, DATA_PURPOSE_JOURNAL, DATA_PURPOSE_GRATITUDE,
				DATA_PURPOSE_GROUP_MEMBERSHIP, DATA_PURPOSE_FEEDBACK,
			}
		)


def build_app(tmp_path, max_request_bytes=262_144, resources=None):
	repository = SQLiteRecommendationRepository(tmp_path / "recommendations-api.sqlite")
	consent = Consent()
	principals = {
		"valid": TenantPrincipal(TENANT, "integration:api", SCOPES),
		"other": TenantPrincipal("tenant-other", "integration:other", SCOPES),
	}
	app = create_wsgi_app(
		ContentCatalogService(repository),
		CopingToolsService(repository, consent),
		ProfessionalHelpService(repository, consent),
		SupportGroupsService(repository, consent),
		RecommendationFeedbackService(repository, consent),
		lambda token: principals.get(token),
		max_request_bytes=max_request_bytes,
		audit=RecommendationAuditService(repository),
		privacy=RecommendationPrivacyService(repository),
		resources=resources,
	)
	return app, repository


def test_practical_resource_api_returns_service_unavailable_without_directory(tmp_path):
	app, _repository = build_app(tmp_path)
	query = "language=en&locale=en-GB&jurisdiction=GB&region=GB-ENG"
	status, body, _ = call(app, "/v1/recommendations/resources", query=query)
	assert status.startswith("503")
	assert body == {
		"status": "unavailable", "reason": "not_configured", "items": [],
	}


def test_practical_resource_api_returns_no_match_and_configured_matches(tmp_path):
	query = "language=en&locale=en-GB&jurisdiction=GB&region=GB-ENG"
	app, _repository = build_app(tmp_path, resources=SupportResourceDirectory())
	status, body, _ = call(app, "/v1/recommendations/resources", query=query)
	assert status.startswith("200")
	assert body == {
		"status": "no_match", "reason": "no_eligible_matches", "items": [],
	}

	record = {
		"resource_id": "api-support",
		"title": "Configured support",
		"description": "A configured test-only resource.",
		"category": "housing",
		"language": "en",
		"locale": "en-GB",
		"jurisdiction": "GB",
		"region": "GB-ENG",
		"cultural_contexts": [],
		"source": {"name": "Test authority", "reference": "source:test"},
		"verified_at": datetime.now(timezone.utc).isoformat(),
		"verification_status": "verified",
		"verification_ref": "check:test",
		"eligibility": {"status": "eligible", "criteria": []},
		"status": "active",
		"resource_url": "https://example.test/support",
	}
	app, _repository = build_app(
		tmp_path,
		resources=SupportResourceDirectory([record]),
	)
	status, body, _ = call(app, "/v1/recommendations/resources", query=query)
	assert status.startswith("200")
	assert body["status"] == "available"
	assert [item["resource_id"] for item in body["items"]] == ["api-support"]


def call(app, path, method="GET", body=None, query="", token="valid", content_type="application/json"):
	encoded = json.dumps(body).encode() if body is not None else b""
	statuses = []
	headers = []

	def start_response(status, response_headers):
		statuses.append(status)
		headers.extend(response_headers)

	environ = {
		"PATH_INFO": path, "QUERY_STRING": query, "REQUEST_METHOD": method,
		"CONTENT_TYPE": content_type, "CONTENT_LENGTH": str(len(encoded)),
		"HTTP_AUTHORIZATION": f"Bearer {token}", "wsgi.input": io.BytesIO(encoded),
	}
	response = json.loads(b"".join(app(environ, start_response)))
	return statuses[0], response, headers


def test_wsgi_api_auth_consent_journal_privacy_and_audit(tmp_path):
	app, repository = build_app(tmp_path)
	status, body, _ = call(app, "/v1/recommendations/coping/journal", "POST", {
		"subject_ref": SUBJECT, "consent_ref": CONSENT,
		"entry": {"title": "Synthetic", "text": "Private test-only journal content."},
	})
	assert status.startswith("201")
	entry_id = body["entry_id"]
	assert body["record_version"] == 1

	status, body, _ = call(
		app, "/v1/recommendations/coping/journal", query=f"subject_ref={SUBJECT}&consent_ref={CONSENT}",
	)
	assert status.startswith("200") and body["entries"][0]["entry_id"] == entry_id
	status, body, _ = call(
		app, f"/v1/recommendations/coping/journal/{entry_id}",
		query=f"subject_ref={SUBJECT}&consent_ref={CONSENT}",
	)
	assert status.startswith("200") and body["text"] == "Private test-only journal content."

	status, _body, _ = call(app, "/v1/recommendations/coping/journal", "POST", {
		"subject_ref": SUBJECT, "consent_ref": "revoked",
		"entry": {"text": "must not persist"},
	})
	assert status.startswith("403")
	status, _body, headers = call(app, "/v1/recommendations/coping/journal", "GET", token="bad")
	assert status.startswith("401")
	assert any(key == "Cache-Control" and value == "no-store" for key, value in headers)

	status, body, _ = call(app, "/v1/recommendations/audit", query="limit=10")
	assert status.startswith("200")
	assert body["events"][0]["event_type"] == "created"
	assert "Private test-only journal content." not in json.dumps(body)

	status, body, _ = call(
		app, "/v1/recommendations/privacy", "POST", {"subject_ref": SUBJECT},
	)
	assert status.startswith("200") and body["deleted_records"] == 1
	assert repository.list(TENANT, "journal_entry", owner_ref=SUBJECT) == ()


def test_wsgi_api_liveness_and_request_id_headers(tmp_path):
	app, _repository = build_app(tmp_path)

	def call_health(request_id):
		statuses = []
		headers = []

		def start_response(status, response_headers):
			statuses.append(status)
			headers.extend(response_headers)

		body = b"".join(app({
			"PATH_INFO": "/v1/health", "REQUEST_METHOD": "GET",
			"HTTP_X_REQUEST_ID": request_id,
		}, start_response))
		return statuses[0], json.loads(body), dict(headers)

	status, body, headers = call_health("trace-id-123")
	assert status.startswith("200")
	assert body == {"status": "ok", "check": "liveness"}
	assert headers["X-Request-ID"] == "trace-id-123"

	status, _body, headers = call_health("invalid request id")
	assert status.startswith("200")
	assert headers["X-Request-ID"] != "invalid request id"
	assert headers["X-Request-ID"].isalnum()


def test_api_content_version_gates_and_request_bounds(tmp_path):
	app, _repository = build_app(tmp_path)
	content = {
		"content_id": "api-content",
		"title": "Synthetic API content",
		"description": "No real resource or clinical evidence.",
		"category": "mental_health_education", "format": "article",
		"author_or_organisation": "Synthetic test source",
		"source_ref": "source:api", "source_verification_status": "pending",
		"resource_ref": "catalog:opaque", "language": "en",
		"age_suitability": ["adults"], "licence": {"name": "synthetic"},
		"permissions": {"commercial_use": True, "platform_delivery": True},
		"editorial_review_status": "approved", "accessibility": {},
	}
	status, record, _ = call(
		app, "/v1/recommendations/content", "POST", {"content": content},
	)
	assert status.startswith("201")
	assert record["status"] == "draft"
	status, response, _ = call(app, "/v1/recommendations/content", query="q=Synthetic")
	assert status.startswith("200") and response["items"] == []

	status, response, _ = call(
		app, "/v1/recommendations/content/api-content", "PUT",
		{"expected_version": 1, "content": content},
	)
	assert status.startswith("200") and response["status"] == "draft"
	status, response, _ = call(
		app, "/v1/recommendations/content", "POST", {"unexpected": True},
	)
	assert status.startswith("422")

	status, _response, _ = call(
		app, "/v1/recommendations/content", "POST", {}, content_type="text/plain",
	)
	assert status.startswith("415")

	large_body = b"x" * 10
	app, _ = build_app(tmp_path, max_request_bytes=9)
	statuses = []

	def start_response(status, _headers):
		statuses.append(status)

	response = b"".join(app({
		"PATH_INFO": "/v1/recommendations/content", "REQUEST_METHOD": "POST",
		"CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(large_body)),
		"HTTP_AUTHORIZATION": "Bearer valid", "wsgi.input": io.BytesIO(large_body),
	}, start_response))
	assert statuses[0].startswith("413")
	assert json.loads(response)["error"] == "request_too_large"


def test_wsgi_api_tenant_mismatch_does_not_read_another_tenant(tmp_path):
	app, repository = build_app(tmp_path)
	status, _, _ = call(
		app, "/v1/recommendations/coping/journal", "POST", {
			"subject_ref": SUBJECT, "consent_ref": CONSENT,
			"entry": {"text": "belongs to tenant-api"},
		},
	)
	assert status.startswith("201")
	status, _, _ = call(
		app, "/v1/recommendations/coping/journal",
		query=f"subject_ref={SUBJECT}&consent_ref={CONSENT}", token="other",
	)
	assert status.startswith("403")
	assert repository.list(TENANT, "journal_entry", owner_ref=SUBJECT)


def test_private_history_rejects_bulk_page_over_100_records(tmp_path):
	app, _repository = build_app(tmp_path)
	status, body, _ = call(
		app, "/v1/recommendations/coping/journal",
		query=f"subject_ref={SUBJECT}&consent_ref={CONSENT}&limit=101",
	)
	assert status.startswith("422")
	assert body["error"] == "invalid_request"


def test_recommendations_api_applies_default_tenant_rate_limit(tmp_path):
	app, _repository = build_app(tmp_path)
	for _ in range(120):
		status, _, _ = call(app, "/v1/recommendations/audit")
		assert status.startswith("200")
	status, body, headers = call(app, "/v1/recommendations/audit")
	assert status.startswith("429")
	assert body["error"] == "rate_limited"
	assert ("Retry-After", "60") in headers


def test_wsgi_api_feedback_is_consent_gated_and_distinct_from_effectiveness(tmp_path):
	app, repository = build_app(tmp_path)
	feedback = {
		"feedback_id": "feedback:api",
		"recommendation_id": "recommendation:opaque",
		"user_reference": SUBJECT,
		"feedback_type": "helpful",
		"engagement_status": "completed",
		"user_reported_usefulness": True,
		"user_reported_experience": "positive",
		"feedback_timestamp": datetime.now(timezone.utc).isoformat(),
		"consent_status": True,
	}
	status, body, _ = call(
		app, "/v1/recommendations/feedback", "POST",
		{"consent_ref": CONSENT, "feedback": feedback},
	)
	assert status.startswith("201")
	assert body["feedback_id"] == feedback["feedback_id"]
	assert body["user_reported_usefulness"] is True
	assert "clinical_effectiveness" not in body
	assert len(repository.list(TENANT, "recommendation_feedback", owner_ref=SUBJECT)) == 1

	status, _, _ = call(
		app, "/v1/recommendations/feedback", "POST",
		{"consent_ref": "revoked", "feedback": feedback},
	)
	assert status.startswith("403")
