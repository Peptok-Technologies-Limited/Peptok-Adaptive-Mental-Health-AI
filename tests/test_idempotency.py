import pytest

from pamha_core.idempotency import (
	IdempotencyConflictError,
	IdempotencyInProgressError,
	SQLiteIdempotencyStore,
)


def test_sqlite_idempotency_store_reuses_only_matching_completed_responses(
	tmp_path, monkeypatch,
):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "test")
	database = tmp_path / "idempotency.sqlite3"
	store = SQLiteIdempotencyStore(database)
	calls = []

	def handler():
		calls.append(True)
		return {"operation": "created", "resource_ref": "opaque-ref"}

	first = store.execute("tenant-a:/v1/resources", "request-key-001", {
		"data": {"kind": "support"},
	}, handler)
	reopened = SQLiteIdempotencyStore(database)
	replayed = reopened.execute("tenant-a:/v1/resources", "request-key-001", {
		"data": {"kind": "support"},
	}, handler)

	assert first == replayed
	assert len(calls) == 1
	with pytest.raises(IdempotencyConflictError, match="different request"):
		store.execute("tenant-a:/v1/resources", "request-key-001", {
			"data": {"kind": "different"},
		}, handler)


def test_idempotency_store_detects_concurrent_and_failed_requests(tmp_path, monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "test")
	store = SQLiteIdempotencyStore(tmp_path / "idempotency.sqlite3")

	def concurrent_handler():
		with pytest.raises(IdempotencyInProgressError):
			store.execute(
				"tenant-a:/v1/resources",
				"request-key-002",
				{"data": {}},
				lambda: {"unreachable": True},
			)
		return {"status": "completed"}

	assert store.execute(
		"tenant-a:/v1/resources",
		"request-key-002",
		{"data": {}},
		concurrent_handler,
	) == {"status": "completed"}

	def failing_handler():
		raise RuntimeError("provider failure")

	with pytest.raises(RuntimeError, match="provider failure"):
		store.execute(
			"tenant-a:/v1/resources",
			"request-key-003",
			{"data": {}},
			failing_handler,
		)
	with pytest.raises(IdempotencyConflictError, match="prior request"):
		store.execute(
			"tenant-a:/v1/resources",
			"request-key-003",
			{"data": {}},
			lambda: {"status": "must_not_run"},
		)


def test_sqlite_idempotency_storage_is_restricted_to_local_environments(tmp_path, monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")

	with pytest.raises(RuntimeError, match="restricted to local"):
		SQLiteIdempotencyStore(tmp_path / "idempotency.sqlite3")
