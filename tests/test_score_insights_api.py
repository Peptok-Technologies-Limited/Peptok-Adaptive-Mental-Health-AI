import io
import json
from datetime import datetime, timezone

from pamha_core.client import PAMHAClient
from pamha_core.insights import (
	InsightRequest,
	WellbeingInsightEngine,
)
from pamha_core.insights.api import create_wsgi_app as create_insights_app
from pamha_core.insights.contracts import DATA_PURPOSE_WELLBEING_INSIGHTS
from pamha_core.insights.service import INSIGHT_GENERATE_SCOPE, WellbeingInsightService
from pamha_core.integration import TenantPrincipal
from pamha_core.score import (
	WellbeingScoreEngine,
	WellbeingScoreRequest,
)
from pamha_core.score.api import create_wsgi_app as create_score_app
from pamha_core.score.contracts import DATA_PURPOSE_WELLBEING_SCORE
from pamha_core.score.service import (
	SCORE_CALCULATE_SCOPE,
	SCORE_HISTORY_DELETE_SCOPE,
	SCORE_HISTORY_READ_SCOPE,
	WellbeingScoreService,
)
from pamha_core.score.storage import SQLiteScoreRepository


class ConsentVerifier:
	def __init__(self, purposes):
		self.purposes = set(purposes)

	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		return consent_ref == "synthetic-consent" and purpose in self.purposes


def _call(app, path, payload, token="token"):
	body = json.dumps(payload).encode("utf-8")
	statuses = []
	def start_response(status, _headers):
		statuses.append(status)
	environ = {
		"PATH_INFO": path, "REQUEST_METHOD": "POST", "CONTENT_TYPE": "application/json",
		"CONTENT_LENGTH": str(len(body)), "HTTP_AUTHORIZATION": f"Bearer {token}",
		"wsgi.input": io.BytesIO(body),
	}
	response = json.loads(b"".join(app(environ, start_response)))
	return statuses[0], response


def test_score_api_consent_tenant_history_and_deletion_scopes(tmp_path):
	consent = ConsentVerifier({DATA_PURPOSE_WELLBEING_SCORE})
	service = WellbeingScoreService(WellbeingScoreEngine(),
									SQLiteScoreRepository(tmp_path / "scores.sqlite"), consent)
	principal = TenantPrincipal("tenant-a", "synthetic-integration", frozenset({
		SCORE_CALCULATE_SCOPE, SCORE_HISTORY_READ_SCOPE, SCORE_HISTORY_DELETE_SCOPE,
	}))
	app = create_score_app(service, lambda _token: principal)
	base = {
		"contract_version": "v1", "subject_ref": "synthetic-subject",
		"consent_ref": "synthetic-consent", "as_of": "2026-11-08T12:00:00+00:00",
		"period_days": 7, "observations": [
			{"observation_id": "mood", "indicator_code": "mood_valence", "value": 4,
			 "observed_at": "2026-11-08T09:00:00+00:00", "origin": "direct_report"},
		],
	}
	status, report = _call(app, "/v1/scores/calculate", base)
	assert status.startswith("200")
	assert report["status"] == "insufficient_data" and report["overall_score"] is None
	status, _ = _call(app, "/v1/scores/calculate", {**base, "tenant_id": "tenant-b"})
	assert status.startswith("422")
	status, _ = _call(app, "/v1/scores/history", {
		"subject_ref": "synthetic-subject", "consent_ref": "synthetic-consent",
	})
	assert status.startswith("200")
	consent.purposes.clear()
	status, _ = _call(app, "/v1/scores/history", {
		"subject_ref": "synthetic-subject", "consent_ref": "synthetic-consent",
	})
	assert status.startswith("403")
	status, deleted = _call(app, "/v1/scores/history/delete", {"subject_ref": "synthetic-subject"})
	assert status.startswith("200") and deleted["deleted_scores"] == 1


