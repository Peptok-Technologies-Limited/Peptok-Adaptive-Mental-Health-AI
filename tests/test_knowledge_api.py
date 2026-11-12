from __future__ import annotations

import base64
import io
import json
from datetime import date

from test_knowledge_repository import (
	DOCUMENT,
	KNOWLEDGE_DIR,
	item_metadata,
	source,
)

from pamha_core.integration import TenantPrincipal
from pamha_core.knowledge.api import create_wsgi_app
from pamha_core.knowledge.repository import KnowledgeRepository
from pamha_core.recommendations.rate_limit import SlidingWindowTenantRateLimiter

TENANT = "tenant-api"


def build_app(tmp_path, *, rate_limiter=None):
	repository = KnowledgeRepository(
		tmp_path / "knowledge.sqlite", tmp_path / "documents", KNOWLEDGE_DIR,
	)
	principal = TenantPrincipal(
		TENANT, "integration-client",
		frozenset({"knowledge:read", "knowledge:admin", "knowledge:review"}),
	)
	app = create_wsgi_app(
		repository,
		lambda token: principal if token == "valid" else None,
		rate_limiter=rate_limiter,
	)
	return app, repository


def call(app, path, method="GET", body=None, token="valid", content_type="application/json"):
	encoded = json.dumps(body).encode("utf-8") if body is not None else b""
	statuses = []
	headers = []

	def start_response(status, response_headers):
		statuses.append(status)
		headers.extend(response_headers)

	environ = {
		"PATH_INFO": path, "REQUEST_METHOD": method,
		"CONTENT_TYPE": content_type, "CONTENT_LENGTH": str(len(encoded)),
		"HTTP_AUTHORIZATION": f"Bearer {token}", "wsgi.input": io.BytesIO(encoded),
	}
	response = json.loads(b"".join(app(environ, start_response)))
	return statuses[0], response, headers


def test_knowledge_api_auth_scope_registration_review_and_search(tmp_path):
	app, repo = build_app(tmp_path)
	status, _, _ = call(app, "/v1/knowledge/domains", token="invalid")
	assert status.startswith("401")
	status, response, _ = call(app, "/v1/knowledge/domains")
	assert status.startswith("200")
	assert len(response["domains"]) == 20

	source_data = source()
	status, _, _ = call(app, "/v1/admin/knowledge/sources", "POST", {
		**source_data, "tenant_id": "spoofed",
	})
	assert status.startswith("422")
	status, body, _ = call(
		app, "/v1/admin/knowledge/sources", "POST", source_data,
	)
	assert status.startswith("201")
	assert body["review_status"] == "pending"
	status, body, _ = call(app, "/v1/admin/knowledge/documents", "POST", {
		"source_id": source_data["source_id"], "file_name": "payload.exe",
		"content_base64": base64.b64encode(b"not executable").decode("ascii"),
		"item_metadata": item_metadata(),
	})
	assert status.startswith("422")
	assert body["error"] == "invalid_request"

	status, _, _ = call(app, "/v1/admin/knowledge/source-review", "POST", {
		"source_id": source_data["source_id"], "decision": "approved",
		"reviewer_role": "qualified reviewer", "reviewed_on": date.today().isoformat(),
		"clinical_review_status": "approved",
	})
	assert status.startswith("200")
	status, uploaded, _ = call(app, "/v1/admin/knowledge/documents", "POST", {
		"source_id": source_data["source_id"], "file_name": "reference.txt",
		"content_base64": base64.b64encode(DOCUMENT).decode("ascii"),
		"item_metadata": item_metadata(),
	})
	assert status.startswith("202")
	item_id = uploaded["item_ids"][0]
	status, _, _ = call(app, "/v1/admin/knowledge/item-review", "POST", {
		"item_id": item_id, "decision": "approved",
		"reviewer_role": "qualified reviewer", "reviewed_on": date.today().isoformat(),
		"clinical_review_status": "approved",
	})
	assert status.startswith("200")

	status, response, _ = call(app, "/v1/knowledge/search", "POST", {"query": "sleep"})
	assert status.startswith("200")
	assert response["results"][0]["source"]["source_id"] == source_data["source_id"]
	assert "rights_review" not in response["results"][0]["source"]
	assert repo.audit_events(TENANT, entity_type="retrieval")


def test_knowledge_api_separates_admin_and_redistribution_scopes(tmp_path):
	app, _ = build_app(tmp_path)
	principal = TenantPrincipal(TENANT, "reader", frozenset({"knowledge:read"}))
	app = create_wsgi_app(
		KnowledgeRepository(tmp_path / "scope.sqlite", tmp_path / "docs", KNOWLEDGE_DIR),
		lambda _token: principal,
	)
	status, _, _ = call(app, "/v1/admin/knowledge/sources", "GET")
	assert status.startswith("403")
	status, _, _ = call(
		app, "/v1/knowledge/search", "POST",
		{"query": "sleep", "purpose": "third_party"},
	)
	assert status.startswith("403")


def test_knowledge_api_source_update_requires_review(tmp_path):
	app, _ = build_app(tmp_path)
	source_data = source()
	status, _, _ = call(app, "/v1/admin/knowledge/sources", "POST", source_data)
	assert status.startswith("201")
	status, response, _ = call(app, "/v1/admin/knowledge/source-update", "POST", {
		"source_id": source_data["source_id"],
		"metadata": {"title": "Updated synthetic source"},
	})
	assert status.startswith("202")
	assert response["record_version"] == "2"
	assert response["review_status"] == "pending"


def test_knowledge_api_rate_limit_and_rag_unavailable(tmp_path):
	limiter = SlidingWindowTenantRateLimiter(max_requests=1)
	app, _ = build_app(tmp_path, rate_limiter=limiter)
	status, _, _ = call(app, "/v1/knowledge/domains")
	assert status.startswith("200")
	status, _, headers = call(app, "/v1/knowledge/domains")
	assert status.startswith("429")
	assert ("Retry-After", "60") in headers
