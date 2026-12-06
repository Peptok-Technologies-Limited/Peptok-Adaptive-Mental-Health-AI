"""Shared contracts for PAMHA backend intelligence systems."""

from importlib import import_module
from typing import Any

from .contracts import (
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
	serialize_engine_response,
)
from .inference import (
	EngineInference,
	EngineInferenceIdentityResolver,
	EngineModelBinding,
	TenantBoundInferenceIdentityResolver,
)
from .orchestration import IntelligenceRequestOrchestrator, OperationPolicy
from .runtime import (
	ENGINE_IDS,
	PlatformServiceApplicationFactory,
	create_intelligence_wsgi_app,
	create_pamha_platform_wsgi_app,
)

_MODEL_PROVIDER_EXPORTS = frozenset({
	"PAMHAEmotionProvider",
	"PAMHAGroundedAnswerGenerator",
	"PAMHAJournalAnalysisProvider",
	"PAMHAModelProviders",
	"PAMHAReasoningProvider",
	"JOURNAL_ANALYSIS_ENGINE_ID",
	"create_model_backed_providers",
})


def __getattr__(name: str) -> Any:
	if name in _MODEL_PROVIDER_EXPORTS:
		return getattr(import_module(".model_providers", __name__), name)
	raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
	"ENGINE_IDS",
	"JOURNAL_ANALYSIS_ENGINE_ID",
	"EngineInference",
	"EngineInferenceIdentityResolver",
	"EngineModelBinding",
	"EngineRequestContext",
	"EngineResponse",
	"EngineResponseStatus",
	"IntelligenceRequestOrchestrator",
	"OperationPolicy",
	"PAMHAEmotionProvider",
	"PAMHAGroundedAnswerGenerator",
	"PAMHAJournalAnalysisProvider",
	"PAMHAModelProviders",
	"PAMHAReasoningProvider",
	"PlatformServiceApplicationFactory",
	"TenantBoundInferenceIdentityResolver",
	"authorize_engine_context",
	"create_intelligence_wsgi_app",
	"create_model_backed_providers",
	"create_pamha_platform_wsgi_app",
	"serialize_engine_response",
]
