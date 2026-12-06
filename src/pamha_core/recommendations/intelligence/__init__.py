"""Context-aware, safety-gated recommendation orchestration."""

from .candidates import Candidate, CandidateBatch, CandidateGenerator
from .context import (
	AggregatedContext,
	ContextAggregationError,
	ContextAggregator,
)
from .contracts import (
	DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION,
	ConsentVerifier,
	ContextFact,
	ContextSource,
	RankingConfiguration,
	RecommendationPolicy,
	RecommendationPolicyProvider,
	RecommendationPreferences,
	RecommendationRequest,
	SafetyAction,
	SafetyDirective,
	SafetyEscalationRouter,
	SafetyProvider,
)
from .engine import RecommendationIntelligenceService
from .interpretation import ContextInterpreter, InterpretedContext
from .policy import JsonRecommendationPolicyProvider
from .ranking import (
	ExplainableRanker,
	RankedCandidate,
	load_ranking_configuration,
	select_diverse,
)

__all__ = [
	"AggregatedContext",
	"Candidate",
	"CandidateBatch",
	"CandidateGenerator",
	"ConsentVerifier",
	"ContextAggregationError",
	"ContextAggregator",
	"ContextFact",
	"ContextInterpreter",
	"ContextSource",
	"DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION",
	"ExplainableRanker",
	"InterpretedContext",
	"JsonRecommendationPolicyProvider",
	"RankedCandidate",
	"RankingConfiguration",
	"RecommendationIntelligenceService",
	"RecommendationPolicy",
	"RecommendationPolicyProvider",
	"RecommendationPreferences",
	"RecommendationRequest",
	"SafetyAction",
	"SafetyDirective",
	"SafetyEscalationRouter",
	"SafetyProvider",
	"load_ranking_configuration",
	"select_diverse",
]
