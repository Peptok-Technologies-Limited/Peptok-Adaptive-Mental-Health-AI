from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Protocol

from ..knowledge.repository import KnowledgeErasureIncompleteError
from .postgres import PostgresDatabase

if TYPE_CHECKING:
	from ..knowledge.repository import KnowledgeRepository
	from ..recommendations.storage import RecommendationRepository
	from ..score.storage import ScoreRepository
	from ..state import StateRepository

_REQUIRED_CORE_TARGETS = frozenset({"recommendations", "scores"})
_PROCESSING_LEASE = timedelta(minutes=5)


class SubjectDeletionTarget(Protocol):
	name: str

	def delete_subject(self, tenant_id: str, subject_ref: str, actor_ref: str) -> int: ...
	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool | None: ...


@dataclass(frozen=True)
class DeletionTargetReceipt:
	target: str
	status: str
	deleted_count: int
	checked_at: str
	error_code: str | None = None


@dataclass(frozen=True)
class DeletionOutcome:
	request_id: str
	status: str
	targets: tuple[DeletionTargetReceipt, ...]
	required_targets: frozenset[str]

	@property
	def complete(self) -> bool:
		verified = {item.target for item in self.targets if item.status == "verified_absent"}
		return self.status == "complete" and self.required_targets.issubset(verified)

	@property
	def deleted_records(self) -> int:
		return sum(item.deleted_count for item in self.targets)


class RecommendationDeletionTarget:
	name = "recommendations"

	def __init__(self, repository: RecommendationRepository):
		self.repository = repository

	def delete_subject(self, tenant_id: str, subject_ref: str, actor_ref: str) -> int:
		return self.repository.delete_subject(tenant_id, subject_ref, actor_ref=actor_ref)

	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool | None:
		return self.repository.contains_subject(tenant_id, subject_ref)


class ScoreDeletionTarget:
	name = "scores"

	def __init__(self, repository: ScoreRepository):
		self.repository = repository

	def delete_subject(self, tenant_id: str, subject_ref: str, actor_ref: str) -> int:
		if not isinstance(actor_ref, str) or not actor_ref.strip():
			raise ValueError("actor_ref must be a non-empty string")
		return self.repository.delete_subject(tenant_id, subject_ref)

	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool | None:
		return self.repository.contains_subject(tenant_id, subject_ref)


class LongitudinalDeletionTarget:
	name = "longitudinal_state"

	def __init__(self, repository: StateRepository):
		self.repository = repository

	def delete_subject(self, tenant_id: str, subject_ref: str, actor_ref: str) -> int:
		if not isinstance(actor_ref, str) or not actor_ref.strip():
			raise ValueError("actor_ref must be a non-empty string")
		return self.repository.delete_subject(tenant_id, subject_ref)

	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool | None:
		return self.repository.contains_subject(tenant_id, subject_ref)


class KnowledgeDeletionTarget:
	name = "knowledge"

	def __init__(self, repository: KnowledgeRepository):
		self.repository = repository

	def delete_subject(self, tenant_id: str, subject_ref: str, actor_ref: str) -> int:
		try:
			return self.repository.delete_subject(
				tenant_id, subject_ref, actor=actor_ref,
			)
		except KnowledgeErasureIncompleteError as error:
			return error.deleted_records

	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool | None:
		return self.repository.contains_subject(tenant_id, subject_ref)


