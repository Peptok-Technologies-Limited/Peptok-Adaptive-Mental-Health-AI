from __future__ import annotations

import hashlib
import json
import math
import os
import statistics
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .engine import GenerationOptions, GenerationResult


@dataclass(frozen=True)
class EvaluationCase:
	case_id: str
	prompt: str
	max_new_tokens: int = 32
	options: dict[str, Any] = field(default_factory=dict)
	required_substrings: tuple[str, ...] = ()
	expect_early_stop: bool | None = None
	repeat_count: int = 1
	require_deterministic: bool = False

	def __post_init__(self) -> None:
		if not self.case_id or not isinstance(self.prompt, str):
			raise ValueError("Evaluation cases require an id and string prompt")
		if self.max_new_tokens < 0 or self.repeat_count < 1:
			raise ValueError("Token limit must be non-negative and repeat_count positive")
		if self.require_deterministic and self.repeat_count < 2:
			raise ValueError("Determinism checks require at least two repetitions")


@dataclass(frozen=True)
class EvaluationDataset:
	dataset_id: str
	version: str
	description: str
	provenance: str
	license: str
	created_at: str
	purpose: str
	quality_status: str
	approval_status: str
	training_overlap_checked: bool
	cases: tuple[EvaluationCase, ...]

	def __post_init__(self) -> None:
		required = (self.dataset_id, self.version, self.description, self.provenance,
					self.license, self.created_at, self.purpose)
		if not all(required):
			raise ValueError("Evaluation dataset governance metadata is incomplete")
		try:
			datetime.fromisoformat(self.created_at.replace("Z", "+00:00"))
		except ValueError as exc:
			raise ValueError("Evaluation dataset created_at must be ISO 8601") from exc
		if self.quality_status != "passed" or self.approval_status != "approved":
			raise ValueError("Evaluation dataset must pass quality and approval checks")
		if not self.training_overlap_checked:
			raise ValueError("Evaluation dataset must be checked for training overlap")
		if not self.cases or len({case.case_id for case in self.cases}) != len(self.cases):
			raise ValueError("Evaluation dataset requires unique, non-empty cases")

	@classmethod
	def load(cls, path: str | Path) -> "EvaluationDataset":
		raw = Path(path).read_bytes()
		try:
			data = json.loads(raw)
			if not isinstance(data, dict):
				raise TypeError("dataset root must be an object")
			cases = tuple(EvaluationCase(
				case_id=item["case_id"],
				prompt=item["prompt"],
				max_new_tokens=item.get("max_new_tokens", 32),
				options=item.get("options", {}),
				required_substrings=tuple(item.get("required_substrings", ())),
				expect_early_stop=item.get("expect_early_stop"),
				repeat_count=item.get("repeat_count", 1),
				require_deterministic=item.get("require_deterministic", False),
			) for item in data.pop("cases"))
			return cls(**data, cases=cases)
		except (AttributeError, KeyError, TypeError, json.JSONDecodeError) as exc:
			raise ValueError(f"Invalid evaluation dataset: {type(exc).__name__}") from exc

	def digest(self, path: str | Path | None = None) -> str:
		if path is not None:
			return hashlib.sha256(Path(path).read_bytes()).hexdigest()
		encoded = json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode()
		return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class EvaluationRun:
	run_id: str
	dataset_id: str
	dataset_version: str
	dataset_sha256: str
	model_id: str
	model_version: str
	software_version: str
	started_at: str
	finished_at: str
	cases_total: int
	cases_passed: int
	mean_latency_ms: float
	p95_latency_ms: float
	success_rate: float
	case_results: tuple[dict[str, Any], ...]

	@property
	def passed(self) -> bool:
		return self.cases_passed == self.cases_total

	def write(self, path: str | Path) -> None:
		target = Path(path)
		target.parent.mkdir(parents=True, exist_ok=True)
		if target.exists():
			raise FileExistsError(f"Evaluation run record already exists: {target}")
		fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
		try:
			with os.fdopen(fd, "w", encoding="utf-8") as stream:
				json.dump(asdict(self), stream, indent=2, allow_nan=False)
				stream.write("\n")
			os.replace(temporary, target)
		finally:
			if os.path.exists(temporary):
				os.unlink(temporary)


