from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from ..inference.contracts import InferenceContext, InferenceService
from ..inference.engine import (
	GenerationError,
	GenerationOptions,
	GenerationRequest,
	GenerationResult,
)
from ..inference.gateway import (
	GenerationLimitError,
	InferenceCapacityError,
	PromptLimitError,
)
from ..inference.security import Principal
from .api import EngineUnavailableError
from .contracts import EngineRequestContext

_ENGINE_ID = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_MAX_PROMPT_CHARACTERS = 32_768
_MAX_GENERATION_TOKENS = 512


@dataclass(frozen=True)
class EngineModelBinding:
	"""An explicitly pinned model deployment for one engine."""

	engine_id: str
	model_id: str
	model_version: str
	max_new_tokens: int = 256

	def __post_init__(self) -> None:
		if not isinstance(self.engine_id, str) or not _ENGINE_ID.fullmatch(self.engine_id):
			raise ValueError("engine_id must be a stable snake_case identifier")
		for name in ("model_id", "model_version"):
			value = getattr(self, name)
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{name} must be a non-empty pinned model reference")
		if (
			not isinstance(self.max_new_tokens, int)
			or isinstance(self.max_new_tokens, bool)
			or not 1 <= self.max_new_tokens <= _MAX_GENERATION_TOKENS
		):
			raise ValueError(
				f"max_new_tokens must be between 1 and {_MAX_GENERATION_TOKENS}"
			)


class EngineInferenceIdentityResolver(Protocol):
	def resolve(self, context: EngineRequestContext) -> Principal: ...


class TenantBoundInferenceIdentityResolver:
	"""Create an internal inference identity after engine scope and consent checks.

	The inference gateway still checks the tenant's model access, tenant-level
	inference grant, quota, and request capacity. No request-body identity is used.
	"""

	def resolve(self, context: EngineRequestContext) -> Principal:
		if not isinstance(context, EngineRequestContext):
			raise TypeError("context must be an EngineRequestContext")
		return Principal(
			tenant_id=context.tenant_id,
			subject=context.principal.subject,
			roles=tuple(sorted(context.principal.roles)),
			permissions=("inference:generate",),
			scopes=tuple(sorted(context.principal.scopes)),
			mfa_verified=context.principal.mfa_verified,
		)


class EngineInference:
	"""Tenant-scoped adapter from engine requests to PAMHA's central gateway."""

	def __init__(
		self,
		service: InferenceService,
		model_bindings: Mapping[str, EngineModelBinding],
		identity_resolver: EngineInferenceIdentityResolver | None = None,
	):
		if not callable(getattr(service, "generate", None)):
			raise TypeError("service must implement the PAMHA InferenceService contract")
		if not isinstance(model_bindings, Mapping):
			raise TypeError("model_bindings must be a mapping")
		if not model_bindings:
			raise ValueError("model_bindings must configure at least one engine")
		bindings = dict(model_bindings)
		if any(
			not isinstance(engine_id, str)
			or not isinstance(binding, EngineModelBinding)
			or binding.engine_id != engine_id
			for engine_id, binding in bindings.items()
		):
			raise ValueError("Each model binding must match its engine ID")
		self.service = service
		self.model_bindings = bindings
		self.identity_resolver = identity_resolver or TenantBoundInferenceIdentityResolver()

	def generate(
		self,
		context: EngineRequestContext,
		engine_id: str,
		prompt: str,
		*,
		max_new_tokens: int | None = None,
	) -> str:
		if not isinstance(context, EngineRequestContext):
			raise TypeError("context must be an EngineRequestContext")
		binding = self.model_bindings.get(engine_id)
		if binding is None:
			raise EngineUnavailableError(
				f"No pinned PAMHA inference model is configured for {engine_id}"
			)
		if not isinstance(prompt, str) or not prompt.strip():
			raise ValueError("prompt must be non-empty text")
		if len(prompt) > _MAX_PROMPT_CHARACTERS:
			raise ValueError("prompt exceeds the engine inference character limit")
		token_limit = binding.max_new_tokens if max_new_tokens is None else max_new_tokens
		if (
			not isinstance(token_limit, int)
			or isinstance(token_limit, bool)
			or not 1 <= token_limit <= binding.max_new_tokens
		):
			raise ValueError("max_new_tokens exceeds the engine's configured limit")
		principal = self.identity_resolver.resolve(context)
		if not isinstance(principal, Principal) or principal.tenant_id != context.tenant_id:
			raise TypeError("identity_resolver must return a tenant-matching inference Principal")
		try:
			result = self.service.generate(
				InferenceContext(
					principal=principal,
					request_id=context.request_id,
					caller=engine_id,
					purpose=f"inference_{engine_id}",
				),
				GenerationRequest(
					prompt=prompt,
					model_id=binding.model_id,
					model_version=binding.model_version,
					options=GenerationOptions(
						max_new_tokens=token_limit,
						temperature=1.0,
						top_p=1.0,
						greedy=True,
						deterministic=True,
					),
				),
			)
		except PermissionError:
			raise
		except (
			GenerationLimitError,
			InferenceCapacityError,
			PromptLimitError,
			GenerationError,
			KeyError,
			TimeoutError,
			ConnectionError,
			OSError,
		) as error:
			raise EngineUnavailableError(
				"PAMHA central inference is unavailable or not authorized"
			) from error
		if not isinstance(result, GenerationResult):
			raise EngineUnavailableError("PAMHA inference returned an invalid result")
		if result.model_id != binding.model_id or result.model_version != binding.model_version:
			raise EngineUnavailableError("PAMHA inference returned an unexpected model version")
		if len(result.generated_tokens) > token_limit:
			raise EngineUnavailableError("PAMHA inference exceeded the configured generation limit")
		if result.completion_text is not None:
			return result.completion_text
		if not result.text.startswith(prompt):
			raise EngineUnavailableError(
				"PAMHA inference did not preserve the request prompt boundary"
			)
		return result.text[len(prompt):]


__all__ = [
	"EngineInference",
	"EngineInferenceIdentityResolver",
	"EngineModelBinding",
	"TenantBoundInferenceIdentityResolver",
]