class PostgresDeletionCoordinator:
	"""Persist a tenant tombstone before idempotent deletion across configured targets."""

	def __init__(
		self,
		database: PostgresDatabase,
		targets: tuple[SubjectDeletionTarget, ...],
		*,
		required_targets: frozenset[str],
	):
		if not targets:
			raise ValueError("At least one deletion target is required")
		names = [target.name for target in targets]
		if any(not isinstance(name, str) or not name.strip() for name in names):
			raise ValueError("Deletion targets must have non-empty names")
		if len(names) != len(set(names)):
			raise ValueError("Deletion target names must be unique")
		if not _REQUIRED_CORE_TARGETS.issubset(required_targets):
			raise ValueError("Required targets must include recommendations and scores")
		if getattr(database, "environment", None) in {"staging", "production"}:
			required_persisted_targets = frozenset({
				"recommendations", "scores", "longitudinal_state", "knowledge",
			})
			if not required_persisted_targets.issubset(required_targets):
				raise ValueError(
					"Staging and production erasure must require every persistent data target",
				)
		missing = set(required_targets).difference(names)
		if missing:
			raise ValueError(f"Required deletion targets are not registered: {', '.join(sorted(missing))}")
		self.database = database
		self.targets = targets
		self.required_targets = required_targets

	def request_erasure(
		self, tenant_id: str, subject_ref: str, *, actor_ref: str,
	) -> DeletionOutcome:
		self._validate_identity(tenant_id, subject_ref, actor_ref)
		now = datetime.now(timezone.utc)
		with self.database.connection_for_tenant(tenant_id) as connection:
			tombstone = connection.execute("""
				SELECT request_id FROM pamha.subject_tombstones
				WHERE tenant_id = %s AND subject_ref = %s
			""", (tenant_id, subject_ref)).fetchone()
			if tombstone is not None:
				row = connection.execute("""
					SELECT request_id FROM pamha.deletion_requests
					WHERE tenant_id = %s AND subject_ref = %s
				""", (tenant_id, subject_ref)).fetchone()
				if row is None:
					raise RuntimeError("Deletion tombstone exists without its durable request")
				request_id = row["request_id"]
			else:
				request_id = uuid.uuid4()
				connection.execute("""
					INSERT INTO pamha.subject_tombstones
						(tenant_id, subject_ref, request_id, requested_by)
					VALUES (%s, %s, %s, %s)
					ON CONFLICT (tenant_id, subject_ref) DO NOTHING
				""", (tenant_id, subject_ref, request_id, actor_ref))
				tombstone = connection.execute("""
					SELECT request_id FROM pamha.subject_tombstones
					WHERE tenant_id = %s AND subject_ref = %s
				""", (tenant_id, subject_ref)).fetchone()
				if tombstone is None:
					raise RuntimeError("Deletion tombstone was not persisted")
				request_id = tombstone["request_id"]
				connection.execute("""
					INSERT INTO pamha.deletion_requests
						(request_id, tenant_id, subject_ref, requested_by, status, created_at, updated_at)
					VALUES (%s, %s, %s, %s, 'pending', %s, %s)
					ON CONFLICT (tenant_id, subject_ref) DO NOTHING
				""", (request_id, tenant_id, subject_ref, actor_ref, now, now))
				row = connection.execute("""
					SELECT request_id FROM pamha.deletion_requests
					WHERE tenant_id = %s AND subject_ref = %s
				""", (tenant_id, subject_ref)).fetchone()
				if row is None:
					raise RuntimeError("Deletion request was not persisted")
				if row["request_id"] != request_id:
					raise RuntimeError("Deletion tombstone and request identifiers do not match")
				request_id = row["request_id"]
		return self._outcome(tenant_id, request_id)

	def process(self, tenant_id: str, request_id: str) -> DeletionOutcome:
		if not isinstance(tenant_id, str) or not tenant_id.strip():
			raise ValueError("tenant_id must be a non-empty string")
		try:
			request_uuid = uuid.UUID(request_id)
		except (ValueError, TypeError, AttributeError) as exc:
			raise ValueError("request_id must be a UUID") from exc
		now = datetime.now(timezone.utc)
		return_current_outcome = False
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute("""
				SELECT subject_ref, requested_by, status, lease_expires_at
				FROM pamha.deletion_requests
				WHERE tenant_id = %s AND request_id = %s
				FOR UPDATE
			""", (tenant_id, request_uuid)).fetchone()
			if row is None:
				raise ValueError("Deletion request not found")
			if row["status"] == "complete":
				return_current_outcome = True
			elif (
				row["status"] == "running"
				and row["lease_expires_at"] is not None
				and row["lease_expires_at"] > now
			):
				return_current_outcome = True
			else:
				subject_ref = row["subject_ref"]
				actor_ref = row["requested_by"]
				connection.execute("""
					UPDATE pamha.deletion_requests
					SET status = 'running', lease_expires_at = %s,
						updated_at = %s, last_error_code = NULL
					WHERE tenant_id = %s AND request_id = %s
				""", (now + _PROCESSING_LEASE, now, tenant_id, request_uuid))

		if return_current_outcome:
			return self._outcome(tenant_id, request_uuid)

		for target in self.targets:
			try:
				deleted_count = target.delete_subject(tenant_id, subject_ref, actor_ref)
				if (
					not isinstance(deleted_count, int)
					or isinstance(deleted_count, bool)
					or deleted_count < 0
				):
					raise TypeError(f"Deletion target {target.name!r} returned an invalid delete count")
				presence = target.contains_subject(tenant_id, subject_ref)
				if presence is not None and not isinstance(presence, bool):
					raise TypeError(f"Deletion target {target.name!r} returned an invalid verification result")
				status = "verified_absent" if presence is False else (
					"present" if presence is True else "unverified"
				)
				self._save_receipt(
					tenant_id, request_uuid, target.name, status, deleted_count, None,
				)
			except Exception as exc:
				self._save_receipt(
					tenant_id, request_uuid, target.name, "retry_required", 0,
					type(exc).__name__,
				)
				self._finish(tenant_id, request_uuid, "retry_required", type(exc).__name__)
				raise
			if status != "verified_absent":
				self._finish(tenant_id, request_uuid, "retry_required", status)
				return self._outcome(tenant_id, request_uuid)

		self._finish(tenant_id, request_uuid, "complete", None)
		outcome = self._outcome(tenant_id, request_uuid)
		if not outcome.complete:
			raise RuntimeError("Deletion request cannot complete without every target receipt")
		return outcome

	def erase_subject(
		self, tenant_id: str, subject_ref: str, *, actor_ref: str,
	) -> DeletionOutcome:
		request = self.request_erasure(tenant_id, subject_ref, actor_ref=actor_ref)
		return self.process(tenant_id, request.request_id)

	def reapply_tombstones(
		self,
		tenant_id: str,
		subject_refs: tuple[str, ...],
		*,
		actor_ref: str,
	) -> tuple[DeletionOutcome, ...]:
		"""Replay a trusted recovery manifest before restored services accept traffic."""
		if not isinstance(subject_refs, tuple):
			raise TypeError("subject_refs must be a tuple from the verified recovery manifest")
		if not isinstance(tenant_id, str) or not tenant_id.strip():
			raise ValueError("tenant_id must be a non-empty string")
		if not isinstance(actor_ref, str) or not actor_ref.strip():
			raise ValueError("actor_ref must be a non-empty string")
		if any(not isinstance(subject_ref, str) or not subject_ref.strip() for subject_ref in subject_refs):
			raise ValueError("subject_refs must contain non-empty references")
		if len(subject_refs) != len(set(subject_refs)):
			raise ValueError("subject_refs must not contain duplicates")

		outcomes = []
		for subject_ref in subject_refs:
			request = self.request_erasure(
				tenant_id, subject_ref, actor_ref=actor_ref,
			)
			request_id = uuid.UUID(request.request_id)
			now = datetime.now(timezone.utc)
			with self.database.connection_for_tenant(tenant_id) as connection:
				row = connection.execute("""
					UPDATE pamha.deletion_requests
					SET status = 'pending', lease_expires_at = NULL,
						updated_at = %s, last_error_code = NULL
					WHERE tenant_id = %s AND request_id = %s
					RETURNING request_id
				""", (now, tenant_id, request_id)).fetchone()
			if row is None:
				raise RuntimeError("Recovery tombstone has no durable deletion request")
			outcome = self.process(tenant_id, request.request_id)
			if not outcome.complete:
				raise RuntimeError("Restored data remains until every deletion target verifies absence")
			outcomes.append(outcome)
		return tuple(outcomes)

	def _save_receipt(
		self,
		tenant_id: str,
		request_id: uuid.UUID,
		target: str,
		status: str,
		deleted_count: int,
		error_code: str | None,
	) -> None:
		now = datetime.now(timezone.utc)
		with self.database.connection_for_tenant(tenant_id) as connection:
			connection.execute("""
				INSERT INTO pamha.deletion_target_receipts (
					tenant_id, request_id, target_name, status, deleted_count,
					checked_at, last_error_code
				) VALUES (%s, %s, %s, %s, %s, %s, %s)
				ON CONFLICT (tenant_id, request_id, target_name) DO UPDATE SET
					status = EXCLUDED.status,
					deleted_count = GREATEST(
						pamha.deletion_target_receipts.deleted_count,
						EXCLUDED.deleted_count
					),
					checked_at = EXCLUDED.checked_at,
					last_error_code = EXCLUDED.last_error_code
			""", (
				tenant_id, request_id, target, status, deleted_count, now, error_code,
			))

	def _finish(
		self, tenant_id: str, request_id: uuid.UUID, status: str, error_code: str | None,
	) -> None:
		now = datetime.now(timezone.utc)
		with self.database.connection_for_tenant(tenant_id) as connection:
			connection.execute("""
				UPDATE pamha.deletion_requests
				SET status = %s, lease_expires_at = NULL, updated_at = %s, last_error_code = %s
				WHERE tenant_id = %s AND request_id = %s
			""", (status, now, error_code, tenant_id, request_id))

	def _outcome(self, tenant_id: str, request_id: uuid.UUID | str) -> DeletionOutcome:
		with self.database.connection_for_tenant(tenant_id) as connection:
			request = connection.execute("""
				SELECT status FROM pamha.deletion_requests
				WHERE tenant_id = %s AND request_id = %s
			""", (tenant_id, request_id)).fetchone()
			if request is None:
				raise ValueError("Deletion request not found")
			rows = connection.execute("""
				SELECT target_name, status, deleted_count, checked_at, last_error_code
				FROM pamha.deletion_target_receipts
				WHERE tenant_id = %s AND request_id = %s
				ORDER BY target_name
			""", (tenant_id, request_id)).fetchall()
		return DeletionOutcome(
			request_id=str(request_id),
			status=request["status"],
			targets=tuple(
				DeletionTargetReceipt(
					target=row["target_name"],
					status=row["status"],
					deleted_count=row["deleted_count"],
					checked_at=row["checked_at"].isoformat(),
					error_code=row["last_error_code"],
				)
				for row in rows
			),
			required_targets=self.required_targets,
		)

	@staticmethod
	def _validate_identity(tenant_id: str, subject_ref: str, actor_ref: str) -> None:
		for name, value in (
			("tenant_id", tenant_id), ("subject_ref", subject_ref), ("actor_ref", actor_ref),
		):
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{name} must be a non-empty string")
