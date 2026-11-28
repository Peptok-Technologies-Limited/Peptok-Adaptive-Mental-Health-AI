from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Protocol

_SECRET_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")


class SecretProvider(Protocol):
	def get_secret(self, name: str) -> str:
		"""Return a required secret or raise when it is unavailable."""
		...


class EnvironmentSecretProvider:
	"""Read explicitly named deployment-injected secrets without logging values."""

	def __init__(
		self,
		environ: Mapping[str, str] | None = None,
		*,
		prefix: str = "PAMHA_SECRET_",
	):
		if not isinstance(prefix, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]*", prefix):
			raise ValueError("Secret environment prefix must be an uppercase identifier")
		self._environ = os.environ if environ is None else environ
		self._prefix = prefix

	def get_secret(self, name: str) -> str:
		if not isinstance(name, str) or not _SECRET_NAME.fullmatch(name):
			raise ValueError("Secret names must be uppercase identifiers")
		value = self._environ.get(f"{self._prefix}{name}")
		if not isinstance(value, str) or not value:
			raise KeyError(f"Required secret {name} is unavailable")
		return value


__all__ = ["EnvironmentSecretProvider", "SecretProvider"]
