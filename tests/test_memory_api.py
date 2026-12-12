from __future__ import annotations

import io
import json
from datetime import datetime, timedelta, timezone

from pamha_core.integration import TenantPrincipal
from pamha_core.memory.api import MemoryService, create_wsgi_app
from pamha_core.state import (
	DATA_PURPOSE_LONGITUDINAL_STATE,
	STATE_ERASE_SCOPE,
	STATE_READ_SCOPE,
	STATE_REVOKE_SCOPE,
	STATE_WRITE_SCOPE,
	InMemoryStateRepository,
	LongitudinalStateModel,
)

TENANT = "tenant:memory"
SUBJECT = "subject:memory"
CONSENT = "consent:memory"


class Consent:
	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		return (
			tenant_id == TENANT
			and subject_ref == SUBJECT
			and consent_ref == CONSENT
			and purpose == DATA_PURPOSE_LONGITUDINAL_STATE
		)


def _principal():
	return TenantPrincipal(
		TENANT,
		"client:memory",
		frozenset({
			STATE_WRITE_SCOPE,
			STATE_READ_SCOPE,
			STATE_ERASE_SCOPE,
			STATE_REVOKE_SCOPE,
		}),
	)


def _call(app, path, body):
	encoded = json.dumps(body).encode("utf-8")
	captured = {}
	environ = {
		"PATH_INFO": path,
		"REQUEST_METHOD": "POST",
		"CONTENT_TYPE": "application/json",
		"CONTENT_LENGTH": str(len(encoded)),
		"HTTP_AUTHORIZATION": "Bearer valid",
		"wsgi.input": io.BytesIO(encoded),
	}

	def start_response(status, headers, exc_info=None):
		captured["status"] = status
		captured["headers"] = dict(headers)

	captured["body"] = json.loads(b"".join(app(environ, start_response)))
	return captured


def test_memory_is_a_separate_product_api_over_state_persistence():
	model = LongitudinalStateModel(Consent(), InMemoryStateRepository())
	app = create_wsgi_app(
		MemoryService(model),
		lambda token: _principal() if token == "valid" else None,
	)
	now = datetime.now(timezone.utc)
	recorded = _call(app, "/v1/memory/observations", {
		"subject_ref": SUBJECT,
		"consent_ref": CONSENT,
		"observation_id": "observation:memory-1",
		"key": "stress",
		"value_code": "moderate",
		"evidence_class": "direct_report",
		"source_ref": "source:memory-1",
		"observed_at": (now - timedelta(minutes=5)).isoformat(),
		"recorded_at": now.isoformat(),
		"methodology_version": "memory-method-v1",
	})

	assert recorded["status"].startswith("200")
	assert recorded["body"]["status"] == "recorded"

	snapshot = _call(app, "/v1/memory/snapshots", {
		"subject_ref": SUBJECT,
		"consent_ref": CONSENT,
		"limit": 100,
	})
	assert snapshot["status"].startswith("200")
	assert snapshot["body"]["history"][0]["observation_id"] == "observation:memory-1"
	assert snapshot["body"]["current"][0]["value_code"] == "moderate"


def test_memory_batch_recording_is_owned_by_memory_api():
	model = LongitudinalStateModel(Consent(), InMemoryStateRepository())
	app = create_wsgi_app(
		MemoryService(model),
		lambda token: _principal() if token == "valid" else None,
	)
	now = datetime.now(timezone.utc)
	recorded = _call(app, "/v1/memory/observations/batch", {
		"subject_ref": SUBJECT,
		"consent_ref": CONSENT,
		"observations": [
			{
				"observation_id": "observation:batch-1",
				"key": "sleep",
				"value_code": "good",
				"evidence_class": "direct_report",
				"source_ref": "source:batch-1",
				"observed_at": (now - timedelta(minutes=5)).isoformat(),
				"recorded_at": now.isoformat(),
				"methodology_version": "memory-method-v1",
			},
		],
	})
	assert recorded["status"].startswith("200")
	assert recorded["body"]["recorded"] == 1
	assert recorded["body"]["observation_ids"] == ["observation:batch-1"]


def test_memory_retraction_and_subject_deletion_are_product_operations():
	model = LongitudinalStateModel(Consent(), InMemoryStateRepository())
	app = create_wsgi_app(
		MemoryService(model),
		lambda token: _principal() if token == "valid" else None,
	)
	now = datetime.now(timezone.utc)
	_call(app, "/v1/memory/observations", {
		"subject_ref": SUBJECT,
		"consent_ref": CONSENT,
		"observation_id": "observation:memory-delete",
		"key": "mood",
		"value_code": "low",
		"evidence_class": "direct_report",
		"source_ref": "source:memory-delete",
		"observed_at": (now - timedelta(minutes=5)).isoformat(),
		"recorded_at": now.isoformat(),
		"methodology_version": "memory-method-v1",
	})
	retracted = _call(app, "/v1/memory/retractions", {
		"subject_ref": SUBJECT,
		"consent_ref": CONSENT,
		"event_id": "event:memory-retract",
		"observation_id": "observation:memory-delete",
		"reason": "withdrawn",
		"retracted_at": now.isoformat(),
	})
	assert retracted["body"]["status"] == "retracted"

	deleted = _call(app, "/v1/memory/subjects/delete", {
		"subject_ref": SUBJECT,
	})
	assert deleted["status"].startswith("200")
	assert deleted["body"]["status"] == "complete"
	assert deleted["body"]["deleted_records"] == 2
