from __future__ import annotations

import sqlite3
import time

import pytest

from pamha_core.timeouts import connect_sqlite, request_deadline_scope


def test_sqlite_lock_wait_is_bounded_by_active_request_deadline(tmp_path):
	database = tmp_path / "deadline.sqlite3"
	writer = sqlite3.connect(database)
	writer.execute("CREATE TABLE records (value TEXT)")
	writer.commit()
	writer.execute("BEGIN IMMEDIATE")
	clock = [0.0]

	try:
		with request_deadline_scope(1.0, clock=lambda: clock[0]):
			connection = connect_sqlite(database, timeout_seconds=5)
			clock[0] = 0.95
			started = time.monotonic()
			try:
				with pytest.raises(sqlite3.OperationalError, match="locked"):
					connection.execute("INSERT INTO records VALUES ('blocked')")
			finally:
				connection.close()
	finally:
		writer.rollback()
		writer.close()

	assert time.monotonic() - started < 0.5


def test_sqlite_long_query_is_interrupted_when_request_deadline_expires():
	started = time.monotonic()
	with request_deadline_scope(started + 0.02):
		connection = connect_sqlite(":memory:", timeout_seconds=5)
		try:
			with pytest.raises(sqlite3.OperationalError, match="interrupted"):
				connection.execute("""
					WITH RECURSIVE sequence(value) AS (
						VALUES (0)
						UNION ALL
						SELECT value + 1 FROM sequence WHERE value < 100000000
					)
					SELECT sum(value) FROM sequence
				""")
		finally:
			connection.close()

	assert time.monotonic() - started < 0.5
