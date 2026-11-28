from __future__ import annotations

from .contracts import InferenceContext
from .engine import (
	GenerationEngine,
	GenerationOptions,
	GenerationRequest,
	GenerationResult,
)
from .manager import ModelManager
from .observability import InferenceMonitor
from .security import (
	AuthorizationService,
	InferenceCapacityError,
	RequestGuard,
	SecureGenerationRequest,
)


class InferenceAuthorizationError(PermissionError):
	"""The authenticated principal is not authorized for this model operation."""


class GenerationLimitError(ValueError):
	"""The request exceeds a configured generation-token limit."""


class PromptLimitError(ValueError):
	"""The prompt exceeds a tenant or model context limit."""


class RegistryInferenceService:
	"""Shared, registry-backed execution path for API and internal callers."""

	def __init__(
		self,
		engine: GenerationEngine,
		manager: ModelManager,
		request_guard: RequestGuard,
		authorization: AuthorizationService | None = None,
		monitor: InferenceMonitor | None = None,
	):
		self.engine = engine
		self.manager = manager
		self.request_guard = request_guard
		self.authorization = authorization or AuthorizationService(
			request_guard.tenant_manager,
		)
		self.monitor = monitor or InferenceMonitor()

	def generate(
		self, context: InferenceContext, request: GenerationRequest,
	) -> GenerationResult:
		if not isinstance(context, InferenceContext):
			raise TypeError("context must be an InferenceContext")
		if not isinstance(request, GenerationRequest):
			raise TypeError("request must be a GenerationRequest")
		if not isinstance(request.options, GenerationOptions):
			raise TypeError("request.options must be GenerationOptions")
		if request.model_id is None or request.model_version is None:
			raise ValueError("model_id and model_version are required")
		if request.options.max_new_tokens > self.request_guard.quota.max_generation_tokens:
			raise GenerationLimitError("max_new_tokens exceeds the tenant limit")

		principal = context.principal
		decision = self.authorization.authorize(
			principal,
			action="inference:generate",
			model_id=request.model_id,
			model_version=request.model_version,
			tenant_id=principal.tenant_id,
		)
		if not decision.allowed:
			raise InferenceAuthorizationError(decision.reason)

		secure_request = SecureGenerationRequest(
			model_id=request.model_id,
			model_version=request.model_version,
			prompt=request.prompt,
			tenant_id=principal.tenant_id,
			principal=principal,
			max_new_tokens=request.options.max_new_tokens,
		)

		def execute() -> GenerationResult:
			with self.request_guard.admit(principal, secure_request):
				if self.manager.registry.active_version(request.model_id) != request.model_version:
					raise InferenceAuthorizationError(
						"Requested model version is not the active deployment"
					)
				loaded = self.manager.load(
					request.model_id,
					request.model_version,
					device=getattr(self.engine, "device", "cpu"),
					precision=getattr(self.engine, "precision", "fp32"),
				)
				prompt_tokens = loaded.tokenizer.encode(
					request.prompt, add_bos=True, add_eos=False,
				)
				if len(prompt_tokens) > self.request_guard.quota.max_prompt_tokens:
					raise PromptLimitError
				context_length = loaded.manifest.get("context_length")
				if context_length is not None and len(prompt_tokens) > context_length:
					raise PromptLimitError
				return self.engine.generate(
					request.prompt,
					model_id=request.model_id,
					model_version=request.model_version,
					manager=self.manager,
					options=request.options,
				)

		return self.monitor.run(
			execute,
			component=context.caller,
			request_id=context.request_id,
			tenant_id=principal.tenant_id,
			model_id=request.model_id,
			model_version=request.model_version,
		)


__all__ = [
	"GenerationLimitError",
	"InferenceAuthorizationError",
	"InferenceCapacityError",
	"PromptLimitError",
	"RegistryInferenceService",
]
