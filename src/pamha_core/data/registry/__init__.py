from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ..governance.privacy import validate_privacy_activity, validate_subject_token

APPROVAL_STATUSES = ("pending", "approved", "rejected", "restricted", "expired", "reassessment_required")
AUTHORITY_ROLES = (
	"Data Compliance Officer",
	"Approved Mental Health Professional",
	"Chief Executive Officer",
)
AUTHORITY_DECISIONS = (
	"APPROVED_FOR_TRAINING",
	"APPROVED_WITH_CONDITIONS",
	"DEFERRED",
	"REJECTED",
	"RESTRICTED_BY_LAW_OR_LICENCE",
)
GOVERNANCE_STATUSES = (
	"PENDING_COMPLIANCE_REVIEW",
	"PENDING_CLINICAL_REVIEW",
	"PENDING_CEO_APPROVAL",
	"APPROVED_FOR_TRAINING",
	"APPROVED_WITH_CONDITIONS",
	"DEFERRED",
	"REJECTED",
	"RESTRICTED_BY_LAW_OR_LICENCE",
)
CATEGORIES = (
	"general_language", "educational_material", "peptok_owned_original",
	"mental_health_education", "psychology_behavioural_science",
	"emotional_wellbeing", "emotional_literacy", "stress_anxiety_education", "mindfulness_relaxation",
	"coping_skills", "healthy_relationships", "social_wellbeing",
	"self_awareness_emotional_literacy", "youth_wellbeing_education",
	"african_cultural_linguistic_wellbeing",
)
SOURCE_TYPES = (
	"peptok_owned", "licensed_educational", "public_domain",
	"open_access_research", "other_approved",
)
TOKENIZER_CATEGORIES = (
	"mental_health_psychology", "biomedical_neuroscience", "general_english",
	"conversational_everyday", "medical_terminology",
)
TRAINING_PURPOSES = (
	"internal_research", "tokenizer_fitting", "foundation_model_pretraining",
	"supervised_finetuning",
)
DATASET_APPROVAL_PURPOSES = (*TRAINING_PURPOSES, "commercial_deployment")
COMMERCIAL_SCOPE_CONDITION = (
	"Source record does not grant commercial ML training permission; "
	"this approval does not authorize commercial use."
)
RISK_AREAS = ("legal", "privacy", "clinical", "technical", "quality")
REQUIRED_GOVERNANCE_ASSESSMENTS = {
	"provenance": "verified",
	"license_and_permitted_use": "reviewed",
	"privacy": "reviewed",
	"deidentification": "assessed",
	"poisoning": "reviewed",
	"access_control": "restricted",
}


def _validate_training_governance_review(document: dict[str, Any]) -> dict[str, Any]:
	if document.get("approval_status") != "approved":
		raise ValueError(
			f"Document has no current approved governance review: {document['document_id']}")
	expires_at = document.get("approval_expires_at")
	if expires_at and expires_at < date.today().isoformat():
		raise ValueError(
			f"Document governance review has expired: {document['document_id']}")
	try:
		details = json.loads(document.get("review_details") or "{}")
	except json.JSONDecodeError as exc:
		raise ValueError(f"Document governance review is invalid: {document['document_id']}") from exc
	assessment = details.get("governance_assessment") if isinstance(details, dict) else None
	if not isinstance(assessment, dict):
		raise TypeError(
			f"Document has no structured governance assessment: {document['document_id']}")
	if any(assessment.get(name) != expected
		   for name, expected in REQUIRED_GOVERNANCE_ASSESSMENTS.items()):
		raise ValueError(
			f"Document governance assessment is incomplete: {document['document_id']}")
	notes = assessment.get("notes")
	if not isinstance(notes, str) or not notes.strip():
		raise ValueError(
			f"Document governance assessment has no review notes: {document['document_id']}")
	return {
		"reviewer": document["reviewer"],
		"reviewed_at": document["reviewed_at"],
		"evidence_ref": document["evidence_ref"],
		"evidence_sha256": document["evidence_sha256"],
		"review_details": details,
	}


