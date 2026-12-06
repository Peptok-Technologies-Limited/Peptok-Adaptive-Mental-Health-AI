from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import datetime
from pathlib import Path
from typing import Any

from ..evaluation.identity import candidate_identity_digest


@dataclass(frozen=True)
class ModelAcceptancePolicy:
	"""Approved target-hardware, cost and task-quality limits for model selection."""

	approval_status: str = "pending"
	decision_owner: str | None = None
	decision_reference: str | None = None
	approved_at: str | None = None
	target_gpu: str | None = None
	evaluation_dataset_id: str | None = None
	evaluation_dataset_version: str | None = None
	evaluation_dataset_sha256: str | None = None
	minimum_training_tokens_per_second: float | None = None
	maximum_training_gpu_memory_bytes: int | None = None
	minimum_inference_tokens_per_second: float | None = None
	maximum_inference_gpu_memory_bytes: int | None = None
	maximum_training_cost_usd: float | None = None
	maximum_inference_forward_cost_per_million_tokens_usd: float | None = None
	minimum_quality_success_rate: float | None = None

	def __post_init__(self) -> None:
		if not isinstance(self.approval_status, str) or self.approval_status not in {
			"pending", "approved",
		}:
			raise ValueError("approval_status must be pending or approved")
		for name in (
			"decision_owner",
			"decision_reference",
			"target_gpu",
			"evaluation_dataset_id",
			"evaluation_dataset_version",
		):
			value = getattr(self, name)
			if value is not None and (not isinstance(value, str) or not value.strip()):
				raise ValueError(f"{name} must be a non-empty string when set")
		if self.approved_at is not None:
			if not isinstance(self.approved_at, str):
				raise ValueError("approved_at must be an ISO 8601 timestamp")
			try:
				timestamp = datetime.fromisoformat(self.approved_at.replace("Z", "+00:00"))
			except ValueError as exc:
				raise ValueError("approved_at must be an ISO 8601 timestamp") from exc
			if timestamp.tzinfo is None:
				raise ValueError("approved_at must include a timezone")
		if self.evaluation_dataset_sha256 is not None and not re.fullmatch(
			r"[0-9a-f]{64}", self.evaluation_dataset_sha256
		):
			raise ValueError("evaluation_dataset_sha256 must be a lowercase SHA-256 digest")
		for name in (
			"minimum_training_tokens_per_second",
			"minimum_inference_tokens_per_second",
			"maximum_training_cost_usd",
			"maximum_inference_forward_cost_per_million_tokens_usd",
			"minimum_quality_success_rate",
		):
			value = getattr(self, name)
			if value is not None and (
				isinstance(value, bool)
				or not isinstance(value, (int, float))
				or not math.isfinite(value)
			):
				raise ValueError(f"{name} must be a finite number")
		for name in (
			"minimum_training_tokens_per_second",
			"minimum_inference_tokens_per_second",
			"maximum_training_cost_usd",
			"maximum_inference_forward_cost_per_million_tokens_usd",
		):
			value = getattr(self, name)
			if value is not None and value <= 0:
				raise ValueError(f"{name} must be positive")
		for name in (
			"maximum_training_gpu_memory_bytes",
			"maximum_inference_gpu_memory_bytes",
		):
			value = getattr(self, name)
			if value is not None and (
				isinstance(value, bool) or not isinstance(value, int) or value < 1
			):
				raise ValueError(f"{name} must be a positive integer")
		if self.minimum_quality_success_rate is not None and not (
			0 <= self.minimum_quality_success_rate <= 1
		):
			raise ValueError("minimum_quality_success_rate must be in [0, 1]")

	@property
	def missing_requirements(self) -> tuple[str, ...]:
		missing = [
			field.name for field in fields(self)
			if field.name != "approval_status" and getattr(self, field.name) is None
		]
		if self.approval_status != "approved":
			missing.insert(0, "approval_status")
		return tuple(missing)

	@property
	def approved(self) -> bool:
		return self.approval_status == "approved" and not self.missing_requirements

	@classmethod
	def from_json(cls, path: str | Path) -> ModelAcceptancePolicy:
		data = json.loads(Path(path).read_text(encoding="utf-8"))
		if not isinstance(data, dict):
			raise ValueError("Acceptance policy must be a JSON object")
		return cls(**data)


