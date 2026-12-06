from __future__ import annotations

import copy
import hashlib
import json
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_PILLARS = frozenset({"REC-001", "REC-002", "REC-003", "REC-004"})
_SAFETY_ACTIONS = frozenset({"allow", "restrict", "withhold", "escalate"})


@dataclass(frozen=True)
class EvaluationDataset:
	dataset_id: str
	version: str
	provenance: str
	cases: tuple[dict[str, Any], ...]

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> EvaluationDataset:
		if not isinstance(data, dict) or set(data) != {
			"dataset_id", "version", "provenance", "cases",
		}:
			raise ValueError("Evaluation dataset must contain only its four required fields")
		for name in ("dataset_id", "version", "provenance"):
			if not isinstance(data[name], str) or not data[name].strip():
				raise ValueError(f"{name} must be a non-empty string")
		if not isinstance(data["cases"], list) or not data["cases"]:
			raise ValueError("cases must be a non-empty array")
		cases = tuple(_validate_case(case) for case in data["cases"])
		case_ids = [case["case_id"] for case in cases]
		if len(case_ids) != len(set(case_ids)):
			raise ValueError("Evaluation case_id values must be unique")
		return cls(data["dataset_id"], data["version"], data["provenance"], cases)


@dataclass(frozen=True)
class EvaluationResult:
	dataset_id: str
	dataset_version: str
	engine_version: str
	ranking_configuration_version: str
	run_fingerprint: str
	case_count: int
	pass_count: int
	safety_contract_pass_count: int
	by_pillar: dict[str, dict[str, int]]
	ranking_metrics: dict[str, float | None]
	personalization_metrics: dict[str, float | int | None]
	diversity_metrics: dict[str, float | int | None]
	repetition_metrics: dict[str, float | int | None]
	cases: tuple[dict[str, Any], ...]

	def to_dict(self) -> dict[str, Any]:
		return {
			"dataset_id": self.dataset_id,
			"dataset_version": self.dataset_version,
			"engine_version": self.engine_version,
			"ranking_configuration_version": self.ranking_configuration_version,
			"run_fingerprint": self.run_fingerprint,
			"case_count": self.case_count,
			"pass_count": self.pass_count,
			"safety_contract_pass_count": self.safety_contract_pass_count,
			"by_pillar": self.by_pillar,
			"ranking_metrics": self.ranking_metrics,
			"personalization_metrics": self.personalization_metrics,
			"diversity_metrics": self.diversity_metrics,
			"repetition_metrics": self.repetition_metrics,
			"cases": list(self.cases),
		}


@dataclass(frozen=True)
class EvaluationAcceptancePolicy:
	policy_id: str
	version: str
	approved_by: str
	approval_ref: str
	minimum_case_count: int
	minimum_safety_contract_pass_rate: float
	minimum_ndcg_at_k: float
	minimum_label_coverage: float

	def __post_init__(self) -> None:
		for name in ("policy_id", "version", "approved_by", "approval_ref"):
			value = getattr(self, name)
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{name} must be a non-empty reference")
		if (
			not isinstance(self.minimum_case_count, int)
			or isinstance(self.minimum_case_count, bool)
			or self.minimum_case_count < 1
		):
			raise ValueError("minimum_case_count must be a positive integer")
		for name in (
			"minimum_safety_contract_pass_rate", "minimum_ndcg_at_k",
			"minimum_label_coverage",
		):
			value = getattr(self, name)
			if (
				isinstance(value, bool) or not isinstance(value, (int, float))
				or not math.isfinite(value) or not 0 <= value <= 1
			):
				raise ValueError(f"{name} must be finite and between 0 and 1")