class DatasetRegistry:
	"""SQLite source, document, legal-review, and processing audit registry."""

	def __init__(self, path: Path, *, tenant_id: str, initialize: bool = True):
		if not isinstance(tenant_id, str) or not tenant_id.strip():
			raise ValueError("tenant_id must be a non-empty string")
		self.path = path.resolve()
		self.tenant_id = tenant_id.strip()
		if initialize:
			self.path.parent.mkdir(parents=True, exist_ok=True)
			self._initialize()
		elif not self.path.is_file():
			raise FileNotFoundError(f"Dataset registry does not exist: {self.path}")

	def _connect(self) -> sqlite3.Connection:
		connection = sqlite3.connect(self.path)
		connection.row_factory = sqlite3.Row
		connection.execute("PRAGMA foreign_keys = ON")
		return connection

	def _initialize(self) -> None:
		with self._connect() as connection:
			connection.executescript("""
			CREATE TABLE IF NOT EXISTS sources (
				tenant_id TEXT NOT NULL,
				source_id TEXT PRIMARY KEY,
				dataset_name TEXT NOT NULL,
				original_source TEXT NOT NULL,
				publisher TEXT NOT NULL,
				source_url TEXT NOT NULL DEFAULT '',
				author_rightsholder TEXT NOT NULL DEFAULT 'unknown',
				license_name TEXT NOT NULL,
				license_version TEXT NOT NULL,
				commercial_ml_training_permission INTEGER,
				ai_training_permission INTEGER,
				acquisition_method TEXT NOT NULL DEFAULT 'unknown',
				source_type TEXT NOT NULL DEFAULT 'other_approved',
				public_domain_jurisdiction TEXT NOT NULL DEFAULT '',
				public_domain_verification TEXT NOT NULL DEFAULT '',
				modification_restrictions TEXT NOT NULL,
				redistribution_restrictions TEXT NOT NULL,
				attribution_requirements TEXT NOT NULL,
				date_acquired TEXT NOT NULL,
				category TEXT NOT NULL,
				tokenizer_category TEXT,
				health_content_review_status TEXT NOT NULL DEFAULT 'not_applicable',
				privacy_activity_id TEXT NOT NULL DEFAULT '',
				registered_at TEXT NOT NULL
			);
			CREATE TABLE IF NOT EXISTS privacy_activities (
				tenant_id TEXT NOT NULL,
				activity_id TEXT NOT NULL,
				revision INTEGER NOT NULL,
				status TEXT NOT NULL,
				status_reason TEXT NOT NULL DEFAULT '',
				record_json TEXT NOT NULL,
				reviewer TEXT NOT NULL,
				reviewed_at TEXT NOT NULL,
				evidence_ref TEXT NOT NULL,
				evidence_sha256 TEXT NOT NULL,
				PRIMARY KEY (tenant_id, activity_id)
			);
			CREATE TABLE IF NOT EXISTS privacy_activity_history (
				tenant_id TEXT NOT NULL,
				revision_id TEXT PRIMARY KEY,
				activity_id TEXT NOT NULL,
				revision INTEGER NOT NULL,
				status TEXT NOT NULL,
				status_reason TEXT NOT NULL DEFAULT '',
				record_json TEXT NOT NULL,
				reviewer TEXT NOT NULL,
				reviewed_at TEXT NOT NULL,
				evidence_ref TEXT NOT NULL,
				evidence_sha256 TEXT NOT NULL
			);
			CREATE TABLE IF NOT EXISTS privacy_consents (
				tenant_id TEXT NOT NULL,
				consent_id TEXT PRIMARY KEY,
				activity_id TEXT NOT NULL,
				subject_token TEXT NOT NULL,
				purpose TEXT NOT NULL,
				status TEXT NOT NULL,
				recorded_at TEXT NOT NULL,
				reviewer TEXT NOT NULL,
				evidence_ref TEXT NOT NULL,
				evidence_sha256 TEXT NOT NULL
			);
			CREATE TABLE IF NOT EXISTS data_subject_requests (
				tenant_id TEXT NOT NULL,
				request_id TEXT PRIMARY KEY,
				activity_id TEXT NOT NULL,
				subject_token TEXT NOT NULL,
				request_type TEXT NOT NULL,
				status TEXT NOT NULL,
				opened_at TEXT NOT NULL,
				updated_at TEXT NOT NULL,
				updated_by TEXT NOT NULL,
				evidence_ref TEXT NOT NULL,
				evidence_sha256 TEXT NOT NULL DEFAULT '',
				details_json TEXT NOT NULL
			);
			CREATE TABLE IF NOT EXISTS data_subject_request_history (
				tenant_id TEXT NOT NULL,
				event_id TEXT PRIMARY KEY,
				request_id TEXT NOT NULL,
				status TEXT NOT NULL,
				updated_at TEXT NOT NULL,
				updated_by TEXT NOT NULL,
				evidence_ref TEXT NOT NULL,
				evidence_sha256 TEXT NOT NULL DEFAULT '',
				details_json TEXT NOT NULL
			);
			CREATE TABLE IF NOT EXISTS documents (
				tenant_id TEXT NOT NULL,
				document_id TEXT PRIMARY KEY,
				source_id TEXT NOT NULL REFERENCES sources(source_id),
				document_name TEXT NOT NULL,
				raw_path TEXT NOT NULL,
				document_sha256 TEXT NOT NULL,
				metadata_json TEXT NOT NULL DEFAULT '{}',
				approval_status TEXT NOT NULL DEFAULT 'pending',
				reviewed_at TEXT,
				reviewer TEXT,
				evidence_ref TEXT,
				evidence_sha256 TEXT,
				review_details TEXT NOT NULL DEFAULT '{}',
				approval_expires_at TEXT,
				processing_status TEXT NOT NULL DEFAULT 'unprocessed',
				processing_reason TEXT,
				processed_sha256 TEXT,
				language TEXT,
				assigned_split TEXT,
				UNIQUE(source_id, document_sha256)
			);
			CREATE TABLE IF NOT EXISTS approval_history (
				tenant_id TEXT NOT NULL,
				review_id TEXT PRIMARY KEY,
				document_id TEXT NOT NULL REFERENCES documents(document_id),
				status TEXT NOT NULL,
				reviewer TEXT NOT NULL,
				reviewed_at TEXT NOT NULL,
				evidence_ref TEXT NOT NULL,
				evidence_sha256 TEXT NOT NULL,
				details_json TEXT NOT NULL
			);
			CREATE TABLE IF NOT EXISTS dataset_approval_history (
				tenant_id TEXT NOT NULL,
				decision_id TEXT PRIMARY KEY,
				source_id TEXT NOT NULL REFERENCES sources(source_id),
				status TEXT NOT NULL,
				decision_maker TEXT NOT NULL,
				decision_role TEXT NOT NULL,
				decided_at TEXT NOT NULL,
				approval_expires_at TEXT,
				evidence_ref TEXT NOT NULL,
				evidence_sha256 TEXT NOT NULL,
				document_ids_json TEXT NOT NULL,
				details_json TEXT NOT NULL
			);
			CREATE TABLE IF NOT EXISTS authority_decisions (
				tenant_id TEXT NOT NULL,
				decision_id TEXT PRIMARY KEY,
				source_id TEXT NOT NULL REFERENCES sources(source_id),
				authority_role TEXT NOT NULL,
				decision TEXT NOT NULL,
				identity TEXT NOT NULL,
				decided_at TEXT NOT NULL,
				rationale TEXT NOT NULL,
				conditions_json TEXT NOT NULL,
				evidence_references_json TEXT NOT NULL,
				expires_at TEXT
			);
			CREATE TABLE IF NOT EXISTS authority_decision_documents (
				decision_id TEXT NOT NULL REFERENCES authority_decisions(decision_id),
				document_id TEXT NOT NULL REFERENCES documents(document_id),
				purpose TEXT NOT NULL,
				PRIMARY KEY (decision_id, document_id, purpose)
			);
			CREATE TABLE IF NOT EXISTS processing_events (
				tenant_id TEXT NOT NULL,
				event_id TEXT PRIMARY KEY,
				document_id TEXT NOT NULL REFERENCES documents(document_id),
				run_id TEXT NOT NULL,
				status TEXT NOT NULL,
				reason TEXT NOT NULL DEFAULT '',
				processed_sha256 TEXT NOT NULL DEFAULT '',
				language TEXT NOT NULL DEFAULT 'unknown',
				assigned_split TEXT NOT NULL DEFAULT '',
				created_at TEXT NOT NULL
			);
			""")
			for table in ("sources", "documents", "approval_history", "processing_events"):
				columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
				if "tenant_id" not in columns:
					connection.execute(
						f"ALTER TABLE {table} ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'local'")
			source_columns = {row[1] for row in connection.execute("PRAGMA table_info(sources)")}
			migrations = {
				"ai_training_permission": "INTEGER",
				"acquisition_method": "TEXT NOT NULL DEFAULT 'unknown'",
				"source_type": "TEXT NOT NULL DEFAULT 'other_approved'",
				"public_domain_jurisdiction": "TEXT NOT NULL DEFAULT ''",
				"public_domain_verification": "TEXT NOT NULL DEFAULT ''",
				"tokenizer_category": "TEXT",
				"privacy_activity_id": "TEXT NOT NULL DEFAULT ''",
			}
			for name, definition in migrations.items():
				if name not in source_columns:
					connection.execute(f"ALTER TABLE sources ADD COLUMN {name} {definition}")
			for table in ("data_subject_requests", "data_subject_request_history"):
				columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
				if "evidence_sha256" not in columns:
					connection.execute(
						f"ALTER TABLE {table} ADD COLUMN evidence_sha256 TEXT NOT NULL DEFAULT ''")
			for table in ("privacy_activities", "privacy_activity_history"):
				columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
				if "status_reason" not in columns:
					connection.execute(
						f"ALTER TABLE {table} ADD COLUMN status_reason TEXT NOT NULL DEFAULT ''")
			connection.executescript("""
			CREATE INDEX IF NOT EXISTS documents_tenant_approval_idx
				ON documents(tenant_id, approval_status);
			CREATE INDEX IF NOT EXISTS processing_events_tenant_run_idx
				ON processing_events(tenant_id, run_id);
			CREATE INDEX IF NOT EXISTS authority_decisions_tenant_source_idx
				ON authority_decisions(tenant_id, source_id, authority_role);
			CREATE INDEX IF NOT EXISTS authority_decision_documents_document_idx
				ON authority_decision_documents(document_id, purpose);
			CREATE INDEX IF NOT EXISTS privacy_consents_lookup_idx
				ON privacy_consents(tenant_id, activity_id, subject_token);
			CREATE INDEX IF NOT EXISTS data_subject_requests_lookup_idx
				ON data_subject_requests(tenant_id, activity_id, subject_token, request_type);
			""")

	@staticmethod
	def sha256_file(path: Path) -> str:
		digest = hashlib.sha256()
		with path.open("rb") as stream:
			for chunk in iter(lambda: stream.read(1024 * 1024), b""):
				digest.update(chunk)
		return digest.hexdigest()

	def _validate_evidence_reference(self, evidence_ref: str, evidence_sha256: str) -> str:
		if not isinstance(evidence_ref, str) or not evidence_ref.strip():
			raise ValueError("evidence_ref must be documented")
		if not isinstance(evidence_sha256, str) or len(evidence_sha256) != 64 or any(
			char not in "0123456789abcdef" for char in evidence_sha256.casefold()
		):
			raise ValueError("evidence_sha256 must be a 64-character SHA-256 hex digest")
		evidence_ref = evidence_ref.strip()
		evidence_path = Path(evidence_ref)
		if not evidence_path.is_absolute():
			evidence_path = self.path.parent / evidence_path
		if evidence_path.is_file():
			if self.sha256_file(evidence_path) != evidence_sha256.casefold():
				raise ValueError("Evidence checksum does not match evidence_sha256")
		elif not evidence_ref.startswith(("https://", "http://")):
			raise ValueError("evidence_ref must identify a local evidence file or HTTP(S) source")
		return evidence_ref

	def record_privacy_activity(
		self,
		activity_id: str,
		record: dict[str, Any],
		*,
		reviewer: str,
		reviewed_at: str,
		evidence_ref: str,
		evidence_sha256: str,
	) -> int:
		"""Append a reviewed privacy-processing record; never infer legal applicability."""
		validate_privacy_activity(record)
		if not isinstance(activity_id, str) or not activity_id.strip():
			raise ValueError("activity_id must be a non-empty opaque identifier")
		if not isinstance(reviewer, str) or not reviewer.strip():
			raise ValueError("A privacy reviewer identity is required")
		evidence_ref = self._validate_evidence_reference(evidence_ref, evidence_sha256)
		try:
			date.fromisoformat(reviewed_at)
		except (TypeError, ValueError) as exc:
			raise ValueError("reviewed_at must use ISO date format YYYY-MM-DD") from exc
		with self._connect() as connection:
			row = connection.execute(
				"SELECT revision FROM privacy_activities WHERE tenant_id = ? AND activity_id = ?",
				(self.tenant_id, activity_id.strip()),
			).fetchone()
			revision = (row["revision"] if row else 0) + 1
			record_json = json.dumps(record, ensure_ascii=False, sort_keys=True)
			values = (
				self.tenant_id, activity_id.strip(), revision, "approved", "",
				record_json,
				reviewer.strip(), reviewed_at, evidence_ref.strip(), evidence_sha256.casefold(),
			)
			connection.execute(
				"""INSERT INTO privacy_activities (
					tenant_id, activity_id, revision, status, status_reason, record_json, reviewer,
					reviewed_at, evidence_ref, evidence_sha256
				) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
				ON CONFLICT(tenant_id, activity_id) DO UPDATE SET
					revision=excluded.revision, status=excluded.status,
					status_reason=excluded.status_reason,
					record_json=excluded.record_json, reviewer=excluded.reviewer,
					reviewed_at=excluded.reviewed_at, evidence_ref=excluded.evidence_ref,
					evidence_sha256=excluded.evidence_sha256""",
				values,
			)
			connection.execute(
				"""INSERT INTO privacy_activity_history (
					tenant_id, revision_id, activity_id, revision, status, status_reason, record_json,
					reviewer, reviewed_at, evidence_ref, evidence_sha256
				) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
				(self.tenant_id, str(uuid.uuid4()), activity_id.strip(), revision, "approved", "",
				 record_json, reviewer.strip(), reviewed_at, evidence_ref.strip(), evidence_sha256.casefold()),
			)
		return revision

	def revoke_privacy_activity(
		self,
		activity_id: str,
		*,
		reviewer: str,
		reviewed_at: str,
		reason: str,
		evidence_ref: str,
		evidence_sha256: str,
	) -> int:
		if not isinstance(reviewer, str) or not reviewer.strip():
			raise ValueError("A privacy reviewer identity is required")
		if not isinstance(reason, str) or not reason.strip():
			raise ValueError("A reason is required to revoke a privacy activity")
		try:
			date.fromisoformat(reviewed_at)
		except (TypeError, ValueError) as exc:
			raise ValueError("reviewed_at must use ISO date format YYYY-MM-DD") from exc
		evidence_ref = self._validate_evidence_reference(evidence_ref, evidence_sha256)
		with self._connect() as connection:
			row = connection.execute(
				"SELECT * FROM privacy_activities WHERE tenant_id = ? AND activity_id = ?",
				(self.tenant_id, activity_id),
			).fetchone()
			if row is None or row["status"] != "approved":
				raise ValueError(f"No active privacy activity to revoke: {activity_id}")
			revision = row["revision"] + 1
			reason = reason.strip()
			connection.execute(
				"""UPDATE privacy_activities SET revision = ?, status = 'revoked',
				status_reason = ?, reviewer = ?, reviewed_at = ?, evidence_ref = ?,
				evidence_sha256 = ? WHERE tenant_id = ? AND activity_id = ?""",
				(revision, reason, reviewer.strip(), reviewed_at, evidence_ref,
				 evidence_sha256.casefold(), self.tenant_id, activity_id),
			)
			connection.execute(
				"""INSERT INTO privacy_activity_history (
					tenant_id, revision_id, activity_id, revision, status, status_reason,
					record_json, reviewer, reviewed_at, evidence_ref, evidence_sha256
				) VALUES (?, ?, ?, ?, 'revoked', ?, ?, ?, ?, ?, ?)""",
				(self.tenant_id, str(uuid.uuid4()), activity_id, revision, reason,
				 row["record_json"], reviewer.strip(), reviewed_at, evidence_ref,
				 evidence_sha256.casefold()),
			)
		return revision

	def privacy_activity_history(self, activity_id: str) -> list[dict[str, Any]]:
		with self._connect() as connection:
			rows = connection.execute(
				"""SELECT revision, status, status_reason, record_json, reviewer,
				reviewed_at, evidence_ref, evidence_sha256
				FROM privacy_activity_history
				WHERE tenant_id = ? AND activity_id = ? ORDER BY revision""",
				(self.tenant_id, activity_id),
			).fetchall()
		return [
			{**dict(row), "record": json.loads(row["record_json"])}
			for row in rows
		]

	def privacy_activity_snapshot(
		self, activity_id: str, *, subject_tokens: list[str] | None = None,
	) -> dict[str, Any]:
		with self._connect() as connection:
			row = connection.execute(
				"SELECT * FROM privacy_activities WHERE tenant_id = ? AND activity_id = ?",
				(self.tenant_id, activity_id),
			).fetchone()
		if row is None or row["status"] != "approved":
			raise ValueError(f"No approved privacy activity record: {activity_id}")
		record = json.loads(row["record_json"])
		validate_privacy_activity(record)
		tokens = sorted({validate_subject_token(token) for token in (subject_tokens or [])})
		retention_start = date.fromisoformat(record["retention"]["effective_from"])
		retention_deadline = retention_start + timedelta(days=record["retention"]["period_days"])
		if date.today() >= retention_deadline:
			raise ValueError(f"Privacy activity retention period has expired: {activity_id}")
		consent_statuses: dict[str, str] = {}
		for token in tokens:
			with self._connect() as connection:
				consent = connection.execute(
					"""SELECT status FROM privacy_consents
					WHERE tenant_id = ? AND activity_id = ? AND subject_token = ?
					ORDER BY rowid DESC LIMIT 1""",
					(self.tenant_id, activity_id, token),
				).fetchone()
				blocking_request = connection.execute(
					"""SELECT request_type, status FROM data_subject_requests
					WHERE tenant_id = ? AND activity_id = ? AND subject_token = ?
					AND request_type IN ('erasure', 'restriction', 'withdraw_consent', 'objection')
					ORDER BY rowid DESC""",
					(self.tenant_id, activity_id, token),
				).fetchall()
			if record["consent"]["required"] and (
				consent is None or consent["status"] != "granted"
			):
				raise ValueError(f"Required consent is missing or withdrawn for activity {activity_id}")
			consent_statuses[token] = consent["status"] if consent else "not_required"
			if any(item["status"] not in ("completed", "rejected") for item in blocking_request):
				raise PermissionError(
					f"Unresolved data-subject request blocks activity {activity_id}")
			if any(
				item["request_type"] in ("erasure", "withdraw_consent", "restriction", "objection")
				and item["status"] == "completed"
				for item in blocking_request
			):
				raise PermissionError(
					f"Completed erasure, withdrawal, restriction, or objection blocks activity {activity_id}")
		return {
			"activity_id": activity_id,
			"revision": row["revision"],
			"status": row["status"],
			"status_reason": row["status_reason"],
			"record": record,
			"reviewer": row["reviewer"],
			"reviewed_at": row["reviewed_at"],
			"evidence_ref": row["evidence_ref"],
			"evidence_sha256": row["evidence_sha256"],
			"subject_tokens": tokens,
			"consent_statuses": consent_statuses,
		}

	def record_data_subject_consent(
		self,
		activity_id: str,
		subject_token: str,
		*,
		purpose: str,
		status: str,
		recorded_at: str,
		reviewer: str,
		evidence_ref: str,
		evidence_sha256: str,
	) -> str:
		if status not in ("granted", "withdrawn", "revoked"):
			raise ValueError("Consent status must be granted, withdrawn, or revoked")
		token = validate_subject_token(subject_token)
		self.privacy_activity_snapshot(activity_id)
		for field, value in (("purpose", purpose), ("reviewer", reviewer)):
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{field} must be documented")
		try:
			date.fromisoformat(recorded_at)
		except (TypeError, ValueError) as exc:
			raise ValueError("recorded_at must use ISO date format YYYY-MM-DD") from exc
		evidence_ref = self._validate_evidence_reference(evidence_ref, evidence_sha256)
		consent_id = str(uuid.uuid4())
		with self._connect() as connection:
			connection.execute(
				"""INSERT INTO privacy_consents (
					tenant_id, consent_id, activity_id, subject_token, purpose, status,
					recorded_at, reviewer, evidence_ref, evidence_sha256
				) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
				(self.tenant_id, consent_id, activity_id, token, purpose.strip(), status,
				 recorded_at, reviewer.strip(), evidence_ref.strip(), evidence_sha256.casefold()),
			)
		return consent_id

	def record_data_subject_request(
		self,
		activity_id: str,
		subject_token: str,
		request_type: str,
		*,
		status: str,
		updated_at: str,
		updated_by: str,
		evidence_ref: str,
		evidence_sha256: str,
	) -> str:
		request_types = {
			"access", "rectification", "erasure", "restriction", "objection",
			"portability", "withdraw_consent",
		}
		statuses = {"received", "identity_verified", "in_progress", "completed", "rejected"}
		if request_type not in request_types or status not in statuses:
			raise ValueError("Unsupported data-subject request type or status")
		if status != "received":
			raise ValueError("A data-subject request must be opened in received status")
		token = validate_subject_token(subject_token)
		self.privacy_activity_snapshot(activity_id)
		for field, value in (("updated_by", updated_by),):
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{field} must be documented")
		evidence_ref = self._validate_evidence_reference(evidence_ref, evidence_sha256)
		try:
			date.fromisoformat(updated_at)
		except (TypeError, ValueError) as exc:
			raise ValueError("updated_at must use ISO date format YYYY-MM-DD") from exc
		request_id = str(uuid.uuid4())
		details = json.dumps({"contains_direct_identifiers": False}, sort_keys=True)
		with self._connect() as connection:
			connection.execute(
				"""INSERT INTO data_subject_requests (
					tenant_id, request_id, activity_id, subject_token, request_type, status,
					opened_at, updated_at, updated_by, evidence_ref, evidence_sha256, details_json
					) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
				(self.tenant_id, request_id, activity_id, token, request_type, status,
					 updated_at, updated_at, updated_by.strip(), evidence_ref, evidence_sha256.casefold(), details),
			)
			connection.execute(
				"""INSERT INTO data_subject_request_history (
					tenant_id, event_id, request_id, status, updated_at, updated_by,
						evidence_ref, evidence_sha256, details_json
					) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
				(self.tenant_id, str(uuid.uuid4()), request_id, status, updated_at,
					 updated_by.strip(), evidence_ref, evidence_sha256.casefold(), details),
			)
		return request_id

	def update_data_subject_request(
		self,
		request_id: str,
		*,
		status: str,
		updated_at: str,
		updated_by: str,
		evidence_ref: str,
		evidence_sha256: str,
	) -> None:
		order = {"received": 0, "identity_verified": 1, "in_progress": 2, "completed": 3, "rejected": 3}
		if status not in order:
			raise ValueError("Unsupported data-subject request status")
		if any(not isinstance(value, str) or not value.strip() for value in (updated_by, evidence_ref)):
			raise ValueError("updated_by and evidence_ref must be documented")
		try:
			date.fromisoformat(updated_at)
		except (TypeError, ValueError) as exc:
			raise ValueError("updated_at must use ISO date format YYYY-MM-DD") from exc
		with self._connect() as connection:
			row = connection.execute(
				"SELECT * FROM data_subject_requests WHERE tenant_id = ? AND request_id = ?",
				(self.tenant_id, request_id),
			).fetchone()
			if row is None:
				raise ValueError(f"Unknown data-subject request: {request_id}")
			if row["status"] in ("completed", "rejected") or (
				status != "rejected" and order[status] != order[row["status"]] + 1
			):
				raise ValueError("Data-subject request status must advance one step or enter a terminal state")
			evidence_ref = self._validate_evidence_reference(evidence_ref, evidence_sha256)
			details = json.dumps({"contains_direct_identifiers": False}, sort_keys=True)
			connection.execute(
				"""UPDATE data_subject_requests SET status = ?, updated_at = ?,
				updated_by = ?, evidence_ref = ?, evidence_sha256 = ?
				WHERE tenant_id = ? AND request_id = ?""",
				(status, updated_at, updated_by.strip(), evidence_ref, evidence_sha256.casefold(),
				 self.tenant_id, request_id),
			)
			connection.execute(
				"""INSERT INTO data_subject_request_history (
					tenant_id, event_id, request_id, status, updated_at, updated_by,
					evidence_ref, evidence_sha256, details_json
				) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
				(self.tenant_id, str(uuid.uuid4()), request_id, status, updated_at,
				 updated_by.strip(), evidence_ref, evidence_sha256.casefold(), details),
			)

	def data_subject_request_history(self, request_id: str) -> list[dict[str, Any]]:
		with self._connect() as connection:
			rows = connection.execute(
				"""SELECT status, updated_at, updated_by, evidence_ref, evidence_sha256, details_json
				FROM data_subject_request_history
				WHERE tenant_id = ? AND request_id = ? ORDER BY rowid""",
				(self.tenant_id, request_id),
			).fetchall()
		return [
			{**dict(row), "details": json.loads(row["details_json"])}
			for row in rows
		]

	def register_source(self, *, dataset_name: str, original_source: str, publisher: str,
					source_url: str = "", author_rightsholder: str = "unknown",
					license_name: str = "unknown", license_version: str = "unknown",
					commercial_ml_training_permission: bool | None = None,
					ai_training_permission: bool | None = None,
					acquisition_method: str, source_type: str,
					modification_restrictions: str, redistribution_restrictions: str,
					attribution_requirements: str, date_acquired: str,
					category: str, health_content_review_status: str = "not_applicable",
					public_domain_jurisdiction: str = "",
					public_domain_verification: str = "",
					tokenizer_category: str | None = None,
					privacy_activity_id: str = "") -> str:
		for name, value in (("dataset_name", dataset_name), ("original_source", original_source),
						("publisher", publisher),
						("modification_restrictions", modification_restrictions),
						("redistribution_restrictions", redistribution_restrictions),
						("attribution_requirements", attribution_requirements), ("date_acquired", date_acquired),
						("acquisition_method", acquisition_method)):
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{name} must be documented")
		if source_type not in SOURCE_TYPES:
			raise ValueError(f"source_type must be one of: {', '.join(SOURCE_TYPES)}")
		if category not in CATEGORIES:
			raise ValueError(f"category must be one of: {', '.join(CATEGORIES)}")
		if tokenizer_category is not None and tokenizer_category not in TOKENIZER_CATEGORIES:
			raise ValueError(
				f"tokenizer_category must be one of: {', '.join(TOKENIZER_CATEGORIES)}")
		if health_content_review_status not in ("pending", "approved", "restricted", "not_applicable"):
			raise ValueError("health_content_review_status must be pending, approved, restricted, or not_applicable")
		try:
			date.fromisoformat(date_acquired)
		except ValueError as exc:
			raise ValueError("date_acquired must use ISO date format YYYY-MM-DD") from exc
		if commercial_ml_training_permission not in (True, False, None):
			raise ValueError("commercial_ml_training_permission must be true, false, or unknown")
		if ai_training_permission not in (True, False, None):
			raise ValueError("ai_training_permission must be true, false, or unknown")
		if privacy_activity_id:
			self.privacy_activity_snapshot(privacy_activity_id)
		source_id = str(uuid.uuid4())
		with self._connect() as connection:
			connection.execute("""INSERT INTO sources (
				tenant_id, source_id, dataset_name, original_source, publisher, source_url, author_rightsholder,
				license_name, license_version, commercial_ml_training_permission, ai_training_permission,
				acquisition_method, source_type, public_domain_jurisdiction, public_domain_verification,
				modification_restrictions, redistribution_restrictions, attribution_requirements,
				date_acquired, category, tokenizer_category, health_content_review_status,
				privacy_activity_id, registered_at
			) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
				self.tenant_id, source_id, dataset_name.strip(), original_source.strip(), publisher.strip(),
				source_url.strip(), author_rightsholder.strip() or "unknown", license_name.strip() or "unknown",
				license_version.strip() or "unknown",
				None if commercial_ml_training_permission is None else int(commercial_ml_training_permission),
				None if ai_training_permission is None else int(ai_training_permission), acquisition_method.strip(),
				source_type, public_domain_jurisdiction.strip(), public_domain_verification.strip(),
				modification_restrictions.strip(), redistribution_restrictions.strip(),
				attribution_requirements.strip(), date_acquired, category, tokenizer_category, health_content_review_status,
				privacy_activity_id, datetime.now(timezone.utc).isoformat(),
			))
		return source_id

	def register_document(self, source_id: str, path: Path, document_name: str | None = None,
					  text_field: str | None = None, name_field: str | None = None,
					  split_group_id: str | None = None,
					  subject_tokens: list[str] | None = None) -> str:
		path = path.resolve(strict=True)
		if not path.is_file():
			raise ValueError("document path must be a regular file")
		if split_group_id is not None and (
			not isinstance(split_group_id, str) or not split_group_id.strip()
		):
			raise ValueError("split_group_id must be a non-empty opaque identifier")
		document_id = str(uuid.uuid4())
		metadata = {"text_field": text_field, "name_field": name_field}
		if split_group_id is not None:
			metadata["split_group_id"] = split_group_id.strip()
		tokens = sorted({validate_subject_token(token) for token in (subject_tokens or [])})
		if tokens:
			metadata["subject_tokens"] = tokens
		with self._connect() as connection:
			source = connection.execute(
				"SELECT privacy_activity_id FROM sources WHERE source_id = ? AND tenant_id = ?",
				(source_id, self.tenant_id),
			).fetchone()
			if source is None:
				raise ValueError(f"Unknown source_id: {source_id}")
			if source["privacy_activity_id"]:
				activity = self.privacy_activity_snapshot(
					source["privacy_activity_id"], subject_tokens=tokens)
				if activity["record"]["personal_data_processed"] and not tokens:
					raise ValueError(
						"Personal-data documents must include opaque subject_tokens for consent and rights enforcement")
				if not activity["record"]["personal_data_processed"] and tokens:
					raise ValueError("subject_tokens are not permitted for an activity assessed as non-personal")
			try:
				connection.execute("""INSERT INTO documents
				(tenant_id, document_id, source_id, document_name, raw_path, document_sha256, metadata_json)
				VALUES (?, ?, ?, ?, ?, ?, ?)""", (
					self.tenant_id, document_id, source_id, document_name or path.name, str(path), self.sha256_file(path),
					json.dumps(metadata, sort_keys=True),
				))
			except sqlite3.IntegrityError as exc:
				raise ValueError("Document is already registered for this source") from exc
		return document_id

	def review_document(self, document_id: str, *, status: str, reviewer: str,
					reviewed_at: str, evidence_ref: str, evidence_sha256: str,
					details: dict[str, Any], approval_expires_at: str | None = None) -> None:
		if status not in APPROVAL_STATUSES:
			raise ValueError(f"status must be one of: {', '.join(APPROVAL_STATUSES)}")
		if not isinstance(reviewer, str) or not reviewer.strip() or not isinstance(evidence_ref, str) or not evidence_ref.strip():
			raise ValueError("A reviewer and evidence_ref are required for every review decision")
		if not isinstance(details, dict):
			raise ValueError("Review details must be a JSON object")
		if len(evidence_sha256) != 64 or any(char not in "0123456789abcdef" for char in evidence_sha256.casefold()):
			raise ValueError("evidence_sha256 must be a 64-character SHA-256 hex digest")
		evidence_path = Path(evidence_ref)
		if not evidence_path.is_absolute():
			evidence_path = self.path.parent / evidence_path
		if evidence_path.is_file():
			actual_evidence_sha256 = self.sha256_file(evidence_path)
			if actual_evidence_sha256 != evidence_sha256.casefold():
				raise ValueError("Evidence file checksum does not match evidence_sha256")
		elif not evidence_ref.startswith(("https://", "http://")):
			raise ValueError("evidence_ref must identify a local evidence file or an HTTP(S) source")
		try:
			date.fromisoformat(reviewed_at[:10])
			if approval_expires_at:
				date.fromisoformat(approval_expires_at)
		except ValueError as exc:
			raise ValueError("reviewed_at and approval_expires_at must use ISO dates") from exc
		with self._connect() as connection:
			row = connection.execute("""SELECT d.document_id
				FROM documents d JOIN sources s USING(source_id)
				WHERE d.document_id = ? AND d.tenant_id = ? AND s.tenant_id = ?""",
				(document_id, self.tenant_id, self.tenant_id)).fetchone()
			if row is None:
				raise ValueError(f"Unknown document_id: {document_id}")
			connection.execute("""UPDATE documents SET approval_status = ?, reviewed_at = ?, reviewer = ?,
				evidence_ref = ?, evidence_sha256 = ?, review_details = ?, approval_expires_at = ?
				WHERE document_id = ? AND tenant_id = ?""", (status, reviewed_at, reviewer.strip(), evidence_ref.strip(),
				evidence_sha256.casefold(), json.dumps(details, sort_keys=True), approval_expires_at,
				document_id, self.tenant_id))
			connection.execute("""INSERT INTO approval_history (
				tenant_id, review_id, document_id, status, reviewer, reviewed_at,
				evidence_ref, evidence_sha256, details_json
			) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
				self.tenant_id, str(uuid.uuid4()), document_id, status, reviewer.strip(), reviewed_at,
				evidence_ref.strip(), evidence_sha256.casefold(), json.dumps(details, sort_keys=True),
			))

	def review_dataset(self, source_id: str, document_ids: list[str], *, status: str,
				   decision_maker: str, decided_at: str, evidence_ref: str,
				   evidence_sha256: str, details: dict[str, Any],
				   approval_expires_at: str | None = None,
				   decision_role: str = "Founder and Project Owner") -> str:
		"""Record a founder decision for an explicit set of source documents."""
		if status not in APPROVAL_STATUSES:
			raise ValueError(f"status must be one of: {', '.join(APPROVAL_STATUSES)}")
		if not isinstance(decision_maker, str) or not decision_maker.strip():
			raise ValueError("A decision_maker identity is required")
		if not isinstance(decision_role, str) or not decision_role.strip():
			raise ValueError("A decision_role is required")
		if decision_role.strip() != "Founder and Project Owner":
			raise ValueError("Only the Founder and Project Owner role may record final dataset decisions")
		if not isinstance(details, dict):
			raise TypeError("Decision details must be a JSON object")
		if not isinstance(document_ids, list) or any(
			not isinstance(document_id, str) or not document_id.strip() for document_id in document_ids
		):
			raise ValueError("document_ids must be a list of non-empty document ID strings")
		ids = sorted(set(document_ids))
		if not ids:
			raise ValueError("Select one or more exact document IDs for the dataset decision")
		if not isinstance(evidence_ref, str) or not evidence_ref.strip():
			raise ValueError("evidence_ref must identify local evidence or an HTTP(S) source")
		if not isinstance(evidence_sha256, str) or len(evidence_sha256) != 64 or any(
			char not in "0123456789abcdef" for char in evidence_sha256.casefold()
		):
			raise ValueError("evidence_sha256 must be a 64-character SHA-256 hex digest")
		evidence_path = Path(evidence_ref)
		if not evidence_path.is_absolute():
			evidence_path = self.path.parent / evidence_path
		if evidence_path.is_file():
			if self.sha256_file(evidence_path) != evidence_sha256.casefold():
				raise ValueError("Evidence file checksum does not match evidence_sha256")
		elif not isinstance(evidence_ref, str) or not evidence_ref.startswith(("https://", "http://")):
			raise ValueError("evidence_ref must identify a local evidence file or an HTTP(S) source")
		try:
			date.fromisoformat(decided_at[:10])
			if approval_expires_at:
				date.fromisoformat(approval_expires_at)
		except (TypeError, ValueError) as exc:
			raise ValueError("decided_at and approval_expires_at must use ISO dates") from exc

		if not isinstance(details.get("decision_rationale"), str) or not details["decision_rationale"].strip():
			raise ValueError("A decision_rationale is required for every dataset decision")
		if not isinstance(details.get("assessment_summary"), str) or not details["assessment_summary"].strip():
			raise ValueError("A concise assessment_summary is required for every dataset decision")
		if not isinstance(details.get("assessment_prepared_by"), str) or not details["assessment_prepared_by"].strip():
			raise ValueError("assessment_prepared_by is required")
		evidence_reviewed = details.get("evidence_reviewed")
		if not isinstance(evidence_reviewed, list) or not evidence_reviewed or any(
			not isinstance(item, str) or not item.strip() for item in evidence_reviewed
		):
			raise ValueError("evidence_reviewed must list the materials considered for every dataset decision")
		assessment = details.get("risk_assessment")
		if not isinstance(assessment, dict) or any(
			not isinstance(assessment.get(area), str) or not assessment[area].strip()
			for area in RISK_AREAS
		):
			raise ValueError(f"risk_assessment must document: {', '.join(RISK_AREAS)}")
		unresolved = assessment.get("unresolved_issues", [])
		blockers = assessment.get("blocking_issues", [])
		if not isinstance(unresolved, list):
			raise TypeError("risk_assessment.unresolved_issues must be a list")
		for issue in unresolved:
			if (
				not isinstance(issue, dict)
				or not isinstance(issue.get("issue"), str)
				or not issue["issue"].strip()
				or not isinstance(issue.get("required_action"), str)
				or not issue["required_action"].strip()
				or not isinstance(issue.get("applies_to_uses"), list)
				or any(use not in TRAINING_PURPOSES for use in issue["applies_to_uses"])
			):
				raise ValueError(
					"Each unresolved issue must identify the issue, required_action, and affected training uses")
		if not isinstance(blockers, list):
			raise TypeError("risk_assessment.blocking_issues must be a list")
		for blocker in blockers:
			if not isinstance(blocker, dict) or not isinstance(blocker.get("issue"), str) or not blocker["issue"].strip():
				raise ValueError("Each blocking issue must include a description")
			applies_to = blocker.get("applies_to_uses")
			if not isinstance(applies_to, list) or any(use not in TRAINING_PURPOSES for use in applies_to):
				raise ValueError("Each blocking issue must list the training purposes it blocks")

		allowed_uses = details.get("allowed_uses", [])
		if status in ("approved", "restricted"):
			if not isinstance(allowed_uses, list) or not allowed_uses or any(
				use not in TRAINING_PURPOSES for use in allowed_uses
			):
				raise ValueError(
					f"Approved or restricted decisions require allowed_uses from: {', '.join(TRAINING_PURPOSES)}")
			if len(set(allowed_uses)) != len(allowed_uses):
				raise ValueError("allowed_uses must not contain duplicates")
			if not isinstance(details.get("decision_rationale"), str) or not details["decision_rationale"].strip():
				raise ValueError("A decision_rationale is required")
		with self._connect() as connection:
			source = connection.execute(
				"SELECT source_id FROM sources WHERE source_id = ? AND tenant_id = ?",
				(source_id, self.tenant_id),
			).fetchone()
			if source is None:
				raise ValueError(f"Unknown source_id: {source_id}")
			rows = connection.execute(
				f"""SELECT document_id FROM documents
				WHERE source_id = ? AND tenant_id = ? AND document_id IN ({','.join('?' for _ in ids)})""",
				(source_id, self.tenant_id, *ids),
			).fetchall()
			if {row["document_id"] for row in rows} != set(ids):
				raise ValueError("Every selected document must belong to this source and tenant")
			decision_id = str(uuid.uuid4())
			decision_details = {
				**details,
				"decision_maker": decision_maker.strip(),
				"decision_role": decision_role.strip(),
				"decision_id": decision_id,
				"approval_expires_at": approval_expires_at,
				"dataset_source_id": source_id,
				"selected_document_ids": ids,
				"internal_decision_only": True,
				"does_not_grant_third_party_rights": True,
			}
			details_json = json.dumps(decision_details, sort_keys=True)
			connection.execute("""INSERT INTO dataset_approval_history (
				tenant_id, decision_id, source_id, status, decision_maker, decision_role,
				decided_at, approval_expires_at, evidence_ref, evidence_sha256, document_ids_json, details_json
			) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
				self.tenant_id, decision_id, source_id, status, decision_maker.strip(),
				decision_role.strip(), decided_at, approval_expires_at, evidence_ref.strip(), evidence_sha256.casefold(),
				json.dumps(ids), details_json,
			))
			for document_id in ids:
				connection.execute("""UPDATE documents SET approval_status = ?, reviewed_at = ?,
					reviewer = ?, evidence_ref = ?, evidence_sha256 = ?, review_details = ?,
					approval_expires_at = ? WHERE document_id = ? AND tenant_id = ?""", (
					status, decided_at, decision_maker.strip(), evidence_ref.strip(),
					evidence_sha256.casefold(), details_json, approval_expires_at,
					document_id, self.tenant_id,
				))
				connection.execute("""INSERT INTO approval_history (
					tenant_id, review_id, document_id, status, reviewer, reviewed_at,
					evidence_ref, evidence_sha256, details_json
				) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
					self.tenant_id, str(uuid.uuid4()), document_id, status,
					decision_maker.strip(), decided_at, evidence_ref.strip(),
					evidence_sha256.casefold(), details_json,
				))
		return decision_id

	def record_authority_decision(
		self,
		source_id: str,
		document_ids: list[str],
		*,
		purpose: str,
		authority_role: str,
		decision: str,
		identity: str,
		decided_at: str,
		rationale: str,
		conditions: list[str] | None = None,
		evidence_references: list[str] | None = None,
		expires_at: str | None = None,
	) -> str:
		"""Append one authority's use-specific decision for an explicit document set."""
		if purpose not in DATASET_APPROVAL_PURPOSES:
				raise ValueError(f"purpose must be one of: {', '.join(DATASET_APPROVAL_PURPOSES)}")
		if authority_role not in AUTHORITY_ROLES:
				raise ValueError(f"authority_role must be one of: {', '.join(AUTHORITY_ROLES)}")
		if decision not in AUTHORITY_DECISIONS:
				raise ValueError(f"decision must be one of: {', '.join(AUTHORITY_DECISIONS)}")
		if purpose == "internal_research" and decision == "APPROVED_FOR_TRAINING":
				raise ValueError(
					"internal_research must use APPROVED_WITH_CONDITIONS with a human-only scope")
		for field, value in (("identity", identity), ("rationale", rationale)):
				if not isinstance(value, str) or not value.strip():
					raise ValueError(f"{field} must be a non-empty string")
		try:
				date.fromisoformat(decided_at)
				if expires_at:
					date.fromisoformat(expires_at)
		except (TypeError, ValueError) as exc:
				raise ValueError("decided_at and expires_at must use ISO dates") from exc
		if not isinstance(document_ids, list) or not document_ids or any(
				not isinstance(document_id, str) or not document_id.strip()
				for document_id in document_ids
		):
				raise ValueError("document_ids must be a non-empty list of document IDs")
		ids = sorted(set(document_ids))
		conditions = [] if conditions is None else conditions
		evidence_references = [] if evidence_references is None else evidence_references
		for name, values in (("conditions", conditions), ("evidence_references", evidence_references)):
				if not isinstance(values, list) or any(
					not isinstance(value, str) or not value.strip() for value in values
				):
					raise ValueError(f"{name} must be a list of non-empty strings")
		if decision == "APPROVED_WITH_CONDITIONS" and not conditions:
				raise ValueError("APPROVED_WITH_CONDITIONS requires clearly stated conditions")

		with self._connect() as connection:
				source = connection.execute(
					"SELECT source_id FROM sources WHERE source_id = ? AND tenant_id = ?",
					(source_id, self.tenant_id),
				).fetchone()
				if source is None:
					raise ValueError(f"Unknown source_id: {source_id}")
				rows = connection.execute(
					f"""SELECT document_id FROM documents
					WHERE source_id = ? AND tenant_id = ?
					AND document_id IN ({','.join('?' for _ in ids)})""",
					(source_id, self.tenant_id, *ids),
				).fetchall()
				if {row["document_id"] for row in rows} != set(ids):
					raise ValueError("Every selected document must belong to this source and tenant")
				decision_id = str(uuid.uuid4())
				connection.execute(
					"""INSERT INTO authority_decisions (
						tenant_id, decision_id, source_id, authority_role, decision, identity,
						decided_at, rationale, conditions_json, evidence_references_json, expires_at
					) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
					(
						self.tenant_id, decision_id, source_id, authority_role, decision,
						identity.strip(), decided_at, rationale.strip(),
						json.dumps(conditions, ensure_ascii=False),
						json.dumps(evidence_references, ensure_ascii=False), expires_at,
					),
				)
				connection.executemany(
					"""INSERT INTO authority_decision_documents (decision_id, document_id, purpose)
					VALUES (?, ?, ?)""",
					[(decision_id, document_id, purpose) for document_id in ids],
				)
		return decision_id

	def authority_decision_history(
		self, source_id: str, *, document_id: str | None = None, purpose: str | None = None
	) -> list[dict[str, Any]]:
		if purpose is not None and purpose not in DATASET_APPROVAL_PURPOSES:
				raise ValueError(f"purpose must be one of: {', '.join(DATASET_APPROVAL_PURPOSES)}")
		query = """SELECT ad.*, addoc.document_id, addoc.purpose
				FROM authority_decisions ad
				JOIN authority_decision_documents addoc USING(decision_id)
				WHERE ad.tenant_id = ? AND ad.source_id = ?"""
		parameters: list[Any] = [self.tenant_id, source_id]
		if document_id is not None:
				query += " AND addoc.document_id = ?"
				parameters.append(document_id)
		if purpose is not None:
				query += " AND addoc.purpose = ?"
				parameters.append(purpose)
		query += " ORDER BY ad.rowid, addoc.document_id"
		with self._connect() as connection:
				rows = connection.execute(query, parameters).fetchall()
		return [{
				**dict(row),
				"conditions": json.loads(row["conditions_json"]),
				"evidence_references": json.loads(row["evidence_references_json"]),
		} for row in rows]

	def training_approval_status(self, document_id: str, *, purpose: str) -> dict[str, Any]:
		"""Resolve current decisions without granting authority to missing documentation."""
		if purpose not in DATASET_APPROVAL_PURPOSES:
				raise ValueError(f"purpose must be one of: {', '.join(DATASET_APPROVAL_PURPOSES)}")
		with self._connect() as connection:
				source = connection.execute(
					"""SELECT s.source_id, s.commercial_ml_training_permission, s.ai_training_permission
					FROM documents d JOIN sources s
					ON d.source_id = s.source_id AND d.tenant_id = s.tenant_id
					WHERE d.document_id = ? AND d.tenant_id = ?""",
					(document_id, self.tenant_id),
				).fetchone()
				if source is None:
					raise ValueError(f"Unknown document_id: {document_id}")
				rows = connection.execute(
					"""SELECT ad.*, addoc.purpose FROM authority_decisions ad
					JOIN authority_decision_documents addoc USING(decision_id)
					WHERE ad.tenant_id = ? AND addoc.document_id = ? AND addoc.purpose = ?
					ORDER BY ad.rowid DESC""",
					(self.tenant_id, document_id, purpose),
				).fetchall()

		latest: dict[str, dict[str, Any]] = {}
		today = date.today().isoformat()
		for row in rows:
				role = row["authority_role"]
				if (
					role not in latest
					and (not row["expires_at"] or row["expires_at"] >= today)
				):
					latest[role] = {
						"decision_id": row["decision_id"],
						"authority_role": role,
						"decision": row["decision"],
						"identity": row["identity"],
						"decided_at": row["decided_at"],
						"rationale": row["rationale"],
						"conditions": json.loads(row["conditions_json"]),
						"evidence_references": json.loads(row["evidence_references_json"]),
						"expires_at": row["expires_at"],
					}
		restrictions = []
		commercial_scope_restricted = source["commercial_ml_training_permission"] == 0
		if commercial_scope_restricted:
				restrictions.append("commercial_ml_training_not_permitted")
		if purpose == "commercial_deployment" and commercial_scope_restricted:
				restrictions.append("commercial_deployment_not_permitted")
		if purpose != "internal_research" and source["ai_training_permission"] == 0:
				restrictions.append("ai_training_not_permitted")
		if (
			"commercial_deployment_not_permitted" in restrictions
			or "ai_training_not_permitted" in restrictions
		):
				status = "RESTRICTED_BY_LAW_OR_LICENCE"
		else:
				decisions = {item["decision"] for item in latest.values()}
				if "RESTRICTED_BY_LAW_OR_LICENCE" in decisions:
					status = "RESTRICTED_BY_LAW_OR_LICENCE"
				elif "REJECTED" in decisions:
					status = "REJECTED"
				elif "DEFERRED" in decisions:
					status = "DEFERRED"
				else:
					missing = next((role for role in AUTHORITY_ROLES if role not in latest), None)
					if missing == AUTHORITY_ROLES[0]:
						status = "PENDING_COMPLIANCE_REVIEW"
					elif missing == AUTHORITY_ROLES[1]:
						status = "PENDING_CLINICAL_REVIEW"
					elif missing == AUTHORITY_ROLES[2]:
						status = "PENDING_CEO_APPROVAL"
					elif (
						purpose == "internal_research"
						or (purpose in TRAINING_PURPOSES and commercial_scope_restricted)
						or any(
							item["decision"] == "APPROVED_WITH_CONDITIONS"
							for item in latest.values()
						)
					):
						status = "APPROVED_WITH_CONDITIONS"
					else:
						status = "APPROVED_FOR_TRAINING"
		return {
				"status": status,
				"purpose": purpose,
				"authority_decisions": [latest[role] for role in AUTHORITY_ROLES if role in latest],
				"restrictions": restrictions,
				"conditions": list(dict.fromkeys(
					condition for role in AUTHORITY_ROLES if role in latest
					for condition in latest[role]["conditions"]
				)) + (
					[COMMERCIAL_SCOPE_CONDITION]
					if purpose in TRAINING_PURPOSES and commercial_scope_restricted
					else []
				),
		}

	def authority_approval_snapshot(
		self, document_ids: list[str] | set[str], *, purpose: str
	) -> dict[str, Any]:
		ids = sorted(set(document_ids))
		if not ids or any(not isinstance(document_id, str) or not document_id for document_id in ids):
				raise ValueError("An approval snapshot requires non-empty document IDs")
		all_documents = {item["document_id"]: item for item in self.all_documents()}
		if not set(ids).issubset(all_documents):
				raise ValueError("Approval snapshot references an unknown or cross-tenant document")
		documents = {}
		for document_id in ids:
			row = all_documents[document_id]
			governance_review = _validate_training_governance_review(row)
			activity_id = row.get("privacy_activity_id")
			if not isinstance(activity_id, str) or not activity_id:
				raise ValueError(
					f"Source has no approved privacy activity record: {row['source_id']}")
			metadata = json.loads(row.get("metadata_json") or "{}")
			subject_tokens = metadata.get("subject_tokens", [])
			if not isinstance(subject_tokens, list):
				raise ValueError(f"Invalid subject token mapping: {document_id}")
			privacy_activity = self.privacy_activity_snapshot(
				activity_id, subject_tokens=subject_tokens)
			if privacy_activity["record"]["personal_data_processed"] and not subject_tokens:
				raise ValueError(
					f"Personal-data document has no subject token mapping: {document_id}")
			if not privacy_activity["record"]["personal_data_processed"] and subject_tokens:
				raise ValueError(
					f"Non-personal activity has unexpected subject tokens: {document_id}")
			approval = self.training_approval_status(document_id, purpose=purpose)
			if approval["status"] not in (
				"APPROVED_FOR_TRAINING", "APPROVED_WITH_CONDITIONS"
			):
				raise ValueError(
					f"Document is not approved for {purpose}: {approval['status']} ({document_id})"
				)
			documents[document_id] = {
				"document": {
					key: row[key] for key in (
						"document_id", "source_id", "document_name", "document_sha256", "metadata_json"
					)
				},
				"governance_review": governance_review,
				"privacy_activity": privacy_activity,
				"source": {
					key: row[key] for key in (
						"source_id", "dataset_name", "original_source", "publisher", "source_url",
						"author_rightsholder", "license_name", "license_version",
						"commercial_ml_training_permission", "ai_training_permission",
						"acquisition_method", "source_type", "public_domain_jurisdiction",
						"public_domain_verification", "modification_restrictions",
						"redistribution_restrictions", "attribution_requirements",
						"date_acquired", "category", "tokenizer_category",
						"health_content_review_status", "privacy_activity_id",
					)
				},
				"approval": approval,
			}
		snapshot: dict[str, Any] = {
				"schema_version": 2,
				"registry_path": str(self.path),
				"tenant_id": self.tenant_id,
				"purpose": purpose,
				"documents": documents,
		}
		canonical = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
		snapshot["snapshot_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
		return snapshot

	def dataset_decision_history(self, source_id: str) -> list[dict[str, Any]]:
		"""Return append-only management decision history for one source."""
		with self._connect() as connection:
			rows = connection.execute(
				"""SELECT * FROM dataset_approval_history
				WHERE tenant_id = ? AND source_id = ? ORDER BY rowid""",
				(self.tenant_id, source_id),
			).fetchall()
			return [
				{**dict(row), "document_ids": json.loads(row["document_ids_json"]),
				 "details": json.loads(row["details_json"])}
				for row in rows
			]

	def get_document(self, document_id: str) -> dict[str, Any] | None:
		with self._connect() as connection:
			row = connection.execute("""SELECT d.*, s.dataset_name, s.original_source, s.publisher,
				s.source_url, s.author_rightsholder, s.license_name, s.license_version,
				s.commercial_ml_training_permission, s.ai_training_permission, s.acquisition_method,
				s.source_type, s.public_domain_jurisdiction, s.public_domain_verification,
				s.modification_restrictions,
				s.redistribution_restrictions, s.attribution_requirements, s.date_acquired,
				s.category, s.tokenizer_category, s.health_content_review_status
				, s.privacy_activity_id
				FROM documents d JOIN sources s ON d.source_id = s.source_id AND d.tenant_id = s.tenant_id
				WHERE d.document_id = ? AND d.tenant_id = ?""",
				(document_id, self.tenant_id)).fetchone()
			return dict(row) if row else None

	def all_documents(self) -> list[dict[str, Any]]:
		with self._connect() as connection:
			rows = connection.execute("""SELECT d.*, s.dataset_name, s.original_source, s.publisher,
				s.source_url, s.author_rightsholder, s.license_name, s.license_version,
				s.commercial_ml_training_permission, s.ai_training_permission, s.acquisition_method,
				s.source_type, s.public_domain_jurisdiction, s.public_domain_verification,
				s.modification_restrictions,
				s.redistribution_restrictions, s.attribution_requirements, s.date_acquired,
				s.category, s.tokenizer_category, s.health_content_review_status
				, s.privacy_activity_id
				FROM documents d JOIN sources s ON d.source_id = s.source_id AND d.tenant_id = s.tenant_id
				WHERE d.tenant_id = ? ORDER BY d.document_id""", (self.tenant_id,)).fetchall()
			return [dict(row) for row in rows]

	def approved_documents(self, *, purpose: str | None = None) -> list[dict[str, Any]]:
		if purpose is not None and purpose not in DATASET_APPROVAL_PURPOSES:
			raise ValueError(f"purpose must be one of: {', '.join(DATASET_APPROVAL_PURPOSES)}")
		result = []
		for item in self.all_documents():
			purposes = (purpose,) if purpose else TRAINING_PURPOSES
			approvals = [
				self.training_approval_status(item["document_id"], purpose=use)
				for use in purposes
			]
			if not all(approval["status"] in (
				"APPROVED_FOR_TRAINING", "APPROVED_WITH_CONDITIONS"
			) for approval in approvals):
				continue
			item["approval_status"] = (
				"APPROVED_WITH_CONDITIONS"
				if any(a["status"] == "APPROVED_WITH_CONDITIONS" for a in approvals)
				else "APPROVED_FOR_TRAINING"
			)
			item["authority_decisions"] = approvals[0]["authority_decisions"]
			item["approval_conditions"] = approvals[0]["conditions"]
			result.append(item)
		return result

	def approval_snapshot(self, document_ids: list[str] | set[str]) -> dict[str, Any]:
		"""Capture approval-relevant source/document state for a prepared corpus."""
		ids = sorted(set(document_ids))
		if not ids or any(not isinstance(document_id, str) or not document_id for document_id in ids):
			raise ValueError("An approval snapshot requires non-empty document IDs")
		placeholders = ",".join("?" for _ in ids)
		source_fields = (
			"source_id", "dataset_name", "original_source", "publisher", "source_url",
			"author_rightsholder", "license_name", "license_version",
			"commercial_ml_training_permission", "ai_training_permission",
			"acquisition_method", "source_type", "public_domain_jurisdiction",
			"public_domain_verification", "modification_restrictions",
			"redistribution_restrictions", "attribution_requirements", "date_acquired",
			"category", "tokenizer_category", "health_content_review_status",
			"privacy_activity_id",
		)
		document_fields = (
			"document_id", "source_id", "document_name", "document_sha256", "metadata_json",
			"approval_status", "reviewed_at", "reviewer", "evidence_ref",
			"evidence_sha256", "review_details", "approval_expires_at",
		)
		with self._connect() as connection:
			rows = connection.execute(
				f"""SELECT d.*, s.dataset_name, s.original_source, s.publisher, s.source_url,
					s.author_rightsholder, s.license_name, s.license_version,
					s.commercial_ml_training_permission, s.ai_training_permission,
					s.acquisition_method, s.source_type, s.public_domain_jurisdiction,
					s.public_domain_verification, s.modification_restrictions,
					s.redistribution_restrictions, s.attribution_requirements,
					s.date_acquired, s.category, s.tokenizer_category, s.health_content_review_status,
					s.privacy_activity_id
					FROM documents d JOIN sources s
					ON d.source_id = s.source_id AND d.tenant_id = s.tenant_id
					WHERE d.tenant_id = ? AND d.document_id IN ({placeholders})""",
				(self.tenant_id, *ids),
			).fetchall()
			if {row["document_id"] for row in rows} != set(ids):
				raise ValueError("Approval snapshot references an unknown or cross-tenant document")
			documents: dict[str, Any] = {}
			for row in rows:
				try:
					review_details = json.loads(row["review_details"] or "{}")
				except json.JSONDecodeError as exc:
					raise ValueError(f"Document review record is invalid: {row['document_id']}") from exc
				if (
					row["approval_status"] not in ("approved", "restricted")
					or (
						row["approval_status"] == "restricted"
						and "tokenizer_fitting" not in review_details.get("allowed_uses", [])
					)
					or (
						"allowed_uses" in review_details
						and "tokenizer_fitting" not in review_details["allowed_uses"]
					)
				):
					raise ValueError(f"Document is not currently approved: {row['document_id']}")
				if row["approval_expires_at"] and row["approval_expires_at"] < date.today().isoformat():
					raise ValueError(f"Document approval has expired: {row['document_id']}")
				if row["commercial_ml_training_permission"] != 1 or row["ai_training_permission"] != 1:
					raise ValueError(f"Source training permission is no longer explicit: {row['source_id']}")
				history = connection.execute(
					"""SELECT status, reviewer, reviewed_at, evidence_ref, evidence_sha256, details_json
					FROM approval_history WHERE tenant_id = ? AND document_id = ?
					ORDER BY rowid DESC LIMIT 1""",
					(self.tenant_id, row["document_id"]),
				).fetchone()
				if history is None:
					raise ValueError(f"Document has no approval history: {row['document_id']}")
				document = {field: row[field] for field in document_fields}
				source = {field: row[field] for field in source_fields}
				latest_review = dict(history)
				if (
					latest_review["status"] != document["approval_status"]
					or latest_review["reviewer"] != document["reviewer"]
					or latest_review["reviewed_at"] != document["reviewed_at"]
					or latest_review["evidence_ref"] != document["evidence_ref"]
					or latest_review["evidence_sha256"] != document["evidence_sha256"]
					or json.loads(latest_review["details_json"]) != json.loads(document["review_details"] or "{}")
				):
					raise ValueError(f"Current approval does not match latest review history: {row['document_id']}")
				documents[row["document_id"]] = {
					"document": document,
					"source": source,
					"latest_review": latest_review,
				}
		snapshot: dict[str, Any] = {
			"schema_version": 1,
			"registry_path": str(self.path),
			"tenant_id": self.tenant_id,
			"documents": documents,
		}
		canonical = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
		snapshot["snapshot_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
		return snapshot

	def verify_approval_snapshot(self, snapshot: dict[str, Any]) -> None:
		"""Fail if the current recorded approval state differs from a prepared snapshot."""
		if not isinstance(snapshot, dict):
			raise TypeError("Prepared dataset approval snapshot must be a JSON object")
		if snapshot.get("schema_version") == 2:
			claimed_hash = snapshot.get("snapshot_sha256")
			unsigned = {key: value for key, value in snapshot.items() if key != "snapshot_sha256"}
			canonical = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
			if claimed_hash != hashlib.sha256(canonical.encode("utf-8")).hexdigest():
				raise ValueError("Prepared dataset approval snapshot checksum mismatch")
			if snapshot.get("registry_path") != str(self.path) or snapshot.get("tenant_id") != self.tenant_id:
				raise ValueError("Prepared dataset approval registry binding does not match")
			document_ids = set(snapshot.get("documents", {}))
			current = self.authority_approval_snapshot(
				document_ids, purpose=snapshot.get("purpose", "")
			)
			if current != snapshot:
				raise ValueError("Current three-authority approval state differs from prepared snapshot")
			return
		if snapshot.get("schema_version") != 1:
			raise ValueError("Prepared dataset approval snapshot is missing or unsupported")
		claimed_hash = snapshot.get("snapshot_sha256")
		unsigned = {key: value for key, value in snapshot.items() if key != "snapshot_sha256"}
		canonical = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
		if claimed_hash != hashlib.sha256(canonical.encode("utf-8")).hexdigest():
			raise ValueError("Prepared dataset approval snapshot checksum mismatch")
		if snapshot.get("registry_path") != str(self.path) or snapshot.get("tenant_id") != self.tenant_id:
			raise ValueError("Prepared dataset approval registry binding does not match")
		documents = snapshot.get("documents")
		if not isinstance(documents, dict) or not documents:
			raise ValueError("Prepared dataset approval snapshot has no documents")
		current = self.approval_snapshot(set(documents))
		if current != snapshot:
			raise ValueError("Current registry approval state differs from prepared approval snapshot")

	def record_processing(self, document_id: str, run_id: str, status: str, reason: str = "",
					  processed_sha256: str = "", language: str = "unknown",
					  assigned_split: str = "") -> None:
		if status not in ("accepted", "quarantined", "rejected", "duplicate", "failed"):
			raise ValueError("invalid processing status")
		with self._connect() as connection:
			if connection.execute("SELECT 1 FROM documents WHERE document_id = ? AND tenant_id = ?",
								   (document_id, self.tenant_id)).fetchone() is None:
				raise ValueError(f"Unknown document_id: {document_id}")
			connection.execute("""UPDATE documents SET processing_status = ?, processing_reason = ?,
				processed_sha256 = ?, language = ?, assigned_split = ?
				WHERE document_id = ? AND tenant_id = ?""",
				(status, reason, processed_sha256, language, assigned_split, document_id, self.tenant_id))
			connection.execute("""INSERT INTO processing_events (
				tenant_id, event_id, document_id, run_id, status, reason,
				processed_sha256, language, assigned_split, created_at
			) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
				self.tenant_id, str(uuid.uuid4()), document_id, run_id, status, reason, processed_sha256,
				language, assigned_split, datetime.now(timezone.utc).isoformat(),
			))
