from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pamha_core.data.governance.retention import (
	DataRetentionPolicy,
	verify_subject_deletion,
)
from pamha_core.recommendations.services import CopingToolsService

CONFIG = Path(__file__).parents[1] / "configs" / "data-retention-policy.example.json"


def test_proposed_retention_policy_does_not_schedule_deletion():
	policy = DataRetentionPolicy.from_file(CONFIG, environment="production")

	assert policy.status == "proposed"
	assert policy.active_account_max_age_days("user_generated_content") is None
	assert policy.inactive_account_grace_days("user_generated_content") is None
	assert policy.expiry_at("user_generated_content") is None
	assert policy.backups.status == "proposed"
	assert policy.backups.retention_days == 30
	assert not policy.backups.purge_expired
	assert policy.backups.restore_tombstones_before_service


def test_approved_retention_policy_calculates_configured_expiry(tmp_path):
	payload = json.loads(CONFIG.read_text(encoding="utf-8"))
	production = payload["environments"]["production"]
	production["status"] = "approved"
	production["data_categories"]["user_generated_content"] = {
		"active_account_max_age_days": 14,
		"inactive_account_grace_days": 30,
	}
	production["backups"]["status"] = "approved"
	production["backups"]["purge_expired"] = True
	config_path = tmp_path / "retention.json"
	config_path.write_text(json.dumps(payload), encoding="utf-8")
	policy = DataRetentionPolicy.from_file(config_path, environment="production")
	created_at = datetime(2026, 1, 1, tzinfo=timezone.utc)

	assert policy.active_account_max_age_days("user_generated_content") == 14
	assert policy.inactive_account_grace_days("user_generated_content") == 30
	assert policy.expiry_at(
		"user_generated_content", created_at=created_at,
	) == datetime(2026, 1, 15, tzinfo=timezone.utc)


def test_invalid_retention_periods_and_unapproved_backup_purge_fail_closed(tmp_path):
	payload = json.loads(CONFIG.read_text(encoding="utf-8"))
	production = payload["environments"]["production"]
	production["data_categories"]["user_generated_content"][
		"active_account_max_age_days"
	] = True
	config_path = tmp_path / "retention.json"
	config_path.write_text(json.dumps(payload), encoding="utf-8")

	with pytest.raises(ValueError, match="positive integer"):
		DataRetentionPolicy.from_file(config_path, environment="production")

	payload = json.loads(CONFIG.read_text(encoding="utf-8"))
	production = payload["environments"]["production"]
	production["backups"]["purge_expired"] = True
	config_path.write_text(json.dumps(payload), encoding="utf-8")

	with pytest.raises(ValueError, match="Proposed backup retention"):
		DataRetentionPolicy.from_file(config_path, environment="production")


def test_user_content_has_no_implicit_expiry_without_an_approved_policy(monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "testing")
	service = CopingToolsService(object(), object(), default_retention_days=None)

	assert service._expiry() is None


def test_production_service_requires_a_matching_retention_policy(monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")
	with pytest.raises(RuntimeError, match="retention policy is required"):
		CopingToolsService(object(), object(), default_retention_days=None)


def test_production_service_requires_approved_matching_policy(tmp_path, monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")
	payload = json.loads(CONFIG.read_text(encoding="utf-8"))
	production = payload["environments"]["production"]
	production["status"] = "approved"
	production["backups"]["status"] = "approved"
	production["backups"]["purge_expired"] = True
	config_path = tmp_path / "retention.json"
	config_path.write_text(json.dumps(payload), encoding="utf-8")
	policy = DataRetentionPolicy.from_file(config_path, environment="production")

	service = CopingToolsService(
		object(), object(), default_retention_days=None, retention_policy=policy,
	)

	assert service._expiry() is None


def test_production_service_rejects_proposed_or_wrong_environment_policy(monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")
	proposed = DataRetentionPolicy.from_file(CONFIG, environment="production")
	with pytest.raises(RuntimeError, match="approved retention policy"):
		CopingToolsService(object(), object(), retention_policy=proposed)

	with pytest.raises(RuntimeError, match="environment does not match"):
		CopingToolsService(
			object(),
			object(),
			retention_policy=DataRetentionPolicy.from_file(CONFIG, environment="staging"),
		)


@pytest.mark.parametrize(
	"states, complete",
	[
		((False, False), True),
		((False, True), False),
		((False, None), False),
	],
)
def test_deletion_verification_requires_every_target_to_confirm_absence(states, complete):
	class Target:
		def __init__(self, name, presence):
			self.name = name
			self.presence = presence

		def contains_subject(self, tenant_id, subject_ref):
			assert tenant_id == "tenant-a"
			assert subject_ref == "opaque-subject"
			return self.presence

	report = verify_subject_deletion(
		"tenant-a",
		"opaque-subject",
		[Target("recommendations", states[0]), Target("scores", states[1])],
		fingerprint_key=b"f" * 32,
	)

	assert report.complete is complete
	assert "opaque-subject" not in repr(report)
	assert [item.status for item in report.targets] == [
		"verified_absent" if state is False else "present" if state is True else "unverified"
		for state in states
	]