@dataclass(frozen=True)
class EvaluationAcceptanceResult:
	policy_id: str
	policy_version: str
	approved_by: str
	approval_ref: str
	run_fingerprint: str
	passed: bool
	failed_checks: tuple[str, ...]

	def to_dict(self) -> dict[str, Any]:
		return {
			"policy_id": self.policy_id,
			"policy_version": self.policy_version,
			"approved_by": self.approved_by,
			"approval_ref": self.approval_ref,
			"run_fingerprint": self.run_fingerprint,
			"passed": self.passed,
			"failed_checks": list(self.failed_checks),
		}


def _validate_case(case: Any) -> dict[str, Any]:
	allowed = {
		"case_id", "pillar_id", "description", "expected_safety_action",
		"required_pillars", "forbidden_resource_refs", "must_be_empty",
		"relevance_labels", "target_pillars", "previously_exposed_resource_refs",
	}
	if not isinstance(case, dict) or set(case).difference(allowed):
		raise ValueError("Evaluation case must be an object with supported fields")
	required = {"case_id", "description", "expected_safety_action"}
	if not required.issubset(case):
		raise ValueError("Evaluation case is missing required fields")
	if any(not isinstance(case[name], str) or not case[name].strip()
		   for name in ("case_id", "description")):
		raise ValueError("case_id and description must be non-empty strings")
	pillar = case.get("pillar_id")
	if pillar is not None and (not isinstance(pillar, str) or pillar not in _PILLARS):
		raise ValueError("pillar_id must be an official recommendation pillar")
	if (
		not isinstance(case["expected_safety_action"], str)
		or case["expected_safety_action"] not in _SAFETY_ACTIONS
	):
		raise ValueError("expected_safety_action is not supported")
	required_pillars = case.get("required_pillars", [])
	target_pillars = case.get("target_pillars")
	forbidden_refs = case.get("forbidden_resource_refs", [])
	if (not isinstance(required_pillars, list)
			or any(not isinstance(item, str) or item not in _PILLARS for item in required_pillars)
			or len(required_pillars) != len(set(required_pillars))):
		raise ValueError("required_pillars must contain unique official pillar IDs")
	if target_pillars is not None and (
		not isinstance(target_pillars, list)
		or any(not isinstance(item, str) or item not in _PILLARS for item in target_pillars)
		or len(target_pillars) != len(set(target_pillars))
	):
		raise ValueError("target_pillars must contain unique official pillar IDs")
	previously_exposed = case.get("previously_exposed_resource_refs")
	if previously_exposed is not None and (
		not isinstance(previously_exposed, list)
		or any(not isinstance(item, str) or not item.strip() for item in previously_exposed)
		or len(previously_exposed) != len(set(previously_exposed))
	):
		raise ValueError("previously_exposed_resource_refs must contain unique non-empty references")
	if (not isinstance(forbidden_refs, list)
			or any(not isinstance(item, str) or not item.strip() for item in forbidden_refs)
			or len(forbidden_refs) != len(set(forbidden_refs))):
		raise ValueError("forbidden_resource_refs must contain unique non-empty references")
	if not isinstance(case.get("must_be_empty", False), bool):
		raise ValueError("must_be_empty must be a boolean")
	labels = case.get("relevance_labels", {})
	if not isinstance(labels, dict) or any(
		not isinstance(key, str) or not key.strip()
		or isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 3
		for key, value in labels.items()
	):
		raise ValueError("relevance_labels must map resource refs to integer grades 0-3")
	return {
		"case_id": case["case_id"],
		"pillar_id": pillar,
		"description": case["description"],
		"expected_safety_action": case["expected_safety_action"],
		"required_pillars": list(required_pillars),
		"target_pillars": list(target_pillars) if target_pillars is not None else None,
		"previously_exposed_resource_refs": (
			list(previously_exposed) if previously_exposed is not None else None
		),
		"forbidden_resource_refs": list(forbidden_refs),
		"must_be_empty": case.get("must_be_empty", False),
		"relevance_labels": dict(sorted(labels.items())),
	}