def test_insights_api_requires_consent_and_returns_non_diagnostic_report():
	consent = ConsentVerifier({DATA_PURPOSE_WELLBEING_INSIGHTS})
	service = WellbeingInsightService(WellbeingInsightEngine(), consent)
	principal = TenantPrincipal("tenant-a", "synthetic-integration", frozenset({INSIGHT_GENERATE_SCOPE}))
	app = create_insights_app(service, lambda _token: principal)
	observations = [{
		"observation_id": f"stress-{day}", "indicator_code": "stress_level",
		"value": 1, "observed_at": f"2026-11-{day:02d}T09:00:00+00:00", "origin": "direct_report",
	} for day in range(2, 9)]
	base = {
		"contract_version": "v1", "subject_ref": "synthetic-subject", "consent_ref": "synthetic-consent",
		"as_of": "2026-11-08T12:00:00+00:00", "period_days": 7, "observations": observations,
	}
	status, report = _call(app, "/v1/insights/generate", base)
	assert status.startswith("200")
	assert report["subject_ref"] == "synthetic-subject"
	assert all("diagnosis" not in item["observation"].lower() for item in report["insights"])
	status, _ = _call(app, "/v1/insights/generate", {**base, "tenant_id": "tenant-b"})
	assert status.startswith("422")


def test_api_rate_limit_and_duplicate_json_key_rejection():
	consent = ConsentVerifier({DATA_PURPOSE_WELLBEING_INSIGHTS})
	service = WellbeingInsightService(WellbeingInsightEngine(), consent)
	principal = TenantPrincipal("tenant-a", "synthetic-integration", frozenset({INSIGHT_GENERATE_SCOPE}))
	app = create_insights_app(service, lambda _token: principal)
	payload = b'{"contract_version":"v1","contract_version":"v1"}'

	def post(raw_body):
		statuses = []
		def start_response(status, _headers):
			statuses.append(status)
		environ = {
			"PATH_INFO": "/v1/insights/generate", "REQUEST_METHOD": "POST",
			"CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(raw_body)),
			"HTTP_AUTHORIZATION": "Bearer token", "wsgi.input": io.BytesIO(raw_body),
		}
		b"".join(app(environ, start_response))
		return statuses[0]

	assert post(payload).startswith("422")
	for _ in range(119):
		assert post(b"{}").startswith("422")
	assert post(b"{}").startswith("429")


def test_client_decodes_score_and_insight_reports(monkeypatch):
	now = "2026-11-08T12:00:00+00:00"
	score_payload = {
		"contract_version": "v1", "score_id": "synthetic-score", "tenant_id": "tenant-a",
		"subject_ref": "synthetic-subject",
		"consent_ref": "synthetic-consent", "status": "insufficient_data", "overall_score": None,
		"dimensions": [], "period_start": now, "period_end": now, "period_days": 7,
		"observed_indicators": 1, "expected_indicators": 13, "observation_days": 1,
		"data_coverage": 1 / 13, "temporal_coverage": 1 / 7, "coverage_confidence": 1 / 91,
		"excluded_non_self_report_count": 0, "methodology_version": "provisional-self-report-v1",
		"calculated_at": now, "previous_score_id": None, "previous_overall_score": None,
		"overall_change": None,
	}
	insight_payload = {
		"contract_version": "v1", "report_id": "synthetic-report", "tenant_id": "tenant-a",
		"subject_ref": "synthetic-subject",
		"period_start": now, "period_end": now, "observed_days": 1, "expected_days": 7,
		"data_coverage": 1 / 7, "excluded_non_self_report_count": 0,
		"methodology_version": "evidence-trends-v1", "generated_at": now, "insights": [],
	}
	calls = []

	class FakeResponse:
		def __init__(self, payload):
			self.payload = payload
		def __enter__(self):
			return self
		def __exit__(self, *_args):
			return False
		def read(self):
			return json.dumps(self.payload).encode("utf-8")

	def fake_urlopen(request, timeout):
		calls.append((request.full_url, json.loads(request.data)))
		return FakeResponse(score_payload if "scores" in request.full_url else insight_payload)

	monkeypatch.setattr("pamha_core.client._urlopen_without_redirects", fake_urlopen)
	client = PAMHAClient("https://api.example.test", lambda: "short-lived-token")
	score = client.calculate_score(WellbeingScoreRequest(
		"synthetic-subject", "synthetic-consent", datetime(2026, 11, 8, 12, tzinfo=timezone.utc), 7, ()))
	insight = client.generate_insights(InsightRequest(
		"synthetic-subject", "synthetic-consent", datetime(2026, 11, 8, 12, tzinfo=timezone.utc), 7, ()))
	assert score.overall_score is None
	assert insight.report_id == "synthetic-report"
	assert all("tenant_id" not in payload for _url, payload in calls)