from __future__ import annotations

import hashlib
import hmac
import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol


@dataclass(frozen=True)
class CategoryRetention:
	active_account_max_age_days: int | None
	inactive_account_grace_days: int | None


@dataclass(frozen=True)
class BackupRetention:
	frequency_days: int
	retention_days: int
	status: str
	purge_expired: bool
	restore_tombstones_before_service: bool


@dataclass(frozen=True)
class DataRetentionPolicy:
	environment: str
	status: str
	categories: Mapping[str, CategoryRetention]
	backups: BackupRetention

	@classmethod
	def from_file(cls, path: str | Path, *, environment: str) -> DataRetentionPolicy:
		if not isinstance(environment, str) or not environment.strip():
			raise ValueError("environment must be a non-empty string")
		try:
			payload = json.loads(Path(path).read_text(encoding="utf-8"))
		except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
			raise RuntimeError("Could not load data retention configuration") from exc
		if not isinstance(payload, dict) or set(payload) != {"version", "environments"}:
			raise ValueError("Retention configuration must contain version and environments")
		if payload["version"] != "v1" or not isinstance(payload["environments"], dict):
			raise ValueError("Retention configuration must use version v1")
		selected = payload["environments"].get(environment)
		if not isinstance(selected, dict) or set(selected) != {
			"status", "data_categories", "backups",
		}:
			raise ValueError(f"Retention configuration is missing environment {environment!r}")
		status = selected["status"]
		if status not in {"proposed", "approved"}:
			raise ValueError("Retention policy status must be proposed or approved")
		raw_categories = selected["data_categories"]
		if not isinstance(raw_categories, dict) or not raw_categories:
			raise ValueError("data_categories must be a non-empty object")
		categories: dict[str, CategoryRetention] = {}
		for name, item in raw_categories.items():
			if (
				not isinstance(name, str) or not name.strip()
				or not isinstance(item, dict)
				or set(item) != {"active_account_max_age_days", "inactive_account_grace_days"}
			):
				raise ValueError("Each retention category must define active and inactive account periods")
			categories[name] = CategoryRetention(
				active_account_max_age_days=_optional_positive_days(
					item["active_account_max_age_days"], f"{name}.active_account_max_age_days"),
				inactive_account_grace_days=_optional_positive_days(
					item["inactive_account_grace_days"], f"{name}.inactive_account_grace_days"),
			)

		raw_backups = selected["backups"]
		if not isinstance(raw_backups, dict) or set(raw_backups) != {
			"frequency_days", "retention_days", "status", "purge_expired",
			"restore_tombstones_before_service",
		}:
			raise ValueError("backups configuration contains invalid fields")
		if raw_backups["status"] not in {"proposed", "approved"}:
			raise ValueError("backup status must be proposed or approved")
		if not isinstance(raw_backups["purge_expired"], bool):
			raise TypeError("backups.purge_expired must be a boolean")
		if raw_backups["restore_tombstones_before_service"] is not True:
			raise ValueError("Restored systems must reapply deletion tombstones before service")
		if raw_backups["status"] == "proposed" and raw_backups["purge_expired"]:
			raise ValueError("Proposed backup retention cannot enable expiry purging")
		if raw_backups["status"] == "approved" and not raw_backups["purge_expired"]:
			raise ValueError("Approved backup retention must enable expiry purging")
		backups = BackupRetention(
			frequency_days=_positive_days(raw_backups["frequency_days"], "backups.frequency_days"),
			retention_days=_positive_days(raw_backups["retention_days"], "backups.retention_days"),
			status=raw_backups["status"],
			purge_expired=raw_backups["purge_expired"],
			restore_tombstones_before_service=True,
		)
		return cls(
			environment=environment,
			status=status,
			categories=MappingProxyType(categories),
			backups=backups,
		)

	@classmethod
	def from_environment(cls) -> DataRetentionPolicy:
		environment = os.environ.get("PAMHA_ENVIRONMENT", "").strip()
		path = os.environ.get("PAMHA_RETENTION_CONFIG", "").strip()
		if not environment or not path:
			raise RuntimeError(
				"PAMHA_ENVIRONMENT and PAMHA_RETENTION_CONFIG are required for retention policy")
		return cls.from_file(path, environment=environment)

	def validate_for_current_environment(self) -> None:
		environment = os.environ.get("PAMHA_ENVIRONMENT", "").strip()
		if environment and self.environment != environment:
			raise RuntimeError("Retention policy environment does not match PAMHA_ENVIRONMENT")
		if environment == "production" and self.status != "approved":
			raise RuntimeError("Production services require an approved retention policy")

	def active_account_max_age_days(self, category: str) -> int | None:
		return self._category(category).active_account_max_age_days if self.status == "approved" else None

	def inactive_account_grace_days(self, category: str) -> int | None:
		return self._category(category).inactive_account_grace_days if self.status == "approved" else None

	def expiry_at(
		self, category: str, *, created_at: datetime | None = None,
	) -> datetime | None:
		days = self.active_account_max_age_days(category)
		if days is None:
			return None
		start = created_at or datetime.now(timezone.utc)
		if start.tzinfo is None or start.utcoffset() is None:
			raise ValueError("created_at must be timezone-aware")
		return start.astimezone(timezone.utc) + timedelta(days=days)

	def _category(self, name: str) -> CategoryRetention:
		try:
			return self.categories[name]
		except KeyError as exc:
			raise KeyError(f"No retention rule is configured for category {name!r}") from exc


class DeletionTarget(Protocol):
	name: str

	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool | None: ...


def validate_retention_policy(policy: DataRetentionPolicy | None) -> None:
	environment = os.environ.get("PAMHA_ENVIRONMENT", "").strip()
	if policy is None:
		if environment in {"staging", "production"}:
			raise RuntimeError("A deployment-matched retention policy is required for this environment")
		return
	policy.validate_for_current_environment()


@dataclass(frozen=True)
class DeletionTargetResult:
	target: str
	status: str
	checked_at: str


@dataclass(frozen=True)
class DeletionVerificationReport:
	subject_fingerprint: str
	checked_at: str
	targets: tuple[DeletionTargetResult, ...]

	@property
	def complete(self) -> bool:
		return bool(self.targets) and all(
			item.status == "verified_absent" for item in self.targets)


def verify_subject_deletion(
	tenant_id: str,
	subject_ref: str,
	targets: Iterable[DeletionTarget],
	*,
	fingerprint_key: bytes,
) -> DeletionVerificationReport:
	if not isinstance(tenant_id, str) or not tenant_id.strip():
		raise ValueError("tenant_id must be a non-empty string")
	if not isinstance(subject_ref, str) or not subject_ref.strip():
		raise ValueError("subject_ref must be a non-empty string")
	if not isinstance(fingerprint_key, bytes) or len(fingerprint_key) < 32:
		raise ValueError("fingerprint_key must contain at least 32 secret bytes")
	target_list = tuple(targets)
	names = [target.name for target in target_list]
	if not target_list or any(not isinstance(name, str) or not name.strip() for name in names):
		raise ValueError("At least one named deletion target is required")
	if len(names) != len(set(names)):
		raise ValueError("Deletion target names must be unique")

	now = datetime.now(timezone.utc)
	fingerprint = hmac.new(
		fingerprint_key,
		f"{tenant_id}:{subject_ref}".encode("utf-8"),
		hashlib.sha256,
	).hexdigest()
	results = []
	for target in target_list:
		presence = target.contains_subject(tenant_id, subject_ref)
		if presence is not None and not isinstance(presence, bool):
			raise TypeError(f"Deletion target {target.name!r} returned an invalid result")
		status = "verified_absent" if presence is False else (
			"present" if presence is True else "unverified")
		results.append(DeletionTargetResult(
			target=target.name,
			status=status,
			checked_at=now.isoformat(),
		))
	return DeletionVerificationReport(
		subject_fingerprint=fingerprint,
		checked_at=now.isoformat(),
		targets=tuple(results),
	)


def _positive_days(value: Any, name: str) -> int:
	if isinstance(value, bool) or not isinstance(value, int) or value < 1:
		raise ValueError(f"{name} must be a positive integer")
	return value


def _optional_positive_days(value: Any, name: str) -> int | None:
	return None if value is None else _positive_days(value, name)


def retention_expiry(
	policy: DataRetentionPolicy | None,
	category: str,
	*,
	override_days: int | None = None,
	created_at: datetime | None = None,
) -> datetime | None:
	validate_retention_policy(policy)
	if policy is not None:
		return policy.expiry_at(category, created_at=created_at)
	if override_days is None:
		return None
	days = _positive_days(override_days, "override_days")
	start = created_at or datetime.now(timezone.utc)
	if start.tzinfo is None or start.utcoffset() is None:
		raise ValueError("created_at must be timezone-aware")
	return start.astimezone(timezone.utc) + timedelta(days=days)
