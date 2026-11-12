from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import pytest
from jsonschema import validate
from privacy_fixtures import register_synthetic_privacy_activity

from pamha_core.data import DatasetRegistry
from pamha_core.data.privacy import validate_privacy_activity

SUBJECT_TOKEN = "a" * 64


def _evidence(tmp_path, name="privacy-evidence.txt"):
	path = tmp_path / name
	path.write_text("Synthetic privacy workflow evidence.", encoding="utf-8")
	return path, hashlib.sha256(path.read_bytes()).hexdigest()


def test_personal_data_snapshot_requires_consent_for_subject_token(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="privacy-test")
	activity_id = register_synthetic_privacy_activity(registry, personal_data=True)
	with pytest.raises(ValueError, match="Required consent is missing or withdrawn"):
		registry.privacy_activity_snapshot(activity_id, subject_tokens=[SUBJECT_TOKEN])

	evidence_path, evidence_hash = _evidence(tmp_path)
	registry.record_data_subject_consent(
		activity_id, SUBJECT_TOKEN, purpose="synthetic test processing", status="granted",
		recorded_at=date.today().isoformat(), reviewer="Synthetic privacy reviewer",
		evidence_ref=str(evidence_path), evidence_sha256=evidence_hash,
	)
	snapshot = registry.privacy_activity_snapshot(activity_id, subject_tokens=[SUBJECT_TOKEN])
	assert snapshot["consent_statuses"] == {SUBJECT_TOKEN: "granted"}

	registry.record_data_subject_consent(
		activity_id, SUBJECT_TOKEN, purpose="synthetic test processing", status="withdrawn",
		recorded_at=date.today().isoformat(), reviewer="Synthetic privacy reviewer",
		evidence_ref=str(evidence_path), evidence_sha256=evidence_hash,
	)
	with pytest.raises(ValueError, match="Required consent is missing or withdrawn"):
		registry.privacy_activity_snapshot(activity_id, subject_tokens=[SUBJECT_TOKEN])


def test_erasure_request_is_audited_and_blocks_reuse(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="privacy-test")
	activity_id = register_synthetic_privacy_activity(registry, personal_data=True)
	evidence_path, evidence_hash = _evidence(tmp_path)
	registry.record_data_subject_consent(
		activity_id, SUBJECT_TOKEN, purpose="synthetic test processing", status="granted",
		recorded_at=date.today().isoformat(), reviewer="Synthetic privacy reviewer",
		evidence_ref=str(evidence_path), evidence_sha256=evidence_hash,
	)
	request_id = registry.record_data_subject_request(
		activity_id, SUBJECT_TOKEN, "erasure", status="received",
		updated_at=date.today().isoformat(), updated_by="Synthetic request handler",
		evidence_ref=str(evidence_path), evidence_sha256=evidence_hash,
	)
	with pytest.raises(PermissionError, match="Unresolved data-subject request"):
		registry.privacy_activity_snapshot(activity_id, subject_tokens=[SUBJECT_TOKEN])
	with pytest.raises(ValueError, match="advance one step"):
		registry.update_data_subject_request(
			request_id, status="completed", updated_at=date.today().isoformat(),
			updated_by="Synthetic request handler", evidence_ref=str(evidence_path),
			evidence_sha256=evidence_hash,
		)

	for status in ("identity_verified", "in_progress", "completed"):
		registry.update_data_subject_request(
			request_id, status=status, updated_at=date.today().isoformat(),
			updated_by="Synthetic request handler", evidence_ref=str(evidence_path),
			evidence_sha256=evidence_hash,
		)
	history = registry.data_subject_request_history(request_id)
	assert [event["status"] for event in history] == [
		"received", "identity_verified", "in_progress", "completed",
	]
	assert all(event["evidence_sha256"] == evidence_hash for event in history)
	with pytest.raises(PermissionError, match="Completed erasure"):
		registry.privacy_activity_snapshot(activity_id, subject_tokens=[SUBJECT_TOKEN])