def build_qualification_report(
	benchmark_report: Mapping[str, Any],
	evaluation_runs: Mapping[str, Mapping[str, Any]],
	policy: ModelAcceptancePolicy | None,
	*,
	candidate_identity: Mapping[str, Any] | None = None,
	candidate_run_id: str | None = None,
) -> dict[str, Any]:
	"""Apply one approved policy and dataset identity consistently across profiles."""
	profiles = benchmark_report.get("profiles")
	if not isinstance(profiles, Mapping) or not profiles:
		raise ValueError("Benchmark report must contain one or more profiles")
	if not isinstance(evaluation_runs, Mapping):
		raise ValueError("evaluation_runs must be a mapping")
	if any(not isinstance(run, Mapping) for run in evaluation_runs.values()):
		raise TypeError("Each evaluation run must be a mapping")
	if any(not isinstance(profile, Mapping) for profile in profiles.values()):
		raise ValueError("Each benchmark profile must be an object")
	if policy is None:
		policy = ModelAcceptancePolicy()
	candidate_identity_sha256 = None
	candidate_dataset_mismatch = False
	candidate_model_mismatch = False
	if candidate_identity is not None:
		candidate_identity_sha256 = candidate_identity_digest(candidate_identity)
		if not isinstance(candidate_run_id, str) or not re.fullmatch(
			r"[0-9a-f]{64}", candidate_run_id,
		):
			raise ValueError("candidate_run_id must be a lowercase SHA-256 digest")
		expected_candidate_dataset = (
			candidate_identity["dataset_id"],
			candidate_identity["dataset_version"],
			candidate_identity["dataset_sha256"],
		)
		candidate_dataset_mismatch = any(
			(
				run.get("dataset_id"),
				run.get("dataset_version"),
				run.get("dataset_sha256"),
			) != expected_candidate_dataset
			for run in evaluation_runs.values()
		)
		candidate_model_mismatch = any(
			run.get("checkpoint_sha256") != candidate_identity["checkpoint_sha256"]
			or run.get("generation_config_sha256")
			!= candidate_identity["generation_config_sha256"]
			or run.get("evaluator_version") != candidate_identity["evaluator_version"]
			or run.get("inference_run_id", run.get("candidate_run_id")) != candidate_run_id
			for run in evaluation_runs.values()
		)
	conditions = benchmark_report.get("comparison_conditions", {})
	if not isinstance(conditions, Mapping):
		raise ValueError("comparison_conditions must be an object")
	is_synthetic = conditions.get("synthetic_data") is True
	shared_datasets = {
		(
			run.get("dataset_id"),
			run.get("dataset_version"),
			run.get("dataset_sha256"),
		)
		for run in evaluation_runs.values()
	}
	dataset_mismatch = len(shared_datasets) > 1
	results: dict[str, Any] = {}
	for name, profile in profiles.items():
		evaluation = evaluation_runs.get(name)
		reasons = list(_qualification_reasons(profile, evaluation, policy))
		if is_synthetic:
			reasons.append(
				"synthetic benchmark data cannot qualify a target training profile"
			)
		if dataset_mismatch:
			reasons.append("candidate evaluation runs do not use the same dataset identity")
		if candidate_dataset_mismatch:
			reasons.append("task-quality evaluation dataset does not match candidate identity")
		if candidate_model_mismatch:
			reasons.append("task-quality evaluation model or evaluator does not match candidate identity")
		results[name] = {
			"qualified": not reasons,
			"reasons": reasons,
		}
	report = {
		"policy_approved": policy.approved,
		"missing_policy_requirements": list(policy.missing_requirements),
		"evaluation_dataset_consistent": not dataset_mismatch,
		"profiles": results,
		"qualification_status": (
			"qualified"
			if policy.approved and results and all(item["qualified"] for item in results.values())
			else "unqualified"
		),
	}
	if candidate_identity is not None:
		report["candidate_identity"] = dict(candidate_identity)
		report["candidate_identity_sha256"] = candidate_identity_sha256
		report["candidate_run_id"] = candidate_run_id
		report["technical_gate_passed"] = report["qualification_status"] == "qualified"
		report["release_approved"] = False
		report["clinical_safety_certified"] = False
	return report


