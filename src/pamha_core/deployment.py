from __future__ import annotations

import importlib
import os
import re
from collections.abc import Callable
from typing import Any, Protocol

from .platform_api import WSGIApplication
from .platform_runtime import PlatformSettings, configure_platform_logging
from .secrets import EnvironmentSecretProvider, SecretProvider
from .inference.observability import configure_structured_logging

_FACTORY_PATH = re.compile(
	r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*:"
	r"[A-Za-z_][A-Za-z0-9_]*$"
)


class PlatformApplicationFactory(Protocol):
	def __call__(
		self,
		*,
		settings: PlatformSettings,
		secrets: SecretProvider,
	) -> WSGIApplication:
		...


def create_application(
	factory_path: str | None = None,
	*,
	secrets: SecretProvider | None = None,
) -> WSGIApplication:
	"""Load a deployment-owned PAMHA factory without importing Peptok runtime code."""
	configured_path = factory_path or os.environ.get("PAMHA_DEPLOYMENT_FACTORY")
	if not isinstance(configured_path, str) or not _FACTORY_PATH.fullmatch(configured_path):
		raise ValueError(
			"PAMHA_DEPLOYMENT_FACTORY must use the trusted module:factory form"
		)
	configure_platform_logging()
	configure_structured_logging(logger_name="pamha.intelligence.api")
	configure_structured_logging(logger_name="pamha.intelligence.orchestration")
	secret_provider = _load_secret_provider() if secrets is None else secrets
	if not callable(getattr(secret_provider, "get_secret", None)):
		raise TypeError("secrets must implement get_secret(name)")
	factory = _load_factory(configured_path)
	application = factory(
		settings=PlatformSettings.from_environment(),
		secrets=secret_provider,
	)
	if not callable(application):
		raise TypeError("Deployment factory must return a WSGI application")
	return application


def _load_factory(path: str) -> PlatformApplicationFactory:
	module_name, attribute_name = path.split(":", 1)
	module = importlib.import_module(module_name)
	factory = getattr(module, attribute_name, None)
	if not callable(factory):
		raise TypeError("Configured deployment factory is not callable")
	return factory


def _load_secret_provider() -> SecretProvider:
	factory_path = os.environ.get("PAMHA_SECRET_PROVIDER_FACTORY")
	if not factory_path:
		return EnvironmentSecretProvider()
	if not _FACTORY_PATH.fullmatch(factory_path):
		raise ValueError(
			"PAMHA_SECRET_PROVIDER_FACTORY must use the trusted module:factory form"
		)
	module_name, attribute_name = factory_path.split(":", 1)
	module = importlib.import_module(module_name)
	factory: Any = getattr(module, attribute_name, None)
	if not callable(factory):
		raise TypeError("Configured secret provider factory is not callable")
	provider = factory()
	if not callable(getattr(provider, "get_secret", None)):
		raise TypeError("Secret provider must implement get_secret(name)")
	return provider


__all__ = ["PlatformApplicationFactory", "create_application"]
