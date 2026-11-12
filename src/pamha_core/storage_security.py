from __future__ import annotations

import os

_LOCAL_ENVIRONMENTS = {"development", "dev", "testing", "test", "local"}


def require_local_sqlite(environment_variable: str) -> None:
	"""Prevent sensitive SQLite repositories from being used outside local environments."""
	environment = os.environ.get(environment_variable, "").strip().casefold()
	if environment not in _LOCAL_ENVIRONMENTS:
		raise RuntimeError(
			"Sensitive SQLite storage is restricted to local development and testing; "
			"configure a production encrypted, access-isolated database backend"
		)
