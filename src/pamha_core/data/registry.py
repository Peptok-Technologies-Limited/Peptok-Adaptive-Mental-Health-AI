from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

APPROVAL_STATUSES = ("pending", "approved", "rejected", "restricted", "expired", "reassessment_required")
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
				registered_at TEXT NOT NULL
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
			}
			for name, definition in migrations.items():
				if name not in source_columns:
					connection.execute(f"ALTER TABLE sources ADD COLUMN {name} {definition}")
			connection.executescript("""
			CREATE INDEX IF NOT EXISTS documents_tenant_approval_idx
				ON documents(tenant_id, approval_status);
			CREATE INDEX IF NOT EXISTS processing_events_tenant_run_idx
				ON processing_events(tenant_id, run_id);
			""")

	@staticmethod
	def sha256_file(path: Path) -> str:
		digest = hashlib.sha256()
		with path.open("rb") as stream:
			for chunk in iter(lambda: stream.read(1024 * 1024), b""):
				digest.update(chunk)
		return digest.hexdigest()

	def register_source(self, *, dataset_name: str, original_source: str, publisher: str,
					source_url: str = "", author_rightsholder: str = "unknown",
					license_name: str, license_version: str,
					commercial_ml_training_permission: bool | None,
					ai_training_permission: bool | None,
					acquisition_method: str, source_type: str,
					modification_restrictions: str, redistribution_restrictions: str,
					attribution_requirements: str, date_acquired: str,
					category: str, health_content_review_status: str = "not_applicable",
					public_domain_jurisdiction: str = "",
					public_domain_verification: str = "",
					tokenizer_category: str | None = None) -> str:
		for name, value in (("dataset_name", dataset_name), ("original_source", original_source),
						("publisher", publisher), ("license_name", license_name),
						("license_version", license_version), ("modification_restrictions", modification_restrictions),
						("redistribution_restrictions", redistribution_restrictions),
						("attribution_requirements", attribution_requirements), ("date_acquired", date_acquired),
						("acquisition_method", acquisition_method)):
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{name} must be documented")
		if source_type not in SOURCE_TYPES:
			raise ValueError(f"source_type must be one of: {', '.join(SOURCE_TYPES)}")
		if "public domain" in license_name.casefold() and source_type != "public_domain":
			raise ValueError("A public-domain licence label requires public_domain source classification and jurisdiction review")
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
		if source_type == "public_domain":
			if not public_domain_jurisdiction.strip() or not public_domain_verification.strip():
				raise ValueError("Public-domain sources require jurisdiction-specific verification details")
		source_id = str(uuid.uuid4())
		with self._connect() as connection:
			connection.execute("""INSERT INTO sources (
				tenant_id, source_id, dataset_name, original_source, publisher, source_url, author_rightsholder,
				license_name, license_version, commercial_ml_training_permission, ai_training_permission,
				acquisition_method, source_type, public_domain_jurisdiction, public_domain_verification,
				modification_restrictions, redistribution_restrictions, attribution_requirements,
				date_acquired, category, tokenizer_category, health_content_review_status, registered_at
			) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
				self.tenant_id, source_id, dataset_name.strip(), original_source.strip(), publisher.strip(),
				source_url.strip(), author_rightsholder.strip() or "unknown", license_name.strip(),
				license_version.strip(), None if commercial_ml_training_permission is None else int(commercial_ml_training_permission),
				None if ai_training_permission is None else int(ai_training_permission), acquisition_method.strip(),
				source_type, public_domain_jurisdiction.strip(), public_domain_verification.strip(),
				modification_restrictions.strip(), redistribution_restrictions.strip(),
				attribution_requirements.strip(), date_acquired, category, tokenizer_category, health_content_review_status,
				datetime.now(timezone.utc).isoformat(),
			))
		return source_id

	def register_document(self, source_id: str, path: Path, document_name: str | None = None,
					  text_field: str | None = None, name_field: str | None = None,
					  split_group_id: str | None = None) -> str:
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
		with self._connect() as connection:
			if connection.execute("SELECT 1 FROM sources WHERE source_id = ? AND tenant_id = ?",
									   (source_id, self.tenant_id)).fetchone() is None:
				raise ValueError(f"Unknown source_id: {source_id}")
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
		if status == "approved":
			required_checks = ("copyright_and_ownership", "license_compatibility",
						   "commercial_training_permission", "ai_training_permission",
						   "attribution_requirements",
						   "modification_and_redistribution", "privacy_and_data_protection",
						   "private_user_content_excluded", "minors_personal_information_excluded")
			if any(details.get(check) is not True for check in required_checks):
				raise ValueError("Approval requires affirmative documented review of every legal/privacy check")
			if details.get("public_domain_verified") is not True and details.get("public_domain_verified") is not False:
				raise ValueError("Approval must explicitly document whether public-domain status applies and was verified")
			public_domain_notes = details.get("public_domain_verification_notes", "")
			if details.get("public_domain_verified") and (
				not isinstance(public_domain_notes, str) or not public_domain_notes.strip()
			):
				raise ValueError("Public-domain approval requires jurisdiction-specific verification notes")
			review_notes = details.get("review_notes")
			if not isinstance(review_notes, str) or not review_notes.strip():
				raise ValueError("Approved documents require review_notes and evidence_ref")
		with self._connect() as connection:
			row = connection.execute("""SELECT s.commercial_ml_training_permission,
				s.ai_training_permission, s.source_type
				FROM documents d JOIN sources s USING(source_id)
				WHERE d.document_id = ? AND d.tenant_id = ? AND s.tenant_id = ?""",
				(document_id, self.tenant_id, self.tenant_id)).fetchone()
			if row is None:
				raise ValueError(f"Unknown document_id: {document_id}")
			if status == "approved" and row["commercial_ml_training_permission"] != 1:
				raise ValueError("Source registry does not record explicit commercial ML-training permission")
			if status == "approved" and row["ai_training_permission"] != 1:
				raise ValueError("Source registry does not record explicit AI-training permission")
			if status == "approved" and row["source_type"] == "public_domain":
				if not details.get("public_domain_verified") or not isinstance(public_domain_notes, str) or not public_domain_notes.strip():
					raise ValueError("Public-domain sources require affirmative jurisdiction-specific legal review")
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

	def get_document(self, document_id: str) -> dict[str, Any] | None:
		with self._connect() as connection:
			row = connection.execute("""SELECT d.*, s.dataset_name, s.original_source, s.publisher,
				s.source_url, s.author_rightsholder, s.license_name, s.license_version,
				s.commercial_ml_training_permission, s.ai_training_permission, s.acquisition_method,
				s.source_type, s.public_domain_jurisdiction, s.public_domain_verification,
				s.modification_restrictions,
				s.redistribution_restrictions, s.attribution_requirements, s.date_acquired,
				s.category, s.tokenizer_category, s.health_content_review_status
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
				FROM documents d JOIN sources s ON d.source_id = s.source_id AND d.tenant_id = s.tenant_id
				WHERE d.tenant_id = ? ORDER BY d.document_id""", (self.tenant_id,)).fetchall()
			return [dict(row) for row in rows]

	def approved_documents(self) -> list[dict[str, Any]]:
		today = date.today().isoformat()
		with self._connect() as connection:
			rows = connection.execute("""SELECT d.*, s.dataset_name, s.original_source, s.publisher,
				s.source_url, s.author_rightsholder, s.license_name, s.license_version,
				s.commercial_ml_training_permission, s.ai_training_permission, s.acquisition_method,
				s.source_type, s.public_domain_jurisdiction, s.public_domain_verification,
				s.modification_restrictions,
				s.redistribution_restrictions, s.attribution_requirements, s.date_acquired,
				s.category, s.tokenizer_category, s.health_content_review_status
				FROM documents d JOIN sources s ON d.source_id = s.source_id AND d.tenant_id = s.tenant_id
				WHERE d.tenant_id = ? AND d.approval_status = 'approved'""",
				(self.tenant_id,)).fetchall()
			approved: list[dict[str, Any]] = []
			for row in rows:
				item = dict(row)
				if item["approval_expires_at"] and item["approval_expires_at"] < today:
					connection.execute("""UPDATE documents SET approval_status = 'expired'
						WHERE document_id = ? AND tenant_id = ?""",
						(item["document_id"], self.tenant_id))
					continue
				approved.append(item)
			return approved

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
					s.date_acquired, s.category, s.tokenizer_category, s.health_content_review_status
					FROM documents d JOIN sources s
					ON d.source_id = s.source_id AND d.tenant_id = s.tenant_id
					WHERE d.tenant_id = ? AND d.document_id IN ({placeholders})""",
				(self.tenant_id, *ids),
			).fetchall()
			if {row["document_id"] for row in rows} != set(ids):
				raise ValueError("Approval snapshot references an unknown or cross-tenant document")
			documents: dict[str, Any] = {}
			for row in rows:
				if row["approval_status"] != "approved":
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
		"""Fail if current approvals, permissions, evidence, or expiry differ from a prepared snapshot."""
		if not isinstance(snapshot, dict) or snapshot.get("schema_version") != 1:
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
		for item in documents.values():
			evidence_ref = item["document"]["evidence_ref"]
			if evidence_ref.startswith(("https://", "http://")):
				continue
			evidence_path = Path(evidence_ref)
			if not evidence_path.is_absolute():
				evidence_path = self.path.parent / evidence_path
			if not evidence_path.is_file():
				raise ValueError("Approval evidence file is missing after preparation")
			if self.sha256_file(evidence_path) != item["document"]["evidence_sha256"]:
				raise ValueError("Approval evidence checksum changed after preparation")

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
