from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from ..storage_security import require_local_sqlite
from ..timeouts import connect_sqlite
from .registry import TaxonomyRegistry
from .retrieval_limits import MAX_QUERY_CHARACTERS

_LOGGER = logging.getLogger(__name__)
_SCHEMA_VERSION = 2
_PERMITTED = "permitted"
_ITEM_STATUSES = {"approved", "rejected", "restricted", "withdrawn"}
_SOURCE_REVIEW_STATUSES = {"approved", "restricted", "rejected"}


class EmbeddingProvider(Protocol):
	"""Optional, locally configured text embedding provider."""

	model_id: str
	model_version: str

	def encode(self, texts: list[str]) -> list[list[float]]: ...


class KnowledgeError(RuntimeError):
	pass


class KnowledgeRetrievalLimitError(KnowledgeError):
	"""Raised when a tenant corpus or retrieval operation exceeds its work budget."""


class KnowledgeNotFoundError(KnowledgeError):
	pass


class KnowledgeConflictError(KnowledgeError):
	pass


class KnowledgePermissionError(PermissionError):
	pass


class KnowledgeErasureIncompleteError(KnowledgeError):
	def __init__(self, deleted_records: int, pending_files: int):
		super().__init__("Knowledge raw-file erasure is incomplete")
		self.deleted_records = deleted_records
		self.pending_files = pending_files


class EmbeddingUnavailableError(KnowledgeError):
	pass


@dataclass(frozen=True)
class IngestionResult:
	document_id: str
	status: str
	item_ids: tuple[str, ...] = ()
	error: str | None = None
	item_versions: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class KnowledgeChunk:
	chunk_id: str
	item_id: str
	item_version: str
	text: str
	score: float
	metadata: dict[str, Any]
	source: dict[str, Any]
	source_locator: str | None


def _json(value: Any) -> str:
	return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _utcnow() -> str:
	return datetime.now(timezone.utc).isoformat()


def _next_version(value: str) -> str:
	if not value.isdigit():
		raise ValueError("Version updates require an integer record_version")
	return str(int(value) + 1)


