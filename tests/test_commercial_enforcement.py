from __future__ import annotations

import io
import json
import uuid
from decimal import Decimal

from pamha_core.commercial import Plan
from pamha_core.commercial_enforcement import (
	CommercialEnforcementMiddleware,
	CommercialRoutePolicy,
)
from pamha_core.commercial_store import CreditReservation, PostgresCommercialStore
from pamha_core.integration import TenantPrincipal

TENANT = "tenant-commercial-test"


class Store(PostgresCommercialStore):
	def __init__(self):
		self.calls = []
		self.reservation = CreditReservation(uuid.uuid4(), "reserved", 5)

	def metering_settings(self, tenant_id):
		self.calls.append(("settings", tenant_id))
		return {
			"plan": Plan("startup", None, None, 10_000, None, True),
			"status": "active",
			"operation_weights": {
				"short_descriptive_insight": 3,
				"longitudinal_wellbeing_analysis": 10,
				"employer_insights_report_read": 3,
			},
			"input_pic_per_1000": Decimal("1"),
			"output_pic_per_1000": Decimal("4"),
			"monthly_credit_allowance": 10_000,
		}

	def reserve_credits(self, tenant_id, key, operation, credits, endpoint, *, subject_digest=None):
		self.calls.append((
			"reserve", tenant_id, key, operation, credits, endpoint, subject_digest,
		))
		return CreditReservation(
			self.reservation.event_id,
			self.reservation.status,
			credits,
		)

	def complete_usage(self, tenant_id, event_id, credits, input_tokens, output_tokens, **kwargs):
		self.calls.append((
			"complete", tenant_id, event_id, credits, input_tokens, output_tokens, kwargs,
		))

	def release_credits(self, tenant_id, event_id):
		self.calls.append(("release", tenant_id, event_id))


def _request(app, *, path="/v1/insights", method="POST", body=b"{}", headers=None):
	captured = {}
	environ = {
		"PATH_INFO": path,
		"REQUEST_METHOD": method,
		"CONTENT_TYPE": "application/json",
		"CONTENT_LENGTH": str(len(body)),
		"wsgi.input": io.BytesIO(body),
		"HTTP_AUTHORIZATION": "Bearer trusted-token",
		"HTTP_IDEMPOTENCY_KEY": "operation-123",
	}
	environ.update(headers or {})

	def start_response(status, response_headers, exc_info=None):
		captured["status"] = status
		captured["headers"] = dict(response_headers)

	captured["body"] = b"".join(app(environ, start_response))
	return captured


def _middleware(store, app=None, *, principal=None, policies=None, **kwargs):
	if app is None:
		def app(_environ, start_response):
			start_response("200 OK", [("Content-Type", "application/json")])
			return [b'{"input_tokens":50,"output_tokens":10,"result":"ok"}']
	return CommercialEnforcementMiddleware(
		app,
		store,
		lambda _token: principal or TenantPrincipal(
			TENANT, "api-caller", frozenset({"insights:generate"}),
		),
		policies or (CommercialRoutePolicy(
			"/v1/insights", "insights", "short_descriptive_insight",
			generation=True,
			input_token_estimator=lambda _data: 100,
			output_token_ceiling=lambda _data: 250,
		),),
		environment="production",
		**kwargs,
	)


def test_commercial_gateway_reserves_then_consumes_actual_token_usage():
	store = Store()
	app = _middleware(store)

	response = _request(app)

	assert response["status"].startswith("200 ")
	reserve, complete = store.calls[1], store.calls[2]
	assert reserve[1] == TENANT
	assert reserve[4] == 5
	assert complete[3:6] == (5, 50, 10)


def test_commercial_gateway_releases_reserved_credits_on_service_failure():
	store = Store()

	def failed_app(_environ, start_response):
		start_response("503 Service Unavailable", [])
		return [b'{"error":"unavailable"}']

	response = _request(_middleware(store, failed_app))

	assert response["status"].startswith("503 ")
	assert store.calls[-1][0] == "release"


def test_commercial_gateway_requires_idempotency_for_writes():
	store = Store()
	response = _request(
		_middleware(store),
		headers={"HTTP_IDEMPOTENCY_KEY": ""},
	)

	assert response["status"].startswith("422 ")
	assert not any(call[0] == "reserve" for call in store.calls)


def test_commercial_gateway_supports_insight_reads_without_correlation_header():
	store = Store()
	path = "/v1/enterprise-insights"
	app = _middleware(
		store,
		policies=(CommercialRoutePolicy(
			path, "employer_insights", "employer_insights_report_read",
		),),
	)

	response = _request(app, path=path, method="GET")

	assert response["status"].startswith("200 ")
	reservation = store.calls[1]
	assert reservation[2].startswith(path + ":")
	assert reservation[4] == 3
	assert store.calls[2][3] == 3


def test_commercial_gateway_fails_closed_for_unconfigured_routes():
	store = Store()
	response = _request(_middleware(store), path="/v1/unknown/run")

	assert response["status"].startswith("403 ")
	assert store.calls == []


def test_commercial_gateway_bypasses_public_catalogue_without_authentication():
	store = Store()
	response = _request(
		_middleware(store),
		path="/v1/capabilities",
		method="GET",
		headers={"HTTP_AUTHORIZATION": ""},
	)

	assert response["status"].startswith("200 ")
	assert store.calls == []


def test_commercial_gateway_binds_subject_digest_to_tenant_and_counts_only_success():
	store = Store()
	policy = CommercialRoutePolicy(
		"/v1/engines/longitudinal_intelligence/analyses",
		"longitudinal_analysis",
		"longitudinal_wellbeing_analysis",
		longitudinal=True,
		subject_ref=lambda data: data["subject_ref"],
	)
	app = _middleware(
		store,
		policies=(policy,),
		tenant_secret=lambda _tenant: b"tenant-secret-material-at-least-32-bytes",
	)
	response = _request(
		app,
		path="/v1/engines/longitudinal_intelligence/analyses",
		body=json.dumps({"subject_ref": "opaque-user"}).encode(),
	)

	assert response["status"].startswith("200 ")
	reservation = store.calls[1]
	assert reservation[1] == TENANT
	assert len(reservation[-1]) == 32
	assert store.calls[2][-1]["longitudinal_subject"] == (
		"opaque-user", b"tenant-secret-material-at-least-32-bytes",
	)


def test_commercial_gateway_rejects_replayed_idempotency_result():
	store = Store()
	store.reservation = CreditReservation(uuid.uuid4(), "consumed", 5)

	response = _request(_middleware(store))

	assert response["status"].startswith("409 ")
	assert not any(call[0] == "complete" for call in store.calls)


def test_developer_plan_is_blocked_on_live_routes():
	store = Store()
	original = store.metering_settings

	def developer_settings(tenant_id):
		result = original(tenant_id)
		result["plan"] = Plan("developer", None, None, 2_000, None, False)
		return result

	store.metering_settings = developer_settings
	response = _request(_middleware(store))

	assert response["status"].startswith("402 ")
	assert not any(call[0] == "reserve" for call in store.calls)