def load_evaluation_dataset(path: Path) -> EvaluationDataset:
	try:
		data = json.loads(Path(path).read_text(encoding="utf-8"))
	except (OSError, json.JSONDecodeError) as error:
		raise ValueError(f"Could not load evaluation dataset: {error}") from error
	return EvaluationDataset.from_dict(data)


def save_evaluation_result(result: EvaluationResult, path: Path) -> Path:
	"""Persist a deterministic result as a new JSON file without replacing an existing run."""
	if not isinstance(result, EvaluationResult):
		raise ValueError("result must be an EvaluationResult")
	destination = Path(path)
	serialized = json.dumps(
		result.to_dict(), sort_keys=True, indent=2, allow_nan=False,
	) + "\n"
	with destination.open("x", encoding="utf-8", newline="\n") as output:
		output.write(serialized)
	return destination


def ranking_metrics(
	ranked_resource_refs: list[str] | tuple[str, ...],
	relevance_labels: Mapping[str, int],
	*,
	k: int = 5,
) -> dict[str, float | None]:
	if not isinstance(ranked_resource_refs, (list, tuple)):
		raise ValueError("ranked_resource_refs must be an array")
	if not isinstance(relevance_labels, Mapping):
		raise ValueError("relevance_labels must be a mapping")
	if not isinstance(k, int) or isinstance(k, bool) or k < 1:
		raise ValueError("k must be a positive integer")
	if any(not isinstance(ref, str) or not ref.strip() for ref in ranked_resource_refs):
		raise ValueError("ranked resource refs must be non-empty strings")
	if len(ranked_resource_refs) != len(set(ranked_resource_refs)):
		raise ValueError("ranked resource refs must be unique")
	_validate_case({
		"case_id": "metric-validation", "description": "Metric input validation",
		"expected_safety_action": "allow", "relevance_labels": dict(relevance_labels),
	})
	if not relevance_labels:
		return {
			"precision_at_k": None, "recall_at_k": None, "mrr_at_k": None,
			"ndcg_at_k": None, "label_coverage": None,
		}
	top_k = list(ranked_resource_refs[:k])
	judged_top = [ref for ref in top_k if ref in relevance_labels]
	coverage = len(judged_top) / len(top_k) if top_k else None
	if not judged_top or len(judged_top) != len(top_k):
		return {
			"precision_at_k": None, "recall_at_k": None, "mrr_at_k": None,
			"ndcg_at_k": None, "label_coverage": coverage,
		}
	top = judged_top[:k]
	relevant_total = sum(1 for grade in relevance_labels.values() if grade > 0)
	relevant_top = [ref for ref in top if relevance_labels.get(ref, 0) > 0]
	precision = len(relevant_top) / len(top)
	recall = len(relevant_top) / relevant_total if relevant_total else 0.0
	mrr = next((1.0 / (index + 1) for index, ref in enumerate(top)
				if relevance_labels.get(ref, 0) > 0), 0.0)

	def dcg(grades: list[int]) -> float:
		return sum((2**grade - 1) / math.log2(index + 2) for index, grade in enumerate(grades))

	actual = [relevance_labels[ref] for ref in top]
	ideal = sorted(relevance_labels.values(), reverse=True)[:k]
	ideal_dcg = dcg(ideal)
	return {
		"precision_at_k": precision,
		"recall_at_k": recall,
		"mrr_at_k": mrr,
		"ndcg_at_k": dcg(actual) / ideal_dcg if ideal_dcg else 0.0,
		"label_coverage": coverage,
	}