def test_privacy_activity_requires_a_jurisdiction_assessment_and_basis(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="privacy-test")
	activity_id = register_synthetic_privacy_activity(registry, personal_data=True)
	record = registry.privacy_activity_snapshot(activity_id)["record"]
	schema_path = Path(__file__).parents[1] / "configs" / "privacy-activity.schema.json"
	validate(record, json.loads(schema_path.read_text(encoding="utf-8")))
	record["jurisdictions"].append("EU_GDPR")
	record["jurisdiction_assessments"]["EU_GDPR"] = {
		"status": "not_applicable",
		"rationale": "The synthetic test activity is not in the EU.",
		"reviewed_by": "Synthetic privacy reviewer",
	}
	validate_privacy_activity(record)

	record["jurisdictions"].remove("EU_GDPR")
	record["jurisdiction_assessments"].pop("EU_GDPR")
	record["jurisdiction_assessments"] = {}
	with pytest.raises(ValueError, match="Every jurisdiction requires"):
		validate_privacy_activity(record)

	record = registry.privacy_activity_snapshot(activity_id)["record"]
	record["legal_basis_by_jurisdiction"] = {}
	with pytest.raises(ValueError, match="legal-basis assessment is required"):
		validate_privacy_activity(record)


def test_privacy_activity_retention_expiry_blocks_use(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="privacy-test")
	activity_id = register_synthetic_privacy_activity(registry)
	record = registry.privacy_activity_snapshot(activity_id)["record"]
	record["retention"]["effective_from"] = "2020-01-01"
	record["retention"]["period_days"] = 1
	evidence_path, evidence_hash = _evidence(tmp_path)
	registry.record_privacy_activity(
		activity_id, record, reviewer="Synthetic privacy reviewer",
		reviewed_at=date.today().isoformat(), evidence_ref=str(evidence_path),
		evidence_sha256=evidence_hash,
	)
	with pytest.raises(ValueError, match="retention period has expired"):
		registry.privacy_activity_snapshot(activity_id)


def test_revoking_privacy_activity_blocks_linked_sources_and_is_audited(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="privacy-test")
	activity_id = register_synthetic_privacy_activity(registry)
	record = registry.privacy_activity_snapshot(activity_id)["record"]
	evidence_path, evidence_hash = _evidence(tmp_path)
	revision = registry.revoke_privacy_activity(
		activity_id, reviewer="Synthetic privacy reviewer",
		reviewed_at=date.today().isoformat(), reason="Synthetic test suspension.",
		evidence_ref=str(evidence_path), evidence_sha256=evidence_hash,
	)
	assert revision == 2
	with pytest.raises(ValueError, match="No approved privacy activity record"):
		registry.privacy_activity_snapshot(activity_id)
	history = registry.privacy_activity_history(activity_id)
	assert [item["status"] for item in history] == ["approved", "revoked"]
	assert history[-1]["status_reason"] == "Synthetic test suspension."

	revision = registry.record_privacy_activity(
		activity_id, record, reviewer="Synthetic privacy reviewer",
		reviewed_at=date.today().isoformat(), evidence_ref=str(evidence_path),
		evidence_sha256=evidence_hash,
	)
	assert revision == 3
	assert registry.privacy_activity_snapshot(activity_id)["status"] == "approved"


def test_privacy_evidence_checksum_is_verified(tmp_path):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="privacy-test")
	activity_id = register_synthetic_privacy_activity(registry)
	record = registry.privacy_activity_snapshot(activity_id)["record"]
	evidence_path, _ = _evidence(tmp_path)
	with pytest.raises(ValueError, match="Evidence checksum"):
		registry.record_privacy_activity(
			"synthetic-checksum-activity", record, reviewer="Synthetic reviewer",
			reviewed_at=date.today().isoformat(), evidence_ref=str(evidence_path),
			evidence_sha256="0" * 64,
		)