class KnowledgeRepository:
	"""Tenant-isolated SQLite knowledge store; training-corpus storage is not reused."""

	def __init__(
		self,
		database_path: str | Path,
		documents_dir: str | Path,
		knowledge_dir: str | Path,
		embedding_provider: EmbeddingProvider | None = None,
	):
		require_local_sqlite("PAMHA_ENVIRONMENT")
		self.database_path = Path(database_path)
		self.documents_dir = Path(documents_dir)
		self.knowledge_dir = Path(knowledge_dir)
		self.taxonomy = TaxonomyRegistry.load(self.knowledge_dir)
		self.embedding_provider = embedding_provider
		self.database_path.parent.mkdir(parents=True, exist_ok=True)
		self.documents_dir.mkdir(parents=True, exist_ok=True)
		self._initialize()

	@contextmanager
	def _connect(self):
		connection = connect_sqlite(self.database_path, timeout_seconds=10)
		connection.row_factory = sqlite3.Row
		connection.execute("PRAGMA foreign_keys = ON")
		try:
			yield connection
			connection.commit()
		except Exception:
			connection.rollback()
			raise
		finally:
			connection.close()

	def _initialize(self) -> None:
		with self._connect() as connection:
			version = connection.execute("PRAGMA user_version").fetchone()[0]
			tables = connection.execute(
				"SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
			).fetchall()
			if version > _SCHEMA_VERSION:
				raise KnowledgeError("Knowledge database schema is newer than this application")
			if version == 0 and tables:
				raise KnowledgeError(
					"Refusing to modify an unversioned non-empty database; back it up and migrate explicitly"
				)
			if version == 0:
				try:
					connection.execute("CREATE VIRTUAL TABLE _fts_probe USING fts5(text)")
					connection.execute("DROP TABLE _fts_probe")
				except sqlite3.OperationalError as exc:
					raise KnowledgeError("SQLite FTS5 support is required for knowledge indexing") from exc
				connection.executescript("""
					BEGIN IMMEDIATE;
					CREATE TABLE schema_migrations (
						version INTEGER PRIMARY KEY,
						applied_at TEXT NOT NULL
					);
					CREATE TABLE sources (
						tenant_id TEXT NOT NULL,
						source_id TEXT NOT NULL,
						record_version TEXT NOT NULL,
						is_current INTEGER NOT NULL CHECK (is_current IN (0, 1)),
						metadata_json TEXT NOT NULL,
						created_at TEXT NOT NULL,
						PRIMARY KEY (tenant_id, source_id, record_version)
					);
					CREATE UNIQUE INDEX one_current_source
						ON sources(tenant_id, source_id) WHERE is_current = 1;
					CREATE TABLE documents (
						tenant_id TEXT NOT NULL,
						document_id TEXT NOT NULL,
						source_id TEXT NOT NULL,
						source_version TEXT NOT NULL,
						file_name TEXT NOT NULL,
						raw_path TEXT NOT NULL,
						raw_sha256 TEXT NOT NULL,
						status TEXT NOT NULL,
						error TEXT,
						created_at TEXT NOT NULL,
						PRIMARY KEY (tenant_id, document_id),
						FOREIGN KEY (tenant_id, source_id, source_version)
							REFERENCES sources(tenant_id, source_id, record_version)
					);
					CREATE INDEX documents_by_source ON documents(tenant_id, source_id, raw_sha256);
					CREATE TABLE items (
						tenant_id TEXT NOT NULL,
						item_id TEXT NOT NULL,
						record_version TEXT NOT NULL,
						source_id TEXT NOT NULL,
						document_id TEXT NOT NULL,
						is_current INTEGER NOT NULL CHECK (is_current IN (0, 1)),
						metadata_json TEXT NOT NULL,
						created_at TEXT NOT NULL,
						PRIMARY KEY (tenant_id, item_id, record_version),
						FOREIGN KEY (tenant_id, document_id) REFERENCES documents(tenant_id, document_id)
					);
					CREATE UNIQUE INDEX one_current_item
						ON items(tenant_id, item_id) WHERE is_current = 1;
					CREATE INDEX items_by_source ON items(tenant_id, source_id, is_current);
					CREATE TABLE contents (
						tenant_id TEXT NOT NULL,
						item_id TEXT NOT NULL,
						record_version TEXT NOT NULL,
						content_text TEXT NOT NULL,
						PRIMARY KEY (tenant_id, item_id, record_version),
						FOREIGN KEY (tenant_id, item_id, record_version)
							REFERENCES items(tenant_id, item_id, record_version)
					);
					CREATE TABLE chunks (
						tenant_id TEXT NOT NULL,
						chunk_id TEXT NOT NULL,
						item_id TEXT NOT NULL,
						record_version TEXT NOT NULL,
						ordinal INTEGER NOT NULL,
						source_locator TEXT,
						chunk_text TEXT NOT NULL,
						embedding_json TEXT,
						embedding_model TEXT,
						embedding_version TEXT,
						PRIMARY KEY (tenant_id, chunk_id),
						UNIQUE (tenant_id, item_id, record_version, ordinal),
						FOREIGN KEY (tenant_id, item_id, record_version)
							REFERENCES items(tenant_id, item_id, record_version)
					);
					CREATE INDEX chunks_by_item ON chunks(tenant_id, item_id, record_version);
					CREATE TABLE processing_events (
						event_id TEXT PRIMARY KEY,
						tenant_id TEXT NOT NULL,
						document_id TEXT NOT NULL,
						status TEXT NOT NULL,
						detail TEXT NOT NULL,
						created_at TEXT NOT NULL
					);
					CREATE TABLE audit_events (
						event_id TEXT PRIMARY KEY,
						tenant_id TEXT NOT NULL,
						actor TEXT NOT NULL,
						action TEXT NOT NULL,
						entity_type TEXT NOT NULL,
						entity_id TEXT NOT NULL,
						detail_json TEXT NOT NULL,
						created_at TEXT NOT NULL
					);
					CREATE INDEX audit_by_entity
						ON audit_events(tenant_id, entity_type, entity_id, created_at);
					CREATE VIRTUAL TABLE chunk_search USING fts5(
						tenant_id UNINDEXED, chunk_id UNINDEXED, chunk_text,
						tokenize='unicode61'
					);
				""")
				connection.execute(
					"INSERT INTO schema_migrations(version, applied_at) VALUES (1, ?)",
					(_utcnow(),),
				)
				connection.execute("PRAGMA user_version = 1")
				version = 1
			if version == 1:
				connection.executescript("""
					BEGIN IMMEDIATE;
					CREATE TABLE knowledge_file_deletions (
						receipt_id TEXT PRIMARY KEY,
						tenant_id TEXT NOT NULL,
						subject_ref TEXT NOT NULL,
						document_id TEXT NOT NULL,
						raw_path TEXT NOT NULL,
						status TEXT NOT NULL CHECK (status IN ('pending', 'deleted')),
						attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
						last_error_code TEXT,
						created_at TEXT NOT NULL,
						updated_at TEXT NOT NULL,
						UNIQUE (tenant_id, subject_ref, document_id)
					);
					CREATE INDEX knowledge_file_deletions_by_subject
						ON knowledge_file_deletions(tenant_id, subject_ref, status);
				""")
				connection.execute(
					"INSERT INTO schema_migrations(version, applied_at) VALUES (2, ?)",
					(_utcnow(),),
				)
				connection.execute("PRAGMA user_version = 2")

	def health_check(self) -> None:
		"""Fail closed if the live database or FTS index cannot serve reads."""
		with self._connect() as connection:
			check = connection.execute("PRAGMA quick_check").fetchone()
			if check is None or check[0] != "ok":
				raise KnowledgeError("Knowledge SQLite integrity check failed")
			connection.execute(
				"SELECT 1 FROM chunk_search LIMIT 1",
			).fetchone()

	def backup(self, backup_path: str | Path) -> Path:
		"""Create a consistent SQLite backup without modifying the live database."""
		destination = Path(backup_path)
		if destination.resolve() == self.database_path.resolve():
			raise ValueError("Backup path must differ from the live database path")
		if destination.exists():
			raise FileExistsError(f"Backup destination already exists: {destination}")
		destination.parent.mkdir(parents=True, exist_ok=True)
		with self._connect() as source, connect_sqlite(
			destination, timeout_seconds=10,
		) as target:
			source.backup(target)
		return destination

	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool:
		"""Report database records or unresolved/restored raw files for a subject."""
		self._require_identity(tenant_id, subject_ref)
		with self._connect() as connection:
			row = connection.execute("""
				SELECT EXISTS (
					SELECT 1 FROM audit_events
					WHERE tenant_id = ? AND actor = ?
				) AS present
			""", (tenant_id, subject_ref)).fetchone()
			file_receipts = connection.execute("""
				SELECT raw_path, status FROM knowledge_file_deletions
				WHERE tenant_id = ? AND subject_ref = ?
			""", (tenant_id, subject_ref)).fetchall()
		if row["present"]:
			return True
		for receipt in file_receipts:
			if receipt["status"] != "deleted":
				return True
			if self._path_exists(self._managed_raw_path(receipt["raw_path"])):
				return True
		return False

	def delete_subject(self, tenant_id: str, subject_ref: str, *, actor: str) -> int:
		"""Delete database rows and raw files; return database rows removed.

		An incomplete raw-file erase raises KnowledgeErasureIncompleteError with
		the database row count and number of files still requiring retry.
		"""
		self._require_identity(tenant_id, subject_ref)
		self._require_identity(tenant_id, actor)
		deleted = 0
		with self._connect() as connection:
			document_rows = connection.execute("""
				SELECT d.raw_path, d.document_id
				FROM documents d
				WHERE d.tenant_id = ?
				AND d.document_id IN (
					SELECT entity_id FROM audit_events
					WHERE tenant_id = ? AND actor = ? AND entity_type = 'document'
				)
			""", (tenant_id, tenant_id, subject_ref)).fetchall()
			document_ids = tuple(row["document_id"] for row in document_rows)
			for row in document_rows:
				raw_path = self._managed_raw_path(row["raw_path"])
				receipt = connection.execute("""
					SELECT raw_path FROM knowledge_file_deletions
					WHERE tenant_id = ? AND subject_ref = ? AND document_id = ?
				""", (tenant_id, subject_ref, row["document_id"])).fetchone()
				if receipt is None:
					connection.execute("""
						INSERT INTO knowledge_file_deletions (
							receipt_id, tenant_id, subject_ref, document_id, raw_path,
							status, attempts, last_error_code, created_at, updated_at
						) VALUES (?, ?, ?, ?, ?, 'pending', 0, NULL, ?, ?)
					""", (
						uuid.uuid4().hex, tenant_id, subject_ref, row["document_id"],
						str(raw_path), _utcnow(), _utcnow(),
					))
				elif receipt["raw_path"] != str(raw_path):
					raise KnowledgeError("Knowledge raw-file deletion receipt path mismatch")
			cursor = connection.execute("""
				DELETE FROM audit_events
				WHERE tenant_id = ? AND actor = ?
			""", (tenant_id, subject_ref))
			deleted += cursor.rowcount
			if document_ids:
				placeholders = ", ".join("?" for _ in document_ids)
				parameters: tuple[Any, ...] = (tenant_id, *document_ids)
				chunk_rows = connection.execute(
					f"SELECT chunk_id FROM chunks WHERE tenant_id = ? AND item_id IN "
					f"(SELECT item_id FROM items WHERE tenant_id = ? AND document_id IN ({placeholders}))",
					(tenant_id, tenant_id, *document_ids),
				).fetchall()
				chunk_ids = tuple(row["chunk_id"] for row in chunk_rows)
				if chunk_ids:
					chunk_placeholders = ", ".join("?" for _ in chunk_ids)
					connection.execute(
						f"DELETE FROM chunk_search WHERE tenant_id = ? AND chunk_id IN ({chunk_placeholders})",
						(tenant_id, *chunk_ids),
					)
				cursor = connection.execute(
					f"DELETE FROM processing_events WHERE tenant_id = ? "
					f"AND document_id IN ({placeholders})",
					parameters,
				)
				deleted += cursor.rowcount
				cursor = connection.execute(
					f"DELETE FROM chunks WHERE tenant_id = ? AND item_id IN "
					f"(SELECT item_id FROM items WHERE tenant_id = ? AND document_id IN ({placeholders}))",
					(tenant_id, tenant_id, *document_ids),
				)
				deleted += cursor.rowcount
				cursor = connection.execute(
					f"DELETE FROM contents WHERE tenant_id = ? AND item_id IN "
					f"(SELECT item_id FROM items WHERE tenant_id = ? AND document_id IN ({placeholders}))",
					(tenant_id, tenant_id, *document_ids),
				)
				deleted += cursor.rowcount
				cursor = connection.execute(
					f"DELETE FROM items WHERE tenant_id = ? AND document_id IN ({placeholders})",
					(tenant_id, *document_ids),
				)
				deleted += cursor.rowcount
				cursor = connection.execute(
					f"DELETE FROM documents WHERE tenant_id = ? AND document_id IN ({placeholders})",
					(tenant_id, *document_ids),
				)
				deleted += cursor.rowcount
		with self._connect() as connection:
			file_receipts = connection.execute("""
				SELECT receipt_id, document_id, raw_path, status, attempts
				FROM knowledge_file_deletions
				WHERE tenant_id = ? AND subject_ref = ?
				ORDER BY created_at, receipt_id
			""", (tenant_id, subject_ref)).fetchall()

		pending_files = 0
		for receipt in file_receipts:
			error_code = None
			try:
				raw_path = self._managed_raw_path(receipt["raw_path"])
				if receipt["status"] == "deleted" and not self._path_exists(raw_path):
					continue
				try:
					raw_path.unlink()
				except FileNotFoundError:
					pass
				if self._path_exists(raw_path):
					raise OSError("Knowledge raw file remains after unlink")
				status = "deleted"
			except (KnowledgeError, OSError) as error:
				status = "pending"
				error_code = type(error).__name__
				pending_files += 1
				_LOGGER.error(
					"Knowledge raw-file deletion remains pending document_id=%s error_type=%s",
					receipt["document_id"],
					error_code,
				)
			with self._connect() as connection:
				connection.execute("""
					UPDATE knowledge_file_deletions
					SET status = ?, attempts = attempts + 1,
						last_error_code = ?, updated_at = ?
					WHERE receipt_id = ? AND tenant_id = ? AND subject_ref = ?
				""", (
					status, error_code, _utcnow(), receipt["receipt_id"],
					tenant_id, subject_ref,
				))
		if pending_files:
			raise KnowledgeErasureIncompleteError(deleted, pending_files)
		return deleted

	def _managed_raw_path(self, raw_path: str) -> Path:
		if not isinstance(raw_path, str) or not raw_path:
			raise KnowledgeError("Knowledge raw-file path is invalid")
		root = os.path.normcase(os.path.abspath(self.documents_dir))
		candidate = os.path.normcase(os.path.abspath(raw_path))
		try:
			common_path = os.path.commonpath((root, candidate))
		except ValueError as error:
			raise KnowledgeError("Knowledge raw-file path is outside managed storage") from error
		if common_path != root or candidate == root:
			raise KnowledgeError("Knowledge raw-file path is outside managed storage")
		return Path(candidate)

	@staticmethod
	def _path_exists(path: Path) -> bool:
		try:
			path.lstat()
		except FileNotFoundError:
			return False
		return True

	def register_source(self, tenant_id: str, source: dict[str, Any], actor: str) -> None:
		self._require_identity(tenant_id, actor)
		if not isinstance(source, dict):
			raise TypeError("source must be an object")
		self.taxonomy.validate_source(source)
		if source["rights_review"]["status"] != "pending" or source["review_status"] not in {"draft", "pending"}:
			raise ValueError("New sources must start pending rights and governance review")
		if source["clinical_review"]["status"] != "pending":
			raise ValueError("New sources must start with pending clinical review")
		with self._connect() as connection:
			try:
				connection.execute(
					"INSERT INTO sources VALUES (?, ?, ?, 1, ?, ?)",
					(tenant_id, source["source_id"], source["record_version"], _json(source), _utcnow()),
				)
			except sqlite3.IntegrityError as exc:
				raise ValueError("Source identifier or version already exists for this tenant") from exc
			self._audit(connection, tenant_id, actor, "source_registered", "source",
						source["source_id"], {"record_version": source["record_version"]})

	def review_source_rights(
		self,
		tenant_id: str,
		source_id: str,
		decision: str,
		reviewer: str,
		reviewed_on: str,
		expected_version: str,
		*,
		notes_ref: str | None = None,
	) -> dict[str, Any]:
		self._require_identity(tenant_id, reviewer)
		if decision not in _SOURCE_REVIEW_STATUSES:
			raise ValueError("Unsupported source review decision")
		if not isinstance(expected_version, str) or not expected_version:
			raise ValueError("expected_version is required")
		date.fromisoformat(reviewed_on)
		current = self._current_source(tenant_id, source_id)
		if current["record_version"] != expected_version:
			raise KnowledgeConflictError("Source version changed; reload before reviewing")
		if current["rights_review"]["status"] != "pending":
			raise KnowledgeConflictError("Source rights review is already recorded; update the source before re-review")
		if decision == "approved" and current["clinical_review"].get("status") != "pending":
			raise KnowledgePermissionError("A separate clinical review is required for this source version")
		contributor = self._source_contributor(tenant_id, source_id)
		if contributor is None or reviewer == contributor:
			raise KnowledgePermissionError("Source rights review must be independent of its contributor")
		license_info = current["license"]
		if decision == "approved" and (
			license_info.get("commercial_ai_use_permission") != _PERMITTED
			or license_info.get("knowledge_retrieval_permission") != _PERMITTED
		):
			raise KnowledgePermissionError("Commercial AI use and knowledge retrieval permissions must be explicitly permitted")
		if decision == "approved" and not license_info.get("permission_evidence_ref"):
			raise KnowledgePermissionError("Rights approval requires a permission evidence reference")
		if (decision == "approved" and current.get("review_due_on")
				and current["review_due_on"] < date.today().isoformat()):
			raise KnowledgePermissionError("Source review is overdue")
		next_source = dict(current)
		next_source["rights_review"] = {
			**current["rights_review"],
			"status": decision,
			"reviewer_role": "knowledge_rights_reviewer",
			"reviewer_ref": reviewer,
			"reviewed_on": reviewed_on,
			"notes_ref": notes_ref,
		}
		next_source["review_status"] = self._source_review_status(next_source)
		next_source["last_reviewed_on"] = reviewed_on
		next_source["record_version"] = _next_version(current["record_version"])
		next_source["previous_record_version"] = current["record_version"]
		self.taxonomy.validate_source(next_source)
		self._append_source_version(
			tenant_id, source_id, expected_version, next_source, reviewer,
			"source_rights_reviewed", {
				"decision": decision,
				"reviewer_role": "knowledge_rights_reviewer",
				"previous_record_version": expected_version,
				"record_version": next_source["record_version"],
				"notes_ref": notes_ref,
			},
		)
		return next_source

	def review_source_clinical(
		self,
		tenant_id: str,
		source_id: str,
		decision: str,
		reviewer: str,
		reviewed_on: str,
		expected_version: str,
		*,
		notes_ref: str | None = None,
	) -> dict[str, Any]:
		self._require_identity(tenant_id, reviewer)
		if decision not in {"approved", "not_required", "restricted", "rejected"}:
			raise ValueError("Unsupported source clinical review decision")
		if not isinstance(expected_version, str) or not expected_version:
			raise ValueError("expected_version is required")
		date.fromisoformat(reviewed_on)
		current = self._current_source(tenant_id, source_id)
		if current["record_version"] != expected_version:
			raise KnowledgeConflictError("Source version changed; reload before reviewing")
		if current["rights_review"].get("status") != "approved":
			raise KnowledgePermissionError("Source rights must be approved before clinical review")
		if current["clinical_review"].get("status") != "pending":
			raise KnowledgeConflictError("Source clinical review is already recorded; update the source before re-review")
		rights_reviewer = current["rights_review"].get("reviewer_ref")
		contributor = self._source_contributor(tenant_id, source_id)
		if contributor is None or not rights_reviewer or reviewer in {rights_reviewer, contributor}:
			raise KnowledgePermissionError("Source clinical review must be independent of its contributor and rights reviewer")
		next_source = dict(current)
		next_source["clinical_review"] = {
			**current["clinical_review"],
			"status": decision,
			"reviewer_role": "knowledge_clinical_reviewer",
			"reviewer_ref": reviewer,
			"reviewed_on": reviewed_on,
			"notes_ref": notes_ref,
		}
		next_source["review_status"] = self._source_review_status(next_source)
		next_source["last_reviewed_on"] = reviewed_on
		next_source["record_version"] = _next_version(current["record_version"])
		next_source["previous_record_version"] = current["record_version"]
		self.taxonomy.validate_source(next_source)
		self._append_source_version(
			tenant_id, source_id, expected_version, next_source, reviewer,
			"source_clinical_reviewed", {
				"decision": decision,
				"reviewer_role": "knowledge_clinical_reviewer",
				"previous_record_version": expected_version,
				"record_version": next_source["record_version"],
				"notes_ref": notes_ref,
			},
		)
		return next_source

	def update_source(
		self, tenant_id: str, source_id: str, metadata: dict[str, Any], actor: str,
	) -> dict[str, Any]:
		self._require_identity(tenant_id, actor)
		if not isinstance(metadata, dict):
			raise TypeError("Source metadata must be an object")
		current = self._current_source(tenant_id, source_id)
		if current.get("update_status") == "withdrawn":
			raise ValueError("A withdrawn source cannot be updated or reactivated")
		if metadata.get("source_id", source_id) != source_id:
			raise ValueError("Source identity cannot be changed")
		protected = {
			"record_version", "previous_record_version", "last_reviewed_on",
			"rights_review", "clinical_review", "review_status",
		}
		if protected.intersection(metadata):
			raise ValueError("Source updates cannot replace identity, version, or review fields")
		next_source = {**current, **metadata}
		next_source["rights_review"] = {
			**current["rights_review"], "status": "pending", "reviewer_role": "pending",
			"reviewer_ref": None, "reviewed_on": None, "notes_ref": None,
		}
		next_source["clinical_review"] = {
			**current["clinical_review"], "status": "pending", "reviewer_role": None,
			"reviewer_ref": None, "reviewed_on": None, "notes_ref": None,
		}
		next_source["review_status"] = "pending"
		next_source["last_reviewed_on"] = None
		next_source["update_status"] = "current"
		next_source["record_version"] = _next_version(current["record_version"])
		next_source["previous_record_version"] = current["record_version"]
		self.taxonomy.validate_source(next_source)
		self._append_source_version(
			tenant_id, source_id, current["record_version"], next_source, actor,
			"source_updated_pending_review", {
				"from_version": current["record_version"],
				"to_version": next_source["record_version"],
			},
		)
		return next_source

	def ingest_file(
		self,
		tenant_id: str,
		source_id: str,
		file_path: str | Path,
		item_metadata: dict[str, Any],
		actor: str,
		*,
		max_file_bytes: int = 20_000_000,
	) -> IngestionResult:
		self._require_identity(tenant_id, actor)
		path = Path(file_path)
		if not path.is_file():
			raise FileNotFoundError(path)
		if path.stat().st_size > max_file_bytes:
			raise ValueError("Document exceeds configured file size limit")
		source = self._current_source(tenant_id, source_id)
		data = path.read_bytes()
		return self._ingest_bytes(tenant_id, source, path.name, data, item_metadata, actor)

	def ingest_bytes(
		self,
		tenant_id: str,
		source_id: str,
		file_name: str,
		content: bytes,
		item_metadata: dict[str, Any],
		actor: str,
		*,
		max_file_bytes: int = 20_000_000,
	) -> IngestionResult:
		self._require_identity(tenant_id, actor)
		if (
			not isinstance(file_name, str)
			or Path(file_name).name != file_name
			or "\\" in file_name
			or "\x00" in file_name
			or file_name in {"", ".", ".."}
		):
			raise ValueError("file_name must be a plain file name")
		if not isinstance(content, bytes) or len(content) > max_file_bytes:
			raise ValueError("Document content must be bytes within the configured size limit")
		source = self._current_source(tenant_id, source_id)
		return self._ingest_bytes(tenant_id, source, file_name, content, item_metadata, actor)

	def _ingest_bytes(
		self, tenant_id: str, source: dict[str, Any], file_name: str, content: bytes,
		item_metadata: dict[str, Any], actor: str,
	) -> IngestionResult:
		import hashlib
		raw_sha256 = hashlib.sha256(content).hexdigest()
		source_id = source["source_id"]
		with self._connect() as connection:
			duplicate = connection.execute(
				"SELECT document_id, status, error FROM documents "
				"WHERE tenant_id = ? AND source_id = ? AND raw_sha256 = ?",
				(tenant_id, source_id, raw_sha256),
			).fetchone()
			if duplicate:
				self._audit(connection, tenant_id, actor, "document_duplicate", "document",
							duplicate["document_id"], {"sha256": raw_sha256})
				return IngestionResult(duplicate["document_id"], "duplicate", error=duplicate["error"])
			document_id = uuid.uuid4().hex
			tenant_path = hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()
			directory = self.documents_dir / tenant_path
			directory.mkdir(parents=True, exist_ok=True)
			suffix = Path(file_name).suffix.casefold()
			if not suffix or len(suffix) > 16 or not suffix[1:].isalnum():
				suffix = ".bin"
			raw_path = directory / f"{document_id}{suffix}"
			raw_path.write_bytes(content)
			can_process = self._source_can_process(source)
			status = "received" if can_process else "blocked_rights"
			error = None if can_process else "Source permissions/review do not authorize processing"
			connection.execute(
				"INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
				(tenant_id, document_id, source_id, source["record_version"], file_name,
				 str(raw_path), raw_sha256,
				 status, error, _utcnow()),
			)
			self._processing_event(connection, tenant_id, document_id, status, error or "Document preserved")
			self._audit(connection, tenant_id, actor, "document_received", "document", document_id, {
				"source_id": source_id, "sha256": raw_sha256, "status": status,
			})
		if not can_process:
			return IngestionResult(document_id, status, error=error)
		return self._process_document(tenant_id, document_id, item_metadata, actor)

	def reprocess_document(
		self, tenant_id: str, document_id: str, item_metadata: dict[str, Any], actor: str,
	) -> IngestionResult:
		self._require_identity(tenant_id, actor)
		with self._connect() as connection:
			row = connection.execute(
				"SELECT * FROM documents WHERE tenant_id = ? AND document_id = ?",
				(tenant_id, document_id),
			).fetchone()
		if row is None:
			raise KnowledgeNotFoundError("Knowledge document not found")
		source = self._current_source(tenant_id, row["source_id"])
		if not self._source_can_process(source):
			self._set_document_status(tenant_id, document_id, "blocked_rights",
									  "Source permissions/review do not authorize processing", actor)
			return IngestionResult(document_id, "blocked_rights",
								   error="Source permissions/review do not authorize processing")
		return self._process_document(tenant_id, document_id, item_metadata, actor)

	def _process_document(
		self, tenant_id: str, document_id: str, item_metadata: dict[str, Any], actor: str,
	) -> IngestionResult:
		from ..data.cleaning import clean_text, pii_findings, sensitive_data_findings
		from ..data.extractors import extract_documents

		if not isinstance(item_metadata, dict):
			raise TypeError("item_metadata must be an object")
		with self._connect() as connection:
			document = connection.execute(
				"SELECT * FROM documents WHERE tenant_id = ? AND document_id = ?",
				(tenant_id, document_id),
			).fetchone()
		if document is None:
			raise KnowledgeNotFoundError("Knowledge document not found")
		source = self._current_source(tenant_id, document["source_id"])
		if not self._source_can_process(source):
			return IngestionResult(document_id, "blocked_rights",
								   error="Source permissions/review do not authorize processing")
		created_items: list[str] = []
		processed_item_versions: list[tuple[str, str]] = []
		try:
			records = extract_documents(Path(document["raw_path"]), item_metadata.get("extraction", {}))
			if not records:
				raise ValueError("Document contains no extractable records")
			prepared_items: list[tuple[str, dict[str, Any], str]] = []
			for index, (display_name, raw_text) in enumerate(records):
				display_name = display_name.replace(
					Path(document["raw_path"]).name, document["file_name"],
				)
				text = clean_text(raw_text)
				if not text:
					raise ValueError(f"Extracted record {index + 1} is empty")
				findings = pii_findings(text) + sensitive_data_findings(text)
				if findings:
					raise ValueError(
						f"Extracted record {index + 1} requires privacy review: {', '.join(sorted(set(findings)))}"
					)
				record_metadata = {
					key: value for key, value in item_metadata.items() if key != "extraction"
				}
				record_metadata["title"] = (
					f"{record_metadata.get('title', display_name)} — {display_name}"
					if len(records) > 1 else record_metadata.get("title", display_name)
				)
				today = date.today().isoformat()
				text_sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
				item_id = hashlib.sha256(
					f"{tenant_id}:{document_id}:{index}:{text_sha256}".encode()
				).hexdigest()[:32]
				item = {
					**record_metadata,
					"item_id": item_id,
					"content_ref": f"knowledge://{document_id}/{index}",
					"content_sha256": text_sha256,
					"source_id": source["source_id"],
					"source_version": source["record_version"],
					"source_locator": record_metadata.get("source_locator") or display_name,
					"clinical_review_status": "pending",
					"safety_review_status": "pending",
					"reviewer_refs": {"content": None, "clinical": None, "safety": None},
					"review_status": "pending",
					"record_version": "1",
					"updated_on": today,
					"index_status": "not_indexed",
					"embedding_status": "not_configured",
				}
				taxonomy_with_source = self._taxonomy_for_source(source)
				taxonomy_with_source.validate_item(item)
				prepared_items.append((item_id, item, text))
			processed_item_ids: list[str] = []
			with self._connect() as connection:
				for item_id, item, text in prepared_items:
					existing = connection.execute(
						"SELECT record_version FROM items WHERE tenant_id = ? AND item_id = ? "
						"ORDER BY CAST(record_version AS INTEGER) DESC LIMIT 1",
						(tenant_id, item_id),
					).fetchone()
					if existing:
						processed_item_ids.append(item_id)
						processed_item_versions.append((item_id, existing["record_version"]))
						continue
					connection.execute(
						"INSERT INTO items VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
						(tenant_id, item_id, "1", source["source_id"], document_id, _json(item), _utcnow()),
					)
					connection.execute(
						"INSERT INTO contents VALUES (?, ?, ?, ?)",
						(tenant_id, item_id, "1", text),
					)
					self._audit(connection, tenant_id, actor, "item_ingested", "item", item_id, {
						"source_id": source["source_id"], "document_id": document_id,
						"record_version": "1", "review_status": "pending",
					})
					processed_item_ids.append(item_id)
					processed_item_versions.append((item_id, "1"))
			created_items = processed_item_ids
			self._set_document_status(
				tenant_id, document_id, "processed_pending_review", None, actor,
				detail={"item_ids": created_items},
			)
			return IngestionResult(
				document_id, "processed_pending_review", tuple(created_items),
				item_versions=tuple(processed_item_versions),
			)
		except Exception as exc:
			self._set_document_status(
				tenant_id, document_id, "failed", f"{type(exc).__name__}: {exc}", actor,
			)
			_LOGGER.exception("Knowledge document processing failed document_id=%s", document_id)
			return IngestionResult(
				document_id, "failed", tuple(created_items), str(exc),
				tuple(processed_item_versions) if created_items else (),
			)

	def review_item(
		self, tenant_id: str, item_id: str, decision: str, reviewer: str,
		reviewed_on: str, expected_version: str, *, notes_ref: str | None = None,
	) -> dict[str, Any]:
		if decision not in _ITEM_STATUSES:
			raise ValueError("Unsupported item review decision")
		return self._review_item_version(
			tenant_id, item_id, "content", decision, reviewer, reviewed_on,
			expected_version, notes_ref,
		)

	def review_item_clinical(
		self, tenant_id: str, item_id: str, decision: str, reviewer: str,
		reviewed_on: str, expected_version: str, *, notes_ref: str | None = None,
	) -> dict[str, Any]:
		if decision not in {"approved", "not_required", "restricted", "rejected"}:
			raise ValueError("Unsupported item clinical review decision")
		return self._review_item_version(
			tenant_id, item_id, "clinical", decision, reviewer, reviewed_on,
			expected_version, notes_ref,
		)

	def review_item_safety(
		self, tenant_id: str, item_id: str, decision: str, reviewer: str,
		reviewed_on: str, expected_version: str, *, notes_ref: str | None = None,
	) -> dict[str, Any]:
		if decision not in {"approved", "not_required", "restricted", "rejected"}:
			raise ValueError("Unsupported item safety review decision")
		return self._review_item_version(
			tenant_id, item_id, "safety", decision, reviewer, reviewed_on,
			expected_version, notes_ref,
		)

	def _review_item_version(
		self, tenant_id: str, item_id: str, review_kind: str, decision: str,
		reviewer: str, reviewed_on: str, expected_version: str,
		notes_ref: str | None,
	) -> dict[str, Any]:
		self._require_identity(tenant_id, reviewer)
		if not isinstance(expected_version, str) or not expected_version:
			raise ValueError("expected_version is required")
		date.fromisoformat(reviewed_on)
		index_after_review = False
		with self._connect() as connection:
			connection.execute("BEGIN IMMEDIATE")
			row = connection.execute(
				"SELECT * FROM items WHERE tenant_id = ? AND item_id = ? "
				"ORDER BY CAST(record_version AS INTEGER) DESC, created_at DESC LIMIT 1",
				(tenant_id, item_id),
			).fetchone()
			if row is None:
				raise KnowledgeNotFoundError("Knowledge item not found")
			if row["record_version"] != expected_version:
				raise KnowledgeConflictError("Item version changed; reload before reviewing")
			item = json.loads(row["metadata_json"])
			source = self._current_source(tenant_id, row["source_id"])
			contributor = self._item_contributor(tenant_id, item_id)
			reviewer_refs = item.get("reviewer_refs") or {
				"content": None, "clinical": None, "safety": None,
			}
			if not isinstance(reviewer_refs, dict):
				raise TypeError("Stored reviewer references must be an object")
			reviewer_refs = {
				"content": reviewer_refs.get("content"),
				"clinical": reviewer_refs.get("clinical"),
				"safety": reviewer_refs.get("safety"),
			}
			item["safety_review_status"] = item.get("safety_review_status", "pending")
			if contributor is None or reviewer == contributor:
				raise KnowledgePermissionError("Item review must be independent of its contributor")
			if review_kind == "content":
				if item.get("review_status") not in {"pending", "draft"}:
					raise ValueError("Only a pending knowledge item version can receive content review")
				if reviewer_refs["content"] is not None:
					raise KnowledgeConflictError("Item content review is already recorded")
				if decision == "approved":
					self._require_source_retrievable(source, "internal")
				item["review_status"] = decision
				reviewer_refs["content"] = reviewer
				promote = decision in {"restricted", "withdrawn"}
				reviewer_role = "knowledge_reviewer"
			elif review_kind == "clinical":
				if item.get("review_status") != "approved":
					raise KnowledgePermissionError("Content approval is required before clinical review")
				if item.get("clinical_review_status") != "pending":
					raise KnowledgeConflictError("Item clinical review is already recorded")
				self._require_source_retrievable(source, "internal")
				if reviewer_refs["content"] is None or reviewer == reviewer_refs["content"]:
					raise KnowledgePermissionError("Clinical review must be performed by a different reviewer")
				item["clinical_review_status"] = decision
				reviewer_refs["clinical"] = reviewer
				promote = decision in {"restricted", "rejected"}
				reviewer_role = "knowledge_clinical_reviewer"
			else:
				if (item.get("review_status") != "approved"
						or item.get("clinical_review_status") not in {"approved", "not_required"}):
					raise KnowledgePermissionError("Content and clinical approval are required before safety review")
				if item.get("safety_review_status", "pending") != "pending":
					raise KnowledgeConflictError("Item safety review is already recorded")
				if decision in {"approved", "not_required"}:
					self._require_source_retrievable(source, "internal")
				if reviewer_refs["content"] is None or reviewer_refs["clinical"] is None:
					raise KnowledgePermissionError("Content and clinical reviewers must be recorded before safety review")
				if reviewer in {reviewer_refs["content"], reviewer_refs["clinical"]}:
					raise KnowledgePermissionError("Safety review must be performed by a different reviewer")
				item["safety_review_status"] = decision
				reviewer_refs["safety"] = reviewer
				promote = True
				reviewer_role = "knowledge_safety_reviewer"
				index_after_review = decision in {"approved", "not_required"}
			item["reviewer_refs"] = reviewer_refs
			item["last_reviewed_on"] = reviewed_on
			item["record_version"] = _next_version(row["record_version"])
			item["previous_record_version"] = row["record_version"]
			item["updated_on"] = date.today().isoformat()
			item["index_status"] = "pending" if index_after_review else (
				"removed" if promote else "not_indexed"
			)
			item["embedding_status"] = (
				"pending" if index_after_review and self.embedding_provider is not None
				else "not_configured"
			)
			item["embedding_model"] = (
				self.embedding_provider.model_id
				if index_after_review and self.embedding_provider else None
			)
			item["embedding_version"] = (
				self.embedding_provider.model_version
				if index_after_review and self.embedding_provider else None
			)
			self._taxonomy_for_source(source).validate_item(item)
			if promote:
				connection.execute(
					"UPDATE items SET is_current = 0 WHERE tenant_id = ? AND item_id = ?",
					(tenant_id, item_id),
				)
			connection.execute(
				"INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
				(tenant_id, item_id, item["record_version"], row["source_id"],
				 row["document_id"], int(promote), _json(item), _utcnow()),
			)
			content = connection.execute(
				"SELECT content_text FROM contents WHERE tenant_id = ? AND item_id = ? AND record_version = ?",
				(tenant_id, item_id, row["record_version"]),
			).fetchone()["content_text"]
			connection.execute(
				"INSERT INTO contents VALUES (?, ?, ?, ?)",
				(tenant_id, item_id, item["record_version"], content),
			)
			self._audit(connection, tenant_id, reviewer, f"item_{review_kind}_reviewed", "item", item_id, {
				"decision": decision,
				"reviewer_role": reviewer_role,
				"reviewed_on": reviewed_on,
				"previous_record_version": row["record_version"],
				"record_version": item["record_version"],
				"notes_ref": notes_ref,
			})
		if index_after_review:
			self._index_item(tenant_id, item_id, item["record_version"], reviewer)
			return self.item(tenant_id, item_id, item["record_version"])
		return item

	def update_item(
		self, tenant_id: str, item_id: str, content: str, metadata: dict[str, Any], actor: str,
	) -> dict[str, Any]:
		self._require_identity(tenant_id, actor)
		if not isinstance(content, str) or not content.strip():
			raise ValueError("Updated content must be a non-empty string")
		if not isinstance(metadata, dict):
			raise TypeError("Updated metadata must be an object")
		immutable = {
			"item_id", "source_id", "source_version", "content_ref", "content_sha256", "record_version",
			"previous_record_version", "review_status", "clinical_review_status",
			"safety_review_status", "reviewer_refs",
		}
		if immutable.intersection(metadata):
			raise ValueError("Updated metadata cannot replace identity, provenance, or review fields")
		from ..data.cleaning import clean_text, pii_findings, sensitive_data_findings

		content = clean_text(content)
		findings = pii_findings(content) + sensitive_data_findings(content)
		if findings:
			raise ValueError(f"Updated content requires privacy review: {', '.join(sorted(set(findings)))}")
		with self._connect() as connection:
			row = connection.execute(
				"SELECT * FROM items WHERE tenant_id = ? AND item_id = ? AND is_current = 1",
				(tenant_id, item_id),
			).fetchone()
			if row is None:
				raise KnowledgeNotFoundError("Knowledge item not found")
			current = json.loads(row["metadata_json"])
			source = self._current_source(tenant_id, row["source_id"])
			next_item = {**current, **metadata}
			next_item["content_sha256"] = hashlib.sha256(content.encode("utf-8")).hexdigest()
			next_item["review_status"] = "pending"
			next_item["clinical_review_status"] = "pending"
			next_item["safety_review_status"] = "pending"
			next_item["reviewer_refs"] = {"content": None, "clinical": None, "safety": None}
			next_item["record_version"] = _next_version(row["record_version"])
			next_item["previous_record_version"] = row["record_version"]
			next_item["last_reviewed_on"] = None
			next_item["updated_on"] = date.today().isoformat()
			next_item["review_due_on"] = None
			next_item["index_status"] = "not_indexed"
			next_item["embedding_status"] = (
				"pending" if self.embedding_provider is not None else "not_configured"
			)
			next_item["embedding_model"] = (
				self.embedding_provider.model_id if self.embedding_provider else None
			)
			next_item["embedding_version"] = (
				self.embedding_provider.model_version if self.embedding_provider else None
			)
			self._taxonomy_for_source(source).validate_item(next_item)
			connection.execute(
				"INSERT INTO items VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
				(tenant_id, item_id, next_item["record_version"], row["source_id"],
				 row["document_id"], _json(next_item), _utcnow()),
			)
			connection.execute(
				"INSERT INTO contents VALUES (?, ?, ?, ?)",
				(tenant_id, item_id, next_item["record_version"], content),
			)
			self._audit(connection, tenant_id, actor, "item_updated_pending_review", "item", item_id, {
				"from_version": row["record_version"], "to_version": next_item["record_version"],
			})
		return next_item

	def withdraw_source(self, tenant_id: str, source_id: str, actor: str, reason: str) -> dict[str, Any]:
		self._require_identity(tenant_id, actor)
		if not isinstance(reason, str) or not reason.strip():
			raise ValueError("Withdrawal reason is required")
		current = self._current_source(tenant_id, source_id)
		next_source = dict(current)
		next_source["update_status"] = "withdrawn"
		next_source["review_status"] = "withdrawn"
		next_source["rights_review"] = {**current["rights_review"], "status": "restricted"}
		next_source["record_version"] = _next_version(current["record_version"])
		next_source["previous_record_version"] = current["record_version"]
		next_source["last_reviewed_on"] = date.today().isoformat()
		self.taxonomy.validate_source(next_source)
		self._append_source_version(
			tenant_id, source_id, current["record_version"], next_source, actor,
			"source_withdrawn", {
				"reason": reason, "record_version": next_source["record_version"],
			},
		)
		return next_source

	def search(
		self,
		tenant_id: str,
		query: str,
		*,
		filters: dict[str, Any] | None = None,
		top_k: int = 5,
		mode: str = "hybrid",
		purpose: str = "internal",
	):
		from .retrieval import KnowledgeRetriever
		if not isinstance(query, str) or not query.strip():
			raise ValueError("query must be a non-empty string")
		if len(query) > MAX_QUERY_CHARACTERS:
			raise ValueError(
				f"query must not exceed {MAX_QUERY_CHARACTERS} characters",
			)
		return KnowledgeRetriever(self).search(
			tenant_id, query, filters=filters, top_k=top_k, mode=mode, purpose=purpose,
		)

	def item(self, tenant_id: str, item_id: str, version: str | None = None) -> dict[str, Any]:
		with self._connect() as connection:
			if version is None:
				row = connection.execute(
					"SELECT * FROM items WHERE tenant_id = ? AND item_id = ? AND is_current = 1",
					(tenant_id, item_id),
				).fetchone()
			else:
				row = connection.execute(
					"SELECT * FROM items WHERE tenant_id = ? AND item_id = ? AND record_version = ?",
					(tenant_id, item_id, version),
				).fetchone()
		if row is None:
			raise KnowledgeNotFoundError("Knowledge item not found")
		return json.loads(row["metadata_json"])

	def list_sources(self, tenant_id: str) -> tuple[dict[str, Any], ...]:
		with self._connect() as connection:
			rows = connection.execute(
				"SELECT metadata_json FROM sources WHERE tenant_id = ? AND is_current = 1 ORDER BY source_id",
				(tenant_id,),
			).fetchall()
		return tuple(json.loads(row["metadata_json"]) for row in rows)

	def list_documents(self, tenant_id: str, *, limit: int = 100) -> tuple[dict[str, Any], ...]:
		if not 1 <= limit <= 1000:
			raise ValueError("limit must be between 1 and 1000")
		with self._connect() as connection:
			rows = connection.execute(
				"SELECT document_id, source_id, file_name, raw_sha256, status, error, created_at "
				"FROM documents WHERE tenant_id = ? ORDER BY created_at DESC LIMIT ?",
				(tenant_id, limit),
			).fetchall()
		return tuple(dict(row) for row in rows)

	def record_retrieval(
		self, tenant_id: str, actor: str, mode: str, result_count: int,
	) -> None:
		self._require_identity(tenant_id, actor)
		if mode not in {"keyword", "semantic", "hybrid"}:
			raise ValueError("Unsupported retrieval mode")
		if not isinstance(result_count, int) or isinstance(result_count, bool) or result_count < 0:
			raise ValueError("result_count must be a non-negative integer")
		with self._connect() as connection:
			self._audit(connection, tenant_id, actor, "retrieval_performed", "retrieval", uuid.uuid4().hex, {
				"requested_mode": mode, "result_count": result_count,
			})

	def audit_events(
		self, tenant_id: str, *, entity_type: str | None = None,
		entity_id: str | None = None, limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		if not 1 <= limit <= 1000:
			raise ValueError("limit must be between 1 and 1000")
		clauses = ["tenant_id = ?"]
		params: list[Any] = [tenant_id]
		if entity_type:
			clauses.append("entity_type = ?")
			params.append(entity_type)
		if entity_id:
			clauses.append("entity_id = ?")
			params.append(entity_id)
		params.append(limit)
		with self._connect() as connection:
			rows = connection.execute(
				f"SELECT * FROM audit_events WHERE {' AND '.join(clauses)} "
				"ORDER BY created_at DESC LIMIT ?", params,
			).fetchall()
		return tuple({
			"event_id": row["event_id"], "actor": row["actor"], "action": row["action"],
			"entity_type": row["entity_type"], "entity_id": row["entity_id"],
			"detail": json.loads(row["detail_json"]), "created_at": row["created_at"],
		} for row in rows)

	def _index_item(self, tenant_id: str, item_id: str, version: str, actor: str) -> None:
		with self._connect() as connection:
			row = connection.execute(
				"SELECT c.content_text, i.metadata_json FROM contents c JOIN items i "
				"USING (tenant_id, item_id, record_version) "
				"WHERE c.tenant_id = ? AND c.item_id = ? AND c.record_version = ? AND i.is_current = 1",
				(tenant_id, item_id, version),
			).fetchone()
			if row is None:
				raise KnowledgeNotFoundError("Knowledge item version not found")
			item = json.loads(row["metadata_json"])
			chunks = _chunk_text(row["content_text"])
			chunk_ids: list[str] = []
			for ordinal, (chunk_text, locator) in enumerate(chunks):
				chunk_id = uuid.uuid4().hex
				chunk_ids.append(chunk_id)
				connection.execute(
					"INSERT INTO chunks "
					"(tenant_id, chunk_id, item_id, record_version, ordinal, source_locator, "
					"chunk_text, embedding_json, embedding_model, embedding_version) "
					"VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL)",
					(tenant_id, chunk_id, item_id, version, ordinal, locator, chunk_text),
				)
				connection.execute(
					"INSERT INTO chunk_search(tenant_id, chunk_id, chunk_text) VALUES (?, ?, ?)",
					(tenant_id, chunk_id, chunk_text),
				)
				item["index_status"] = "indexed"
				item["embedding_status"] = (
					"pending" if self.embedding_provider is not None else "not_configured"
				)
				if self.embedding_provider is not None:
					item["embedding_model"] = self.embedding_provider.model_id
					item["embedding_version"] = self.embedding_provider.model_version
			connection.execute(
				"UPDATE items SET metadata_json = ? WHERE tenant_id = ? AND item_id = ? AND record_version = ?",
				(_json(item), tenant_id, item_id, version),
			)
		if self.embedding_provider is not None:
			try:
				texts = [text for text, _ in chunks]
				vectors = self.embedding_provider.encode(texts)
				if len(vectors) != len(texts):
					raise ValueError("Embedding provider returned the wrong number of vectors")
				if vectors and any(len(vector) != len(vectors[0]) for vector in vectors):
					raise ValueError("Embedding provider returned vectors with inconsistent dimensions")
				with self._connect() as connection:
					for chunk_id, vector in zip(chunk_ids, vectors):
						if not vector or any(not math.isfinite(float(value)) for value in vector):
							raise ValueError("Embedding provider returned an invalid vector")
						connection.execute(
							"UPDATE chunks SET embedding_json = ?, embedding_model = ?, embedding_version = ? "
							"WHERE tenant_id = ? AND chunk_id = ?",
							(_json([float(value) for value in vector]),
							 self.embedding_provider.model_id, self.embedding_provider.model_version,
							 tenant_id, chunk_id),
						)
				with self._connect() as connection:
					item["embedding_status"] = "ready"
					connection.execute(
						"UPDATE items SET metadata_json = ? WHERE tenant_id = ? AND item_id = ? AND record_version = ?",
						(_json(item), tenant_id, item_id, version),
					)
					self._audit(connection, tenant_id, actor, "item_embedded", "item", item_id, {
						"model_id": self.embedding_provider.model_id,
						"model_version": self.embedding_provider.model_version,
					})
			except Exception as exc:
				_LOGGER.exception("Knowledge embedding failed item_id=%s", item_id)
				with self._connect() as connection:
					item["embedding_status"] = "failed"
					connection.execute(
						"UPDATE items SET metadata_json = ? WHERE tenant_id = ? AND item_id = ? AND record_version = ?",
						(_json(item), tenant_id, item_id, version),
					)
					self._audit(connection, tenant_id, actor, "embedding_failed", "item", item_id, {
						"error_type": type(exc).__name__,
					})

	def _current_source(self, tenant_id: str, source_id: str) -> dict[str, Any]:
		with self._connect() as connection:
			row = connection.execute(
				"SELECT metadata_json FROM sources WHERE tenant_id = ? AND source_id = ? AND is_current = 1",
				(tenant_id, source_id),
			).fetchone()
		if row is None:
			raise KnowledgeNotFoundError("Knowledge source not found")
		return json.loads(row["metadata_json"])

	def _taxonomy_for_source(self, source: dict[str, Any]) -> TaxonomyRegistry:
		return TaxonomyRegistry(
			self.taxonomy.domains, self.taxonomy.subdomains, self.taxonomy.collections,
			self.taxonomy.capabilities, self.taxonomy.relationships,
			{**self.taxonomy.sources, source["source_id"]: source}, self.taxonomy.modules,
			self.taxonomy.issue_catalog, self.taxonomy.item_validator,
			self.taxonomy.source_validator, self.taxonomy.issue_record_validator,
		)

	@staticmethod
	def _source_can_process(source: dict[str, Any]) -> bool:
		license_info = source.get("license", {})
		review_due = source.get("review_due_on")
		return (
			source.get("rights_review", {}).get("status") == "approved"
			and source.get("review_status") == "approved"
			and source.get("update_status") == "current"
			and license_info.get("commercial_ai_use_permission") == _PERMITTED
			and license_info.get("knowledge_retrieval_permission") == _PERMITTED
			and source.get("clinical_review", {}).get("status") in {"approved", "not_required"}
			and (not review_due or review_due >= date.today().isoformat())
		)

	@staticmethod
	def _require_source_retrievable(source: dict[str, Any], purpose: str) -> None:
		if not KnowledgeRepository._source_can_process(source):
			raise KnowledgePermissionError("Source is not approved for knowledge retrieval")
		if source.get("review_due_on") and source["review_due_on"] < date.today().isoformat():
			raise KnowledgePermissionError("Source review is overdue")
		if purpose == "third_party" and source.get("license", {}).get("redistribution_permission") != _PERMITTED:
			raise KnowledgePermissionError("Third-party retrieval requires explicit redistribution permission")
		if purpose not in {"internal", "third_party"}:
			raise ValueError("Unsupported knowledge retrieval purpose")

	@staticmethod
	def _require_identity(tenant_id: str, actor: str) -> None:
		if not isinstance(tenant_id, str) or not tenant_id.strip():
			raise ValueError("tenant_id is required")
		if not isinstance(actor, str) or not actor.strip():
			raise ValueError("actor is required")

	def _source_contributor(self, tenant_id: str, source_id: str) -> str | None:
		with self._connect() as connection:
			row = connection.execute(
				"SELECT actor FROM audit_events WHERE tenant_id = ? AND entity_type = 'source' "
				"AND entity_id = ? AND action IN ('source_registered', 'source_updated_pending_review') "
				"ORDER BY rowid DESC LIMIT 1",
				(tenant_id, source_id),
			).fetchone()
		return row["actor"] if row else None

	def _item_contributor(self, tenant_id: str, item_id: str) -> str | None:
		with self._connect() as connection:
			row = connection.execute(
				"SELECT actor FROM audit_events WHERE tenant_id = ? AND entity_type = 'item' "
				"AND entity_id = ? AND action IN ('item_ingested', 'item_updated_pending_review') "
				"ORDER BY rowid DESC LIMIT 1",
				(tenant_id, item_id),
			).fetchone()
		return row["actor"] if row else None

	def _append_source_version(
		self, tenant_id: str, source_id: str, expected_version: str,
		source: dict[str, Any], actor: str, action: str, detail: dict[str, Any],
	) -> None:
		with self._connect() as connection:
			connection.execute("BEGIN IMMEDIATE")
			row = connection.execute(
				"SELECT record_version FROM sources WHERE tenant_id = ? AND source_id = ? "
				"AND is_current = 1",
				(tenant_id, source_id),
			).fetchone()
			if row is None:
				raise KnowledgeNotFoundError("Knowledge source not found")
			if row["record_version"] != expected_version:
				raise KnowledgeConflictError("Source version changed; reload before updating")
			cursor = connection.execute(
				"UPDATE sources SET is_current = 0 WHERE tenant_id = ? AND source_id = ? "
				"AND record_version = ? AND is_current = 1",
				(tenant_id, source_id, expected_version),
			)
			if cursor.rowcount != 1:
				raise KnowledgeConflictError("Source version changed; reload before updating")
			connection.execute(
				"INSERT INTO sources VALUES (?, ?, ?, 1, ?, ?)",
				(tenant_id, source_id, source["record_version"], _json(source), _utcnow()),
			)
			self._audit(connection, tenant_id, actor, action, "source", source_id, detail)

	@staticmethod
	def _source_review_status(source: dict[str, Any]) -> str:
		rights_status = source["rights_review"]["status"]
		clinical_status = source["clinical_review"]["status"]
		for status in ("rejected", "restricted"):
			if rights_status == status or clinical_status == status:
				return status
		if rights_status == "approved" and clinical_status in {"approved", "not_required"}:
			return "approved"
		return "pending"

	@staticmethod
	def _audit(
		connection: sqlite3.Connection, tenant_id: str, actor: str, action: str,
		entity_type: str, entity_id: str, detail: dict[str, Any],
	) -> None:
		connection.execute(
			"INSERT INTO audit_events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
			(uuid.uuid4().hex, tenant_id, actor, action, entity_type, entity_id, _json(detail), _utcnow()),
		)

	@staticmethod
	def _processing_event(
		connection: sqlite3.Connection, tenant_id: str, document_id: str,
		status: str, detail: str,
	) -> None:
		connection.execute(
			"INSERT INTO processing_events VALUES (?, ?, ?, ?, ?, ?)",
			(uuid.uuid4().hex, tenant_id, document_id, status, detail, _utcnow()),
		)

	def _set_document_status(
		self, tenant_id: str, document_id: str, status: str, error: str | None,
		actor: str, *, detail: dict[str, Any] | None = None,
	) -> None:
		with self._connect() as connection:
			connection.execute(
				"UPDATE documents SET status = ?, error = ? WHERE tenant_id = ? AND document_id = ?",
				(status, error, tenant_id, document_id),
			)
			self._processing_event(connection, tenant_id, document_id, status, error or "Processing complete")
			self._audit(connection, tenant_id, actor, f"document_{status}", "document", document_id,
						detail or {"error": error})


def _chunk_text(text: str, chunk_size: int = 1600, overlap: int = 200) -> list[tuple[str, str | None]]:
	if chunk_size < 1 or overlap < 0 or overlap >= chunk_size:
		raise ValueError("Invalid knowledge chunk size or overlap")
	paragraphs = text.splitlines()
	result: list[tuple[str, str | None]] = []
	buffer: list[str] = []
	start_line = 1
	current_line = 1
	for paragraph in paragraphs or [text]:
		if len("\n".join(buffer)) + len(paragraph) + 1 > chunk_size and buffer:
			chunk = "\n".join(buffer).strip()
			if chunk:
				result.append((chunk, f"line:{start_line}-{current_line - 1}"))
			tail = chunk[-overlap:] if overlap else ""
			buffer = [tail, paragraph] if tail else [paragraph]
			start_line = max(1, current_line - 1)
		else:
			buffer.append(paragraph)
		current_line += max(1, paragraph.count("\n") + 1)
	chunk = "\n".join(buffer).strip()
	if chunk:
		result.append((chunk, f"line:{start_line}-{current_line - 1}"))
	return result