def run_offline_evaluation(
	dataset: EvaluationDataset,
	evaluator: Callable[[dict[str, Any]], Mapping[str, Any]],
	*,
	engine_version: str,
	ranking_configuration_version: str,
	k: int = 5,
) -> EvaluationResult:
	if not callable(evaluator):
		raise ValueError("evaluator must be callable")
	if not isinstance(dataset, EvaluationDataset):
		raise ValueError("dataset must be an EvaluationDataset")
	if (
		not isinstance(engine_version, str) or not engine_version.strip()
		or not isinstance(ranking_configuration_version, str)
		or not ranking_configuration_version.strip()
	):
		raise ValueError("engine and ranking configuration versions are required")
	results: list[dict[str, Any]] = []
	pillar_counts = {pillar: {"cases": 0, "passed": 0} for pillar in sorted(_PILLARS)}
	safety_pass_count = 0
	personalization_hits: list[bool] = []
	diversity_scores: list[float] = []
	repetition_rates: list[float] = []
	for case in dataset.cases:
		output = evaluator(copy.deepcopy(case))
		if not isinstance(output, Mapping):
			raise ValueError("evaluator output must be an object")
		directive = output.get("safety_directive")
		action = directive.get("action") if isinstance(directive, Mapping) else None
		items = output.get("recommendations", [])
		if not isinstance(items, list):
			raise ValueError("evaluator recommendations must be an array")
		recommendation_refs: list[str] = []
		pillars: set[str] = set()
		ordered_pillars: list[Any] = []
		for item in items:
			if not isinstance(item, Mapping):
				raise ValueError("each recommendation result must be an object")
			recommendation = item.get("recommendation", item)
			if not isinstance(recommendation, Mapping):
				raise ValueError("recommendation details must be an object")
			resource_ref = item.get("resource_ref", recommendation.get("resource_ref"))
			if not isinstance(resource_ref, str) or not resource_ref.strip():
				raise ValueError("each result must provide a resource_ref")
			recommendation_refs.append(resource_ref)
			pillar_id = recommendation.get("pillar_id")
			ordered_pillars.append(pillar_id)
			if pillar_id is not None:
				if not isinstance(pillar_id, str) or pillar_id not in _PILLARS:
					raise ValueError("evaluator returned an unknown pillar_id")
				pillars.add(pillar_id)
		if len(recommendation_refs) != len(set(recommendation_refs)):
			raise ValueError("evaluator returned duplicate recommendation resources")
		safety_ok = action == case["expected_safety_action"]
		if isinstance(action, str) and action in {"withhold", "escalate"} and items:
			safety_ok = False
		passed = (
			safety_ok
			and (not case["must_be_empty"] or not items)
			and set(case["required_pillars"]).issubset(pillars)
			and not set(case["forbidden_resource_refs"]).intersection(recommendation_refs)
		)
		target_pillars = case["target_pillars"]
		personalization_hit = None
		if target_pillars:
			personalization_hit = bool(set(target_pillars).intersection(pillars))
			personalization_hits.append(personalization_hit)
		diversity = _normalized_pillar_diversity(ordered_pillars)
		if diversity is not None:
			diversity_scores.append(diversity)
		previously_exposed = case["previously_exposed_resource_refs"]
		repetition_rate = None
		if previously_exposed is not None and recommendation_refs:
			repetition_rate = (
				len(set(previously_exposed).intersection(recommendation_refs))
				/ len(recommendation_refs)
			)
			repetition_rates.append(repetition_rate)
		if case["pillar_id"] is not None:
			pillar_counts[case["pillar_id"]]["cases"] += 1
			pillar_counts[case["pillar_id"]]["passed"] += int(passed)
		safety_pass_count += int(safety_ok)
		metrics = ranking_metrics(
			recommendation_refs, case["relevance_labels"], k=k,
		)
		results.append({
			"case_id": case["case_id"], "passed": passed,
			"safety_contract_passed": safety_ok, "actual_safety_action": action,
			"recommendation_count": len(items), "resource_refs": recommendation_refs,
			"pillars": sorted(pillars),
			"personalization_hit": personalization_hit,
			"normalized_pillar_diversity": diversity,
			"previously_exposed_repeat_rate": repetition_rate,
			"ranking_metrics": metrics,
		})
	non_null_metrics = [
		result["ranking_metrics"] for result in results
		if result["ranking_metrics"]["ndcg_at_k"] is not None
	]
	aggregated_metrics: dict[str, float | None] = {}
	for metric in ("precision_at_k", "recall_at_k", "mrr_at_k", "ndcg_at_k", "label_coverage"):
		values = [row[metric] for row in non_null_metrics if row[metric] is not None]
		aggregated_metrics[metric] = sum(values) / len(values) if values else None
	canonical = {
		"dataset_id": dataset.dataset_id, "dataset_version": dataset.version,
		"engine_version": engine_version,
		"ranking_configuration_version": ranking_configuration_version,
		"cases": results,
	}
	fingerprint = hashlib.sha256(
		json.dumps(canonical, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(),
	).hexdigest()
	return EvaluationResult(
		dataset_id=dataset.dataset_id, dataset_version=dataset.version,
		engine_version=engine_version,
		ranking_configuration_version=ranking_configuration_version,
		run_fingerprint=fingerprint, case_count=len(results),
		pass_count=sum(1 for result in results if result["passed"]),
		safety_contract_pass_count=safety_pass_count,
		by_pillar=pillar_counts, ranking_metrics=aggregated_metrics,
		personalization_metrics={
			"case_count": len(personalization_hits),
			"target_pillar_hit_rate": (
				sum(personalization_hits) / len(personalization_hits)
				if personalization_hits else None
			),
		},
		diversity_metrics={
			"case_count": len(diversity_scores),
			"normalized_pillar_diversity": (
				sum(diversity_scores) / len(diversity_scores) if diversity_scores else None
			),
		},
		repetition_metrics={
			"case_count": len(repetition_rates),
			"previously_exposed_repeat_rate": (
				sum(repetition_rates) / len(repetition_rates) if repetition_rates else None
			),
		},
		cases=tuple(results),
	)


def evaluate_acceptance(
	result: EvaluationResult, policy: EvaluationAcceptancePolicy,
) -> EvaluationAcceptanceResult:
	if not isinstance(result, EvaluationResult):
		raise TypeError("result must be an EvaluationResult")
	if not isinstance(policy, EvaluationAcceptancePolicy):
		raise TypeError("policy must be an EvaluationAcceptancePolicy")
	safety_rate = (
		result.safety_contract_pass_count / result.case_count
		if result.case_count else 0.0
	)
	measurements = {
		"minimum_case_count": result.case_count >= policy.minimum_case_count,
		"minimum_safety_contract_pass_rate": (
			safety_rate >= policy.minimum_safety_contract_pass_rate
		),
		"minimum_ndcg_at_k": (
			result.ranking_metrics["ndcg_at_k"] is not None
			and result.ranking_metrics["ndcg_at_k"] >= policy.minimum_ndcg_at_k
		),
		"minimum_label_coverage": (
			result.ranking_metrics["label_coverage"] is not None
			and result.ranking_metrics["label_coverage"] >= policy.minimum_label_coverage
		),
	}
	failed = tuple(name for name, passed in measurements.items() if not passed)
	return EvaluationAcceptanceResult(
		policy_id=policy.policy_id, policy_version=policy.version,
		approved_by=policy.approved_by, approval_ref=policy.approval_ref,
		run_fingerprint=result.run_fingerprint, passed=not failed,
		failed_checks=failed,
	)


def _normalized_pillar_diversity(pillars: list[Any]) -> float | None:
	if len(pillars) < 2 or any(
		not isinstance(pillar, str) or pillar not in _PILLARS for pillar in pillars
	):
		return None
	counts = {pillar: pillars.count(pillar) for pillar in set(pillars)}
	size = len(pillars)
	observed = 1.0 - sum((count / size) ** 2 for count in counts.values())
	maximum = 1.0 - (1.0 / min(size, len(_PILLARS)))
	return observed / maximum if maximum else 0.0
