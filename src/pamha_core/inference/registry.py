from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

from .manifest import DEPLOYMENT_STATES, validate_manifest
from .storage import ArtifactStore, LocalArtifactStore, sha256_file

_TRANSITIONS = {
	"registered": {"validating", "disabled"},
	"validating": {"available", "failed_validation"},
	"available": {"validating", "loading", "active", "unloading", "disabled", "deprecated"},
	"active": {"validating", "loading", "unloading", "available", "disabled", "deprecated"},
	"disabled": {"validating", "available", "deprecated"},
	"deprecated": {"validating", "loading", "unloading", "disabled", "available"},
	"failed_validation": {"validating", "disabled"},
	"loading": {"available", "active", "deprecated", "loading_failed"},
	"loading_failed": {"validating", "loading", "disabled"},
	"unloading": {"available", "disabled", "deprecated"},
}


def _now() -> str:
	return datetime.now(timezone.utc).isoformat()


class ModelRegistry:
	"""Single-host local registry; checkpoint and tokenizer files remain outside SQLite."""

	def __init__(self, storage_root: Path, artifact_store: ArtifactStore | None = None):
		self.root = storage_root.resolve()
		self.root.mkdir(parents=True, exist_ok=True)
		self.artifact_store = artifact_store or LocalArtifactStore(self.root)
		self.database = self.root / "registry.sqlite3"
		self._lock = threading.RLock()
		self._initialize()

	@contextmanager
	def _connection(self) -> Iterator[sqlite3.Connection]:
		connection = sqlite3.connect(self.database, timeout=30, isolation_level=None)
		connection.row_factory = sqlite3.Row
		try:
			connection.execute("PRAGMA foreign_keys = ON")
			connection.execute("PRAGMA busy_timeout = 30000")
			yield connection
		finally:
			connection.close()

	def _initialize(self) -> None:
		with self._connection() as connection:
			connection.executescript("""
				CREATE TABLE IF NOT EXISTS models (
					model_id TEXT NOT NULL,
					model_version TEXT NOT NULL,
					manifest_json TEXT NOT NULL,
					created_at TEXT NOT NULL,
					updated_at TEXT NOT NULL,
					PRIMARY KEY (model_id, model_version)
				);
				CREATE TABLE IF NOT EXISTS model_events (
					event_id INTEGER PRIMARY KEY AUTOINCREMENT,
					model_id TEXT NOT NULL,
					model_version TEXT NOT NULL,
					from_state TEXT,
					to_state TEXT NOT NULL,
					cause TEXT NOT NULL,
					occurred_at TEXT NOT NULL
				);
				CREATE TABLE IF NOT EXISTS active_deployments (
					model_id TEXT PRIMARY KEY,
					model_version TEXT NOT NULL,
					FOREIGN KEY (model_id, model_version)
						REFERENCES models(model_id, model_version)
				);
			""")
			connection.execute("BEGIN IMMEDIATE")
			rows = connection.execute(
				"SELECT model_id, model_version, manifest_json FROM models"
			).fetchall()
			for row in rows:
				manifest = json.loads(row["manifest_json"])
				if manifest.get("deployment_status") in {"validating", "loading", "unloading"}:
					old = manifest["deployment_status"]
					active = connection.execute(
						"SELECT 1 FROM active_deployments WHERE model_id = ? AND model_version = ?",
						(manifest["model_id"], manifest["model_version"]),
					).fetchone() is not None
					if old == "validating":
						target = "failed_validation"
						manifest["validation_status"] = "failed"
					elif old == "unloading":
						target = (
							"active" if active else
							("deprecated" if manifest.get("deprecated") else "available")
						)
					else:
						target = "active" if active else "loading_failed"
					manifest["deployment_status"] = target
					manifest["validation_report"] = {
						"error": "Interrupted operation recovered during registry startup"
					}
					self._write_manifest(connection, manifest)
					self._event(
						connection, manifest["model_id"], manifest["model_version"], old,
						target, "Recovered interrupted operation at startup",
					)
			connection.commit()

	@staticmethod
	def _write_manifest(connection: sqlite3.Connection, manifest: dict[str, Any]) -> None:
		connection.execute(
			"UPDATE models SET manifest_json = ?, updated_at = ? WHERE model_id = ? AND model_version = ?",
			(
				json.dumps(manifest, sort_keys=True, separators=(",", ":")),
				_now(), manifest["model_id"], manifest["model_version"],
			),
		)

	@staticmethod
	def _event(
		connection: sqlite3.Connection, model_id: str, model_version: str,
		from_state: str | None, to_state: str, cause: str,
	) -> None:
		connection.execute(
			"INSERT INTO model_events "
			"(model_id, model_version, from_state, to_state, cause, occurred_at) "
			"VALUES (?, ?, ?, ?, ?, ?)",
			(model_id, model_version, from_state, to_state, cause, _now()),
		)

	def resolve_path(self, relative_path: str, *, must_exist: bool = True) -> Path:
		return self.artifact_store.resolve(relative_path, must_exist=must_exist)

	def discover_checkpoints(self, directory: str = "artifacts") -> list[dict[str, Any]]:
		base = self.resolve_path(directory)
		if not base.is_dir():
			raise ValueError("Checkpoint discovery path must be a directory")
		found = []
		for candidate in sorted(base.rglob("*.pt")):
			resolved = self.resolve_path(candidate.relative_to(self.root).as_posix())
			found.append({
				"path": resolved.relative_to(self.root).as_posix(),
				"size_bytes": resolved.stat().st_size,
				"sha256": sha256_file(resolved),
			})
		return found

	def register(self, manifest: dict[str, Any], cause: str = "Model version registered") -> dict[str, Any]:
		if not isinstance(cause, str) or not cause.strip():
			raise ValueError("Registration cause must be a non-empty string")
		record = json.loads(json.dumps(manifest, allow_nan=False))
		record["registered_at"] = _now()
		record["validation_status"] = "pending"
		record["deployment_status"] = "registered"
		if "deprecated" not in record:
			record["deprecated"] = False
		record.pop("validated_at", None)
		validate_manifest(record)
		self.resolve_path(record["checkpoint_path"], must_exist=False)
		self.resolve_path(record["tokenizer"]["path"], must_exist=False)
		for relative_path in record["tokenizer"]["files"]:
			self.resolve_path(
				(PurePosixPath(record["tokenizer"]["path"]) / relative_path).as_posix(),
				must_exist=False,
			)
		with self._lock, self._connection() as connection:
			try:
				connection.execute("BEGIN IMMEDIATE")
				existing_version = connection.execute(
					"SELECT 1 FROM models WHERE model_id = ? AND model_version = ?",
					(record["model_id"], record["model_version"]),
				).fetchone()
				if existing_version is not None:
					raise ValueError(
						f"Model version already registered: "
						f"{record['model_id']}@{record['model_version']}"
					)
				existing = connection.execute(
					"SELECT manifest_json FROM models"
				).fetchall()
				for row in existing:
					registered = json.loads(row["manifest_json"])
					if registered["checkpoint_path"] == record["checkpoint_path"]:
						raise ValueError(
							"Checkpoint artifact is already associated with a registered model version"
						)
				now = _now()
				connection.execute(
					"INSERT INTO models(model_id, model_version, manifest_json, created_at, updated_at) "
					"VALUES (?, ?, ?, ?, ?)",
					(
						record["model_id"], record["model_version"],
						json.dumps(record, sort_keys=True, separators=(",", ":")), now, now,
					),
				)
				self._event(
					connection, record["model_id"], record["model_version"], None,
					"registered", cause.strip(),
				)
				connection.commit()
			except sqlite3.IntegrityError as exc:
				connection.rollback()
				raise ValueError(
					f"Model version already registered: {record['model_id']}@{record['model_version']}"
				) from exc
			except Exception:
				connection.rollback()
				raise
		return record

	def get(self, model_id: str, model_version: str) -> dict[str, Any]:
		with self._connection() as connection:
			row = connection.execute(
				"SELECT manifest_json FROM models WHERE model_id = ? AND model_version = ?",
				(model_id, model_version),
			).fetchone()
		if row is None:
			raise KeyError(f"Model version not found: {model_id}@{model_version}")
		return json.loads(row["manifest_json"])

	def versions(self, model_id: str) -> list[dict[str, Any]]:
		with self._connection() as connection:
			rows = connection.execute(
				"SELECT manifest_json FROM models WHERE model_id = ? ORDER BY created_at, model_version",
				(model_id,),
			).fetchall()
		return [json.loads(row["manifest_json"]) for row in rows]

	def list_models(self) -> list[dict[str, Any]]:
		with self._connection() as connection:
			rows = connection.execute(
				"SELECT manifest_json FROM models ORDER BY model_id, created_at, model_version"
			).fetchall()
		return [json.loads(row["manifest_json"]) for row in rows]

	def _transition(
		self, model_id: str, model_version: str, target: str, cause: str,
	) -> dict[str, Any]:
		if target not in DEPLOYMENT_STATES:
			raise ValueError(f"Unsupported lifecycle state: {target}")
		if not isinstance(cause, str) or not cause.strip():
			raise ValueError("Lifecycle transition cause must be a non-empty string")
		with self._lock, self._connection() as connection:
			connection.execute("BEGIN IMMEDIATE")
			row = connection.execute(
				"SELECT manifest_json FROM models WHERE model_id = ? AND model_version = ?",
				(model_id, model_version),
			).fetchone()
			if row is None:
				connection.rollback()
				raise KeyError(f"Model version not found: {model_id}@{model_version}")
			manifest = json.loads(row["manifest_json"])
			current = manifest["deployment_status"]
			if target not in _TRANSITIONS[current]:
				connection.rollback()
				raise ValueError(f"Invalid model lifecycle transition: {current} -> {target}")
			if current == "validating" and target in {"available", "failed_validation"}:
				connection.rollback()
				raise ValueError("Validation outcomes must be recorded with _record_validation")
			if current == "active" and target in {"validating", "available", "disabled"}:
				connection.rollback()
				raise ValueError("Active deployment changes must use ModelManager operations")
			if target == "active":
				active_row = connection.execute(
					"SELECT model_version FROM active_deployments WHERE model_id = ?",
					(model_id,),
				).fetchone()
				if active_row is None or active_row["model_version"] != model_version:
					connection.rollback()
					raise ValueError("Activation must use the atomic ModelRegistry.activate operation")
			manifest["deployment_status"] = target
			if target == "available":
				manifest["validation_status"] = "passed"
				manifest["validated_at"] = _now()
			elif target == "failed_validation":
				manifest["validation_status"] = "failed"
			self._write_manifest(connection, manifest)
			self._event(connection, model_id, model_version, current, target, cause.strip())
			connection.commit()
		return manifest

	def _record_validation(
		self, model_id: str, model_version: str, report: dict[str, Any], cause: str,
	) -> dict[str, Any]:
		if not isinstance(report, dict) or not isinstance(report.get("valid"), bool):
			raise ValueError("Validation report must explicitly state a boolean valid result")
		if not isinstance(cause, str) or not cause.strip():
			raise ValueError("Validation cause must be a non-empty string")
		target = "available" if report.get("valid") is True else "failed_validation"
		with self._lock, self._connection() as connection:
			connection.execute("BEGIN IMMEDIATE")
			row = connection.execute(
				"SELECT manifest_json FROM models WHERE model_id = ? AND model_version = ?",
				(model_id, model_version),
			).fetchone()
			if row is None:
				connection.rollback()
				raise KeyError(f"Model version not found: {model_id}@{model_version}")
			manifest = json.loads(row["manifest_json"])
			if manifest["deployment_status"] != "validating":
				connection.rollback()
				raise ValueError("Model must be validating before its result can be recorded")
			old_state = manifest["deployment_status"]
			manifest["deployment_status"] = target
			manifest["validation_status"] = "passed" if report["valid"] else "failed"
			if report["valid"]:
				manifest["validated_at"] = _now()
				if report.get("parameter_count") is not None:
					manifest["parameter_count"] = report["parameter_count"]
			manifest["validation_report"] = report
			validate_manifest(manifest)
			self._write_manifest(connection, manifest)
			self._event(
				connection, model_id, model_version, old_state, target, cause.strip(),
			)
			connection.commit()
		return manifest

	def _activate_loaded(
		self, model_id: str, model_version: str, cause: str,
		*, allow_deprecated: bool = False,
	) -> dict[str, Any]:
		if not isinstance(cause, str) or not cause.strip():
			raise ValueError("Activation cause must be a non-empty string")
		with self._lock, self._connection() as connection:
			connection.execute("BEGIN IMMEDIATE")
			candidate_row = connection.execute(
				"SELECT manifest_json FROM models WHERE model_id = ? AND model_version = ?",
				(model_id, model_version),
			).fetchone()
			if candidate_row is None:
				connection.rollback()
				raise KeyError(f"Model version not found: {model_id}@{model_version}")
			candidate = json.loads(candidate_row["manifest_json"])
			candidate_status = candidate["deployment_status"]
			if candidate["validation_status"] != "passed":
				connection.rollback()
				raise ValueError("A model must pass validation before activation")
			if candidate.get("deprecated") and not allow_deprecated:
				connection.rollback()
				raise ValueError("Deprecated model activation requires explicit authorization")
			if candidate_status not in {"available", "loading", "deprecated"}:
				connection.rollback()
				raise ValueError(f"Model cannot be activated from state: {candidate_status}")
			old_row = connection.execute(
				"SELECT model_version FROM active_deployments WHERE model_id = ?",
				(model_id,),
			).fetchone()
			old_version = old_row["model_version"] if old_row is not None else None
			if old_version and old_version != model_version:
				old_manifest_row = connection.execute(
					"SELECT manifest_json FROM models WHERE model_id = ? AND model_version = ?",
					(model_id, old_version),
				).fetchone()
				old_manifest = json.loads(old_manifest_row["manifest_json"])
				if old_manifest["deployment_status"] == "active":
					old_manifest["deployment_status"] = (
						"deprecated" if old_manifest.get("deprecated") else "available"
					)
					self._write_manifest(connection, old_manifest)
					self._event(
						connection, model_id, old_version, "active", old_manifest["deployment_status"],
						f"Replaced by {model_version}: {cause.strip()}",
					)
			candidate["deployment_status"] = (
				"deprecated" if candidate.get("deprecated") else "active"
			)
			candidate["validation_status"] = "passed"
			self._write_manifest(connection, candidate)
			connection.execute(
				"INSERT INTO active_deployments(model_id, model_version) VALUES (?, ?) "
				"ON CONFLICT(model_id) DO UPDATE SET model_version = excluded.model_version",
				(model_id, model_version),
			)
			self._event(
				connection, model_id, model_version, candidate_status,
				candidate["deployment_status"], cause.strip(),
			)
			connection.commit()
		return candidate

	def active_version(self, model_id: str) -> str | None:
		with self._connection() as connection:
			row = connection.execute(
				"SELECT model_version FROM active_deployments WHERE model_id = ?", (model_id,)
			).fetchone()
		return None if row is None else str(row["model_version"])

	def _remove_active(self, model_id: str, model_version: str, cause: str) -> None:
		if not isinstance(cause, str) or not cause.strip():
			raise ValueError("Deactivation cause must be a non-empty string")
		with self._lock, self._connection() as connection:
			connection.execute("BEGIN IMMEDIATE")
			row = connection.execute(
				"SELECT model_version FROM active_deployments WHERE model_id = ?", (model_id,)
			).fetchone()
			if row is None or row["model_version"] != model_version:
				connection.rollback()
				raise ValueError("Requested model version is not active")
			manifest_row = connection.execute(
				"SELECT manifest_json FROM models WHERE model_id = ? AND model_version = ?",
				(model_id, model_version),
			).fetchone()
			manifest = json.loads(manifest_row["manifest_json"])
			if manifest["deployment_status"] != "unloading":
				connection.rollback()
				raise ValueError("Active model must enter unloading before deactivation")
			connection.execute(
				"DELETE FROM active_deployments WHERE model_id = ?", (model_id,)
			)
			target = "deprecated" if manifest.get("deprecated") else "available"
			manifest["deployment_status"] = target
			self._write_manifest(connection, manifest)
			self._event(connection, model_id, model_version, "unloading", target, cause.strip())
			connection.commit()

	def deprecate(self, model_id: str, model_version: str, cause: str) -> dict[str, Any]:
		if not isinstance(cause, str) or not cause.strip():
			raise ValueError("Deprecation cause must be a non-empty string")
		manifest = self.get(model_id, model_version)
		if manifest["deployment_status"] not in {"available", "active"}:
			raise ValueError("Only available or active model versions can be deprecated")
		with self._lock, self._connection() as connection:
			connection.execute("BEGIN IMMEDIATE")
			row = connection.execute(
				"SELECT manifest_json FROM models WHERE model_id = ? AND model_version = ?",
				(model_id, model_version),
			).fetchone()
			current = json.loads(row["manifest_json"])
			if current["deployment_status"] not in {"available", "active"}:
				connection.rollback()
				raise ValueError("Model lifecycle state changed before deprecation")
			old_state = current["deployment_status"]
			current["deployment_status"] = "deprecated"
			current["deprecated"] = True
			self._write_manifest(connection, current)
			self._event(connection, model_id, model_version, old_state, "deprecated", cause.strip())
			connection.commit()
		return current

	def update_metadata(
		self, model_id: str, model_version: str, changes: dict[str, Any], cause: str,
	) -> dict[str, Any]:
		allowed = {"description", "limitations", "capabilities"}
		if not changes or changes.keys() - allowed:
			raise ValueError("Only description, limitations, and capabilities may be updated")
		if not isinstance(cause, str) or not cause.strip():
			raise ValueError("Metadata update cause must be a non-empty string")
		with self._lock, self._connection() as connection:
			connection.execute("BEGIN IMMEDIATE")
			row = connection.execute(
				"SELECT manifest_json FROM models WHERE model_id = ? AND model_version = ?",
				(model_id, model_version),
			).fetchone()
			if row is None:
				connection.rollback()
				raise KeyError(f"Model version not found: {model_id}@{model_version}")
			manifest = json.loads(row["manifest_json"])
			old_state = manifest["deployment_status"]
			manifest.update(changes)
			validate_manifest(manifest)
			self._write_manifest(connection, manifest)
			self._event(
				connection, model_id, model_version, old_state, old_state, cause.strip(),
			)
			connection.commit()
		return manifest

	def events(self, model_id: str, model_version: str) -> list[dict[str, Any]]:
		with self._connection() as connection:
			rows = connection.execute(
				"SELECT from_state, to_state, cause, occurred_at FROM model_events "
				"WHERE model_id = ? AND model_version = ? ORDER BY event_id",
				(model_id, model_version),
			).fetchall()
		return [dict(row) for row in rows]

	def recover_interrupted(self) -> None:
		"""Compatibility hook; initialization performs recovery automatically."""
		self._initialize()