def _qualification_reasons(
	profile: Mapping[str, Any],
	evaluation: Mapping[str, Any] | None,
	policy: ModelAcceptancePolicy,
) -> tuple[str, ...]:
	reasons: list[str] = []
	if policy.missing_requirements:
		reasons.append(
			"acceptance policy is incomplete: " + ", ".join(policy.missing_requirements)
		)
	training = profile.get("training", {})
	inference = profile.get("inference", {})
	cost = profile.get("cost", {})
	if not all(isinstance(item, Mapping) for item in (training, inference, cost)):
		raise ValueError("Benchmark profile must contain training, inference and cost objects")
	hardware = training.get("hardware", {})
	inference_hardware = inference.get("hardware", {})
	training_metrics = training.get("hardened", {})
	if not all(
		isinstance(item, Mapping)
		for item in (hardware, inference_hardware, training_metrics)
	):
		raise ValueError("Benchmark profile has invalid hardware or training metrics")
	if hardware.get("gpu") != policy.target_gpu:
		reasons.append("training benchmark GPU does not match the approved target GPU")
	if inference_hardware.get("gpu") != policy.target_gpu:
		reasons.append("inference benchmark GPU does not match the approved target GPU")
	if hardware.get("source_revision") is None:
		reasons.append("source revision is missing from benchmark metadata")
	if hardware.get("source_worktree_dirty") is not False:
		reasons.append("benchmark source worktree is not verified clean")
	if hardware.get("gpu_driver_version") is None:
		reasons.append("GPU driver version is missing from benchmark metadata")
	for key in (
		"source_revision",
		"pytorch",
		"python",
		"cuda_version",
		"gpu_driver_version",
	):
		if hardware.get(key) != inference_hardware.get(key):
			reasons.append(f"training and inference benchmark {key} metadata differs")
	if training_metrics.get("tokens_per_second") is None:
		reasons.append("training throughput measurement is missing")
	elif policy.minimum_training_tokens_per_second is not None and (
		training_metrics["tokens_per_second"] < policy.minimum_training_tokens_per_second
	):
		reasons.append("training throughput is below the approved minimum")
	training_memory = training_metrics.get("peak_gpu_memory_bytes")
	if training_memory is None:
		reasons.append("training GPU memory measurement is missing")
	elif (
		policy.maximum_training_gpu_memory_bytes is not None
		and training_memory > policy.maximum_training_gpu_memory_bytes
	):
		reasons.append("training GPU memory exceeds the approved maximum")
	inference_rate = inference.get("tokens_per_second")
	if inference_rate is None:
		reasons.append("inference throughput measurement is missing")
	elif policy.minimum_inference_tokens_per_second is not None and (
		inference_rate < policy.minimum_inference_tokens_per_second
	):
		reasons.append("inference throughput is below the approved minimum")
	inference_memory = inference.get("peak_gpu_memory_bytes")
	if inference_memory is None:
		reasons.append("inference GPU memory measurement is missing")
	elif (
		policy.maximum_inference_gpu_memory_bytes is not None
		and inference_memory > policy.maximum_inference_gpu_memory_bytes
	):
		reasons.append("inference GPU memory exceeds the approved maximum")
	training_cost = cost.get("estimated_training_cost_usd")
	if training_cost is None:
		reasons.append("training cost estimate is missing")
	elif policy.maximum_training_cost_usd is not None and (
		training_cost > policy.maximum_training_cost_usd
	):
		reasons.append("training cost exceeds the approved maximum")
	inference_cost = cost.get("estimated_inference_forward_cost_per_million_tokens_usd")
	if inference_cost is None:
		reasons.append("inference forward cost estimate is missing")
	elif policy.maximum_inference_forward_cost_per_million_tokens_usd is not None and (
		inference_cost > policy.maximum_inference_forward_cost_per_million_tokens_usd
	):
		reasons.append("inference forward cost exceeds the approved maximum")
	if evaluation is None:
		reasons.append("task-quality evaluation evidence is missing")
	else:
		expected = (
			policy.evaluation_dataset_id,
			policy.evaluation_dataset_version,
			policy.evaluation_dataset_sha256,
		)
		actual = (
			evaluation.get("dataset_id"),
			evaluation.get("dataset_version"),
			evaluation.get("dataset_sha256"),
		)
		if actual != expected:
			reasons.append("task-quality evaluation dataset does not match the approved identity")
		if evaluation.get("passed") is not True:
			reasons.append("task-quality evaluation did not pass")
		success_rate = evaluation.get("success_rate")
		if success_rate is None:
			reasons.append("task-quality success rate is missing")
		elif (
			policy.minimum_quality_success_rate is not None
			and success_rate < policy.minimum_quality_success_rate
		):
			reasons.append("task-quality success rate is below the approved minimum")
	return tuple(reasons)


__all__ = ["ModelAcceptancePolicy", "build_qualification_report"]