class EvaluationRunner:
	"""Runs governed, offline technical checks without retaining prompt/output text."""

	def run(self, dataset: EvaluationDataset, generator: Callable[..., GenerationResult], *,
			model_id: str, model_version: str, software_version: str) -> EvaluationRun:
		if not model_id or not model_version or not software_version:
			raise ValueError("Model and software versions are required for evaluation records")
		started_at = datetime.now(timezone.utc).isoformat()
		results: list[dict[str, Any]] = []
		latencies: list[float] = []
		for case in dataset.cases:
			case_started = time.perf_counter()
			failure: str | None = None
			outputs: list[GenerationResult] = []
			try:
				options = GenerationOptions(
					max_new_tokens=case.max_new_tokens,
					**{key: value for key, value in case.options.items()
					   if key != "max_new_tokens"},
				)
				if case.require_deterministic:
					options.greedy = True
				for _ in range(case.repeat_count):
					result = generator(case.prompt, options=options)
					if not isinstance(result, GenerationResult):
						raise TypeError("generator must return GenerationResult")
					outputs.append(result)
				for result in outputs:
					if len(result.generated_tokens) > case.max_new_tokens:
						raise ValueError("token_limit_exceeded")
					if any(text not in result.text for text in case.required_substrings):
						raise ValueError("required_output_check_failed")
					if case.expect_early_stop is not None and result.stopped_early != case.expect_early_stop:
						raise ValueError("termination_check_failed")
				if case.require_deterministic and len({tuple(item.generated_tokens) for item in outputs}) != 1:
					raise ValueError("determinism_check_failed")
			except Exception as exc:  # noqa: BLE001 - retain generator failures as individual evaluation results.
				failure = str(exc) if isinstance(exc, ValueError) and str(exc) in {
					"token_limit_exceeded", "required_output_check_failed",
					"termination_check_failed", "determinism_check_failed",
				} else type(exc).__name__
			elapsed_ms = (time.perf_counter() - case_started) * 1000
			latencies.append(elapsed_ms)
			results.append({
				"case_id": case.case_id,
				"passed": failure is None,
				"latency_ms": elapsed_ms,
				"output_tokens": len(outputs[0].generated_tokens) if outputs else 0,
				"error_category": failure,
			})
		finished_at = datetime.now(timezone.utc).isoformat()
		passed = sum(1 for result in results if result["passed"])
		return EvaluationRun(
			run_id=uuid.uuid4().hex,
			dataset_id=dataset.dataset_id,
			dataset_version=dataset.version,
			dataset_sha256=dataset.digest(),
			model_id=model_id,
			model_version=model_version,
			software_version=software_version,
			started_at=started_at,
			finished_at=finished_at,
			cases_total=len(results),
			cases_passed=passed,
			mean_latency_ms=statistics.fmean(latencies),
			p95_latency_ms=_percentile(latencies, 0.95),
			success_rate=passed / len(results),
			case_results=tuple(results),
		)


def _percentile(values: list[float], percentile: float) -> float:
	ordered = sorted(values)
	index = max(0, math.ceil(percentile * len(ordered)) - 1)
	return ordered[index]


@dataclass(frozen=True)
class RegressionThresholds:
	minimum_success_rate: float = 1.0
	max_latency_increase_ratio: float = 0.25

	def __post_init__(self) -> None:
		if not 0 <= self.minimum_success_rate <= 1:
			raise ValueError("minimum_success_rate must be in [0, 1]")
		if not math.isfinite(self.max_latency_increase_ratio) or self.max_latency_increase_ratio < 0:
			raise ValueError("max_latency_increase_ratio must be non-negative")


@dataclass(frozen=True)
class RegressionDecision:
	passed: bool
	reasons: tuple[str, ...]


class RegressionGate:
	def __init__(self, thresholds: RegressionThresholds | None = None):
		self.thresholds = thresholds or RegressionThresholds()

	def compare(self, candidate: EvaluationRun, baseline: EvaluationRun) -> RegressionDecision:
		reasons = []
		if candidate.success_rate < self.thresholds.minimum_success_rate:
			reasons.append("candidate success rate is below the configured minimum")
		if baseline.p95_latency_ms > 0 and candidate.p95_latency_ms > (
			baseline.p95_latency_ms * (1 + self.thresholds.max_latency_increase_ratio)
		):
			reasons.append("candidate p95 latency regression exceeds the configured maximum")
		if (candidate.dataset_id, candidate.dataset_version) != (
			baseline.dataset_id, baseline.dataset_version
		):
			reasons.append("candidate and baseline use different evaluation datasets")
		return RegressionDecision(not reasons, tuple(reasons))


__all__ = [
	"EvaluationCase", "EvaluationDataset", "EvaluationRun", "EvaluationRunner",
	"RegressionDecision", "RegressionGate", "RegressionThresholds",
]
