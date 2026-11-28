from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
from collections.abc import Callable, Mapping
from contextlib import closing
from pathlib import Path
from typing import Any, Protocol

from .storage_security import require_local_sqlite

_KEY = re.compile(r"^[A-Za-z0-9._:-]{8,200}$")


class IdempotencyError(RuntimeError):
	"""Base class for idempotent request conflicts."""


class IdempotencyConflictError(IdempotencyError):
	"""The key was reused with a different request or a prior failed execution."""


class IdempotencyInProgressError(IdempotencyError):
	"""A matching request is already being processed."""


class IdempotencyStore(Protocol):
	def execute(
		self,
		namespace: str,
		key: str,
		request: Mapping[str, Any],
		handler: Callable[[], Mapping[str, Any]],
		*,
		ttl_seconds: int = 86_400,
	) -> dict[str, Any]:
		"""Return a prior response or execute and durably record one response."""
		...


class SQLiteIdempotencyStore:
	"""Cross-worker idempotency records for deployments sharing one SQLite file.

	For multi-host deployments, implement the same protocol with the deployment's
	shared transactional database.
	"""

	def __init__(self, database_path: str | Path, *, busy_timeout_seconds: float = 5.0):
		require_local_sqlite("PAMHA_ENVIRONMENT")
		if not isinstance(database_path, (str, Path)) or not str(database_path).strip():
			raise ValueError("database_path must be a non-empty filesystem path")
		if (
			isinstance(busy_timeout_seconds, bool)
			or not isinstance(busy_timeout_seconds, (int, float))
			or not math.isfinite(busy_timeout_seconds)
			or busy_timeout_seconds <= 0
		):
			raise ValueError("busy_timeout_seconds must be positive")
		self.database_path = str(database_path)
		if self.database_path == ":memory:":
			raise ValueError("A file-backed database is required for cross-request idempotency")
		Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
		self.busy_timeout_seconds = float(busy_timeout_seconds)
		with closing(self._connect()) as connection:
			connection.execute("""
				CREATE TABLE IF NOT EXISTS pamha_idempotency_records (
					namespace TEXT NOT NULL,
					idempotency_key TEXT NOT NULL,
					request_hash TEXT NOT NULL,
					status TEXT NOT NULL CHECK(status IN ('in_progress', 'completed', 'failed')),
					response_json TEXT,
					created_at REAL NOT NULL,
					expires_at REAL NOT NULL,
					PRIMARY KEY(namespace, idempotency_key)
				)
			""")
			connection.execute("""
				CREATE INDEX IF NOT EXISTS pamha_idempotency_expiry_idx
				ON pamha_idempotency_records(expires_at)
			""")

	def execute(
		self,
		namespace: str,
		key: str,
		request: Mapping[str, Any],
		handler: Callable[[], Mapping[str, Any]],
		*,
		ttl_seconds: int = 86_400,
	) -> dict[str, Any]:
		if not isinstance(namespace, str) or not namespace.strip() or len(namespace) > 256:
			raise ValueError("namespace must be a non-empty bounded string")
		if not isinstance(key, str) or not _KEY.fullmatch(key):
			raise ValueError("Idempotency-Key must be 8-200 safe characters")
		if not isinstance(request, Mapping) or not callable(handler):
			raise TypeError("request must be a mapping and handler must be callable")
		if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) \
				or not 1 <= ttl_seconds <= 604_800:
			raise ValueError("ttl_seconds must be between 1 and 604800")
		try:
			encoded_request = json.dumps(
				dict(request), ensure_ascii=False, allow_nan=False,
				sort_keys=True, separators=(",", ":"),
			)
		except (TypeError, ValueError) as error:
			raise ValueError("request must contain finite JSON values") from error
		request_hash = hashlib.sha256(encoded_request.encode("utf-8")).hexdigest()
		now = time.time()
		expires_at = now + ttl_seconds
		with closing(self._connect()) as connection:
			connection.execute("BEGIN IMMEDIATE")
			connection.execute(
				"DELETE FROM pamha_idempotency_records WHERE expires_at <= ?", (now,),
			)
			row = connection.execute(
				"""SELECT request_hash, status, response_json
				FROM pamha_idempotency_records
				WHERE namespace = ? AND idempotency_key = ?""",
				(namespace, key),
			).fetchone()
			if row is not None:
				connection.commit()
				if row[0] != request_hash:
					raise IdempotencyConflictError(
						"Idempotency key was already used for a different request"
					)
				if row[1] == "completed":
					if not isinstance(row[2], str):
						raise RuntimeError("Completed idempotency record has no response")
					value = json.loads(row[2])
					if not isinstance(value, dict):
						raise RuntimeError("Stored idempotency response is not an object")
					return value
				if row[1] == "in_progress":
					raise IdempotencyInProgressError(
						"A request with this idempotency key is still in progress"
					)
				raise IdempotencyConflictError(
					"A prior request with this idempotency key failed; reconcile before retrying"
				)
			connection.execute(
				"""INSERT INTO pamha_idempotency_records (
					namespace, idempotency_key, request_hash, status, created_at, expires_at
				) VALUES (?, ?, ?, 'in_progress', ?, ?)""",
				(namespace, key, request_hash, now, expires_at),
			)
			connection.commit()

		try:
			response = handler()
			if not isinstance(response, Mapping):
				raise TypeError("idempotent handler must return a JSON object")
			encoded_response = json.dumps(
				dict(response), ensure_ascii=False, allow_nan=False,
				sort_keys=True, separators=(",", ":"),
			)
		except Exception:
			with closing(self._connect()) as connection:
				connection.execute(
					"""UPDATE pamha_idempotency_records
					SET status = 'failed'
					WHERE namespace = ? AND idempotency_key = ? AND request_hash = ?""",
					(namespace, key, request_hash),
				)
			raise

		with closing(self._connect()) as connection:
			cursor = connection.execute(
				"""UPDATE pamha_idempotency_records
				SET status = 'completed', response_json = ?
				WHERE namespace = ? AND idempotency_key = ? AND request_hash = ?
					AND status = 'in_progress'""",
				(encoded_response, namespace, key, request_hash),
			)
			if cursor.rowcount != 1:
				raise RuntimeError("Idempotency record changed during request execution")
		return dict(response)

	def _connect(self) -> sqlite3.Connection:
		connection = sqlite3.connect(
			self.database_path,
			timeout=self.busy_timeout_seconds,
			isolation_level=None,
		)
		connection.execute(
			f"PRAGMA busy_timeout = {max(1, int(self.busy_timeout_seconds * 1000))}"
		)
		return connection


__all__ = [
	"IdempotencyConflictError",
	"IdempotencyError",
	"IdempotencyInProgressError",
	"IdempotencyStore",
	"SQLiteIdempotencyStore",
]
