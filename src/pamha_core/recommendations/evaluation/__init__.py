"""Offline recommendation evaluation and consent-scoped operational analytics."""

from .analytics import (
	DATA_PURPOSE_EVALUATION_ANALYTICS,
	EVALUATION_EVENT_WRITE_SCOPE,
	EVALUATION_REPORT_READ_SCOPE,
	OPERATIONS_REPORT_READ_SCOPE,
	RecommendationEvaluationAnalytics,
	RequestMetrics,
)
from .offline import (
	EvaluationAcceptancePolicy,
	EvaluationAcceptanceResult,
	EvaluationDataset,
	EvaluationResult,
	evaluate_acceptance,
	load_evaluation_dataset,
	ranking_metrics,
	run_offline_evaluation,
	save_evaluation_result,
)

__all__ = [
	"DATA_PURPOSE_EVALUATION_ANALYTICS",
	"EVALUATION_EVENT_WRITE_SCOPE",
	"EVALUATION_REPORT_READ_SCOPE",
	"OPERATIONS_REPORT_READ_SCOPE",
	"EvaluationAcceptancePolicy",
	"EvaluationAcceptanceResult",
	"EvaluationDataset",
	"EvaluationResult",
	"RecommendationEvaluationAnalytics",
	"RequestMetrics",
	"load_evaluation_dataset",
	"evaluate_acceptance",
	"ranking_metrics",
	"run_offline_evaluation",
	"save_evaluation_result",
]
