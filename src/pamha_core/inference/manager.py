from __future__ import annotations

import gc
import threading
from contextlib import contextmanager
from typing import Iterator

import torch

from .loader import LoadedModel, ModelLoader
from .registry import ModelRegistry


class ModelManager:
	"""Coordinates persistent lifecycle with a single-process loaded-model cache."""

	def __init__(self, registry: ModelRegistry, loader: ModelLoader):
		self.registry = registry
		self.loader = loader
		self._lock = threading.RLock()
		self._loaded: dict[tuple[str, str], LoadedModel] = {}
		self._leases: dict[tuple[str, str], int] = {}

	@staticmethod
	def _validate_cause(cause: str) -> None:
		if not isinstance(cause, str) or not cause.strip():
			raise ValueError("Lifecycle cause must be a non-empty string")

	def validate(self, model_id: str, model_version: str) -> dict:
		with self._lock:
			return self._validate_locked(model_id, model_version)

	def _validate_locked(self, model_id: str, model_version: str) -> dict:
		manifest = self.registry.get(model_id, model_version)
		if (model_id, model_version) in self._loaded:
			raise ValueError("Unload a model before revalidating its artifacts")
		if self.registry.active_version(model_id) == model_version:
			raise ValueError("Deactivate an active model before revalidating it")
		if manifest["deployment_status"] not in {
			"registered", "available", "disabled", "deprecated",
			"failed_validation", "loading_failed",
		}:
			raise ValueError(
				f"Model cannot be validated from state: {manifest['deployment_status']}"
			)
		self.registry._transition(
			model_id, model_version, "validating", "Compatibility validation started",
		)
		try:
			report = self.loader.validate(self.registry.get(model_id, model_version))
		except Exception as exc:
			report = {"valid": False, "error": f"{type(exc).__name__}: {exc}"}
			self.registry._record_validation(
				model_id, model_version, report, "Compatibility validation failed",
			)
			raise
		self.registry._record_validation(
			model_id, model_version, report, "Compatibility validation passed",
		)
		return report

	def load(
		self, model_id: str, model_version: str, *, device: str = "cpu",
		precision: str = "fp32",
	) -> LoadedModel:
		key = (model_id, model_version)
		with self._lock:
			manifest = self.registry.get(model_id, model_version)
			if manifest["deployment_status"] not in {"available", "active", "deprecated", "loading_failed"}:
				raise ValueError(f"Model cannot be loaded from state: {manifest['deployment_status']}")
			if key in self._loaded:
				loaded = self._loaded[key]
				if str(loaded.device) != device or loaded.precision != precision:
					raise ValueError("Model version is already loaded with different runtime settings")
				return loaded
			if manifest["validation_status"] != "passed":
				raise ValueError("Model must pass validation before loading")
			previous_state = manifest["deployment_status"]
			if previous_state not in {"available", "active", "deprecated"}:
				if (
					previous_state == "loading_failed"
					and self.registry.active_version(model_id) == model_version
				):
					previous_state = "active"
				else:
					raise ValueError(f"Model cannot be loaded from state: {previous_state}")
			self.registry._transition(model_id, model_version, "loading", "Model load started")
			try:
				loaded = self.loader.load(
					self.registry.get(model_id, model_version),
					device=device,
					precision=precision,
				)
			except Exception as exc:
				self.registry._transition(
					model_id, model_version, "loading_failed",
					f"Model load failed: {type(exc).__name__}: {exc}",
				)
				raise
			self.registry._transition(
				model_id, model_version, previous_state, "Model load completed",
			)
			self._loaded[key] = loaded
			return loaded

	def activate(
		self, model_id: str, model_version: str, *, cause: str,
		device: str = "cpu", precision: str = "fp32", allow_deprecated: bool = False,
	) -> LoadedModel:
		self._validate_cause(cause)
		key = (model_id, model_version)
		with self._lock:
			manifest = self.registry.get(model_id, model_version)
			current_status = manifest["deployment_status"]
			if manifest["validation_status"] != "passed":
				raise ValueError("Model must pass validation before activation")
			if manifest.get("deprecated") and not allow_deprecated:
				raise ValueError("Deprecated model activation requires explicit authorization")
			if current_status not in {"available", "deprecated"}:
				if current_status == "active" and self.registry.active_version(model_id) == model_version:
					return self.load(model_id, model_version, device=device, precision=precision)
				raise ValueError(f"Model cannot be activated from state: {current_status}")
			previous_version = self.registry.active_version(model_id)
			try:
				loaded = self._loaded.get(key)
				if loaded is not None:
					if str(loaded.device) != device or loaded.precision != precision:
						raise ValueError("Model version is already loaded with different runtime settings")
				else:
					self.registry._transition(
						model_id, model_version, "loading",
						"Candidate model activation load started",
					)
					loaded = self.loader.load(
						self.registry.get(model_id, model_version),
						device=device,
						precision=precision,
					)
				self.registry._activate_loaded(
					model_id, model_version, cause, allow_deprecated=allow_deprecated,
				)
			except Exception as exc:
				current = self.registry.get(model_id, model_version)
				if current["deployment_status"] == "loading":
					self.registry._transition(
						model_id, model_version, "loading_failed",
						f"Model activation failed: {type(exc).__name__}: {exc}",
					)
				raise
			loaded.manifest = self.registry.get(model_id, model_version)
			self._loaded[key] = loaded
			if previous_version and previous_version != model_version:
				previous_key = (model_id, previous_version)
				if previous_key in self._loaded:
					self._loaded[previous_key].manifest = self.registry.get(
						model_id, previous_version,
					)
			return loaded

	def rollback(
		self, model_id: str, model_version: str, *, cause: str,
		allow_deprecated: bool = False,
	) -> LoadedModel:
		self._validate_cause(cause)
		return self.activate(
			model_id, model_version, cause=f"Rollback: {cause}",
			allow_deprecated=allow_deprecated,
		)

	def active(
		self, model_id: str, *, device: str = "cpu", precision: str = "fp32",
	) -> LoadedModel:
		with self._lock:
			version = self.registry.active_version(model_id)
			if version is None:
				raise KeyError(f"No active model version for {model_id}")
			loaded = self._loaded.get((model_id, version))
			if loaded is not None:
				return loaded
			return self.load(model_id, version, device=device, precision=precision)

	@contextmanager
	def lease(self, model_id: str, model_version: str) -> Iterator[LoadedModel]:
		key = (model_id, model_version)
		with self._lock:
			loaded = self._loaded.get(key)
			if loaded is None:
				raise KeyError(f"Model version is not loaded: {model_id}@{model_version}")
			manifest = self.registry.get(model_id, model_version)
			if manifest["deployment_status"] not in {"available", "active", "deprecated"}:
				raise ValueError(
					f"Model cannot serve leases from state: {manifest['deployment_status']}"
				)
			self._leases[key] = self._leases.get(key, 0) + 1
		try:
			yield loaded
		finally:
			with self._lock:
				self._leases[key] -= 1
				if self._leases[key] == 0:
					del self._leases[key]

	def deactivate(self, model_id: str, model_version: str, *, cause: str) -> None:
		self._validate_cause(cause)
		key = (model_id, model_version)
		with self._lock:
			if self.registry.active_version(model_id) != model_version:
				raise ValueError("Requested model version is not active")
			if self._leases.get(key, 0):
				raise RuntimeError("Cannot deactivate a model while inference leases are in flight")
			manifest = self.registry.get(model_id, model_version)
			self.registry._transition(
				model_id, model_version, "unloading", "Active model deactivation started",
			)
			self._loaded.pop(key, None)
			self.registry._remove_active(model_id, model_version, cause)
			self._release_device(manifest, key)

	def deprecate(self, model_id: str, model_version: str, *, cause: str) -> None:
		self._validate_cause(cause)
		with self._lock:
			manifest = self.registry.deprecate(model_id, model_version, cause)
			key = (model_id, model_version)
			if key in self._loaded:
				self._loaded[key].manifest = manifest

	def disable(self, model_id: str, model_version: str, *, cause: str) -> None:
		self._validate_cause(cause)
		key = (model_id, model_version)
		with self._lock:
			if self.registry.active_version(model_id) == model_version:
				self.deactivate(model_id, model_version, cause=cause)
			elif key in self._loaded:
				self.unload(model_id, model_version, cause=cause)
			manifest = self.registry.get(model_id, model_version)
			if manifest["deployment_status"] == "disabled":
				return
			self.registry._transition(model_id, model_version, "disabled", cause)

	def unload(self, model_id: str, model_version: str, *, cause: str) -> None:
		self._validate_cause(cause)
		key = (model_id, model_version)
		with self._lock:
			if self.registry.active_version(model_id) == model_version:
				self.deactivate(model_id, model_version, cause=cause)
				return
			if self._leases.get(key, 0):
				raise RuntimeError("Cannot unload a model while inference leases are in flight")
			if key not in self._loaded:
				return
			manifest = self.registry.get(model_id, model_version)
			original_state = manifest["deployment_status"]
			if original_state not in {"available", "deprecated"}:
				raise ValueError(f"Model cannot be unloaded from state: {original_state}")
			self.registry._transition(
				model_id, model_version, "unloading", "Model unload started",
			)
			self._loaded.pop(key, None)
			self._release_device(manifest, key)
			target = "deprecated" if manifest.get("deprecated") else "available"
			self.registry._transition(model_id, model_version, target, cause)

	def _release_device(self, manifest: dict, key: tuple[str, str]) -> None:
		del manifest, key
		gc.collect()
		if torch.cuda.is_available():
			torch.cuda.empty_cache()
