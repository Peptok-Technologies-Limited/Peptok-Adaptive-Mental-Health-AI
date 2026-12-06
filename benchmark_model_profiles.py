from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from pamha_core.configs import ModelConfig, ModelSizePolicy, TrainingConfig
from pamha_core.training import (
	ModelAcceptancePolicy,
	benchmark_model_profiles,
	build_qualification_report,
)

_EVALUATION_FIELDS = (
	"dataset_id",
	"dataset_version",
	"dataset_sha256",
	"passed",
	"success_rate",
	"cases_total",
	"cases_passed",
	"model_id",
	"model_version",
	"software_version",
)


def _read_model_config(path: Path) -> tuple[ModelConfig, ModelSizePolicy]:
	data: Any = json.loads(path.read_text(encoding="utf-8"))
	if not isinstance(data, dict):
		raise ValueError(f"Configuration must be a JSON object: {path}")
	if "model" in data:
		training_config = TrainingConfig.from_json(path)
		training_config.validate_model_parameter_count()
		return training_config.model, training_config.model_size_policy
	model_config = ModelConfig(**data)
	policy = ModelSizePolicy()
	policy.validate(model_config.trainable_parameter_count)
	return model_config, policy


def _read_evaluation_run(value: str) -> tuple[str, dict[str, Any]]:
	name, separator, path_text = value.partition("=")
	if not separator or not name or not path_text:
		raise ValueError("Evaluation runs must use PROFILE_NAME=JSON_PATH")
	raw = json.loads(Path(path_text).read_text(encoding="utf-8"))
	if not isinstance(raw, dict):
		raise ValueError(f"Evaluation run must be a JSON object: {path_text}")
	return name, {field: raw.get(field) for field in _EVALUATION_FIELDS}


def main() -> None:
	parser = argparse.ArgumentParser(
		description="Compare named model profiles with synthetic training and inference benchmarks",
	)
	parser.add_argument(
		"--config",
		type=Path,
		action="append",
		required=True,
		help="Training or model JSON configuration; repeat for each candidate profile",
	)
	parser.add_argument("--device", choices=("cpu", "cuda", "auto"), default="cuda")
	parser.add_argument("--batch-size", type=int, default=1)
	parser.add_argument("--accumulation", type=int, default=1)
	parser.add_argument("--sequence-length", type=int)
	parser.add_argument("--warmup-steps", type=int, default=3)
	parser.add_argument("--steps", type=int, default=10)
	parser.add_argument("--repeats", type=int, default=3)
	parser.add_argument("--dataloader-workers", type=int, default=0)
	parser.add_argument("--activation-checkpointing", action="store_true")
	parser.add_argument("--precision", choices=("fp32", "fp16", "bf16"), default="bf16")
	parser.add_argument("--seed", type=int, default=42)
	parser.add_argument("--training-tokens", type=int)
	parser.add_argument("--accelerator-hourly-cost-usd", type=float)
	parser.add_argument(
		"--evaluation-run",
		action="append",
		default=[],
		metavar="PROFILE=JSON",
		help="Task-quality EvaluationRun JSON; repeat once for each profile",
	)
	parser.add_argument("--acceptance-policy", type=Path)
	parser.add_argument("--output", type=Path)
	args = parser.parse_args()

	profiles: dict[str, ModelConfig] = {}
	profile_configs: dict[str, dict[str, Any]] = {}
	for path in args.config:
		name = path.stem
		if name in profiles:
			parser.error(f"Profile names must be unique; duplicate: {name}")
		try:
			model_config, size_policy = _read_model_config(path)
		except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
			parser.error(f"Invalid config {path}: {exc}")
		profiles[name] = model_config
		profile_configs[name] = {
			"file": path.name,
			"sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
			"model_size_policy": asdict(size_policy),
		}

	try:
		evaluation_runs: dict[str, dict[str, Any]] = {}
		for item in args.evaluation_run:
			name, evaluation = _read_evaluation_run(item)
			if name in evaluation_runs:
				parser.error(f"Duplicate evaluation run for profile: {name}")
			evaluation_runs[name] = evaluation
	except (OSError, ValueError, json.JSONDecodeError) as exc:
		parser.error(str(exc))
	unknown_evaluations = set(evaluation_runs) - set(profiles)
	if unknown_evaluations:
		parser.error(
			"Evaluation runs refer to unknown profiles: "
			+ ", ".join(sorted(unknown_evaluations))
		)
	try:
		policy = (
			ModelAcceptancePolicy.from_json(args.acceptance_policy)
			if args.acceptance_policy else None
		)
	except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
		parser.error(f"Invalid acceptance policy: {exc}")

	report = benchmark_model_profiles(
		profiles,
		device=args.device,
		batch_size=args.batch_size,
		accumulation=args.accumulation,
		warmup_steps=args.warmup_steps,
		steps=args.steps,
		repeats=args.repeats,
		dataloader_workers=args.dataloader_workers,
		activation_checkpointing=args.activation_checkpointing,
		precision=args.precision,
		sequence_length=args.sequence_length,
		seed=args.seed,
		training_tokens=args.training_tokens,
		accelerator_hourly_cost_usd=args.accelerator_hourly_cost_usd,
	)
	for name, metadata in profile_configs.items():
		report["profiles"][name]["configuration_source"] = metadata
	report["qualification"] = build_qualification_report(
		report, evaluation_runs, policy,
	)
	report["qualification_status"] = report["qualification"]["qualification_status"]
	serialized = json.dumps(report, indent=2, allow_nan=False) + "\n"
	if args.output is None:
		print(serialized, end="")
	else:
		args.output.parent.mkdir(parents=True, exist_ok=True)
		with args.output.open("x", encoding="utf-8") as output:
			output.write(serialized)


if __name__ == "__main__":
	main()
