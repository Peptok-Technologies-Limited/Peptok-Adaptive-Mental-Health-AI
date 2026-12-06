from __future__ import annotations

import math
import sqlite3
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from os import PathLike
from typing import Any

_REQUEST_DEADLINE: ContextVar[float | None] = ContextVar(
	"pamha_request_deadline", default=None,
)
_REQUEST_CLOCK: ContextVar[Callable[[], float]] = ContextVar(
	"pamha_request_clock", default=time.monotonic,
)


class _DeadlineSQLiteConnection(sqlite3.Connection):
	_pamha_timeout_seconds: float

	def _set_request_busy_timeout(self) -> None:
		if current_request_deadline() is None:
			return
		timeout = remaining_timeout(self._pamha_timeout_seconds)
		super().execute(f"PRAGMA busy_timeout = {max(0, int(timeout * 1000))}")

	def execute(self, sql: str, parameters: Any = (), /) -> sqlite3.Cursor:
		self._set_request_busy_timeout()
		return super().execute(sql, parameters)

	def executemany(self, sql: str, seq_of_parameters: Any, /) -> sqlite3.Cursor:
		self._set_request_busy_timeout()
		return super().executemany(sql, seq_of_parameters)

	def executescript(self, sql_script: str, /) -> sqlite3.Cursor:
		self._set_request_busy_timeout()
		return super().executescript(sql_script)


def current_request_deadline() -> float | None:
	return _REQUEST_DEADLINE.get()


def current_request_clock() -> Callable[[], float]:
	return _REQUEST_CLOCK.get()


def current_request_time() -> float:
	return current_request_clock()()


def remaining_timeout(
	configured_seconds: float,
	*,
	deadline: float | None = None,
	now: float | None = None,
) -> float:
	if (
		isinstance(configured_seconds, bool)
		or not isinstance(configured_seconds, (int, float))
		or not math.isfinite(configured_seconds)
		or configured_seconds <= 0
	):
		raise ValueError("configured_seconds must be positive and finite")
	active_deadline = current_request_deadline() if deadline is None else deadline
	if active_deadline is None:
		return float(configured_seconds)
	current = current_request_time() if now is None else now
	remaining = active_deadline - current
	if remaining <= 0:
		raise TimeoutError("Request deadline exceeded")
	return min(float(configured_seconds), remaining)


def connect_sqlite(
	database: str | PathLike[str],
	*,
	timeout_seconds: float,
	**kwargs: Any,
) -> sqlite3.Connection:
	timeout = remaining_timeout(timeout_seconds)
	connection = sqlite3.connect(
		database,
		timeout=timeout,
		factory=_DeadlineSQLiteConnection,
		**kwargs,
	)
	connection._pamha_timeout_seconds = float(timeout_seconds)
	deadline = current_request_deadline()
	if deadline is not None:
		connection.set_progress_handler(
			lambda: int(current_request_time() >= deadline),
			1000,
		)
	return connection


@contextmanager
def request_deadline_scope(
	deadline: float,
	*,
	clock: Callable[[], float] | None = None,
) -> Generator[float, None, None]:
	if (
		isinstance(deadline, bool)
		or not isinstance(deadline, (int, float))
		or not math.isfinite(deadline)
	):
		raise ValueError("deadline must be a finite monotonic timestamp")
	previous = current_request_deadline()
	effective_deadline = deadline if previous is None else min(previous, deadline)
	token: Token[float | None] = _REQUEST_DEADLINE.set(effective_deadline)
	clock_token: Token[Callable[[], float]] | None = None
	if clock is not None:
		clock_token = _REQUEST_CLOCK.set(clock)
	try:
		yield effective_deadline
	finally:
		_REQUEST_DEADLINE.reset(token)
		if clock_token is not None:
			_REQUEST_CLOCK.reset(clock_token)


__all__ = [
	"connect_sqlite",
	"current_request_clock",
	"current_request_deadline",
	"current_request_time",
	"remaining_timeout",
	"request_deadline_scope",
]
