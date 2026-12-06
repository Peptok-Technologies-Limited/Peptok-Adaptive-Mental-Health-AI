from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import random
import statistics
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any, Mapping

import torch

from ..configs import ModelConfig, TrainingConfig
from ..model import PAMHACore
from .precision import create_grad_scaler, precision_settings


def _runtime_metadata(device: torch.device) -> dict[str, Any]:
	revision = os.environ.get("PAMHA_SOURCE_REVISION")
	worktree_dirty: bool | None = None
	repository = Path(__file__).resolve().parents[3]
	try:
		if revision is None:
			revision_result = subprocess.run(
				["git", "rev-parse", "--verify", "HEAD"],
				cwd=repository,
				capture_output=True,
				check=False,
				text=True,
			)
			if revision_result.returncode == 0:
				revision = revision_result.stdout.strip() or None
		status_result = subprocess.run(
			["git", "status", "--porcelain"],
			cwd=repository,
			capture_output=True,
			check=False,
			text=True,
		)
		if status_result.returncode == 0:
			worktree_dirty = bool(status_result.stdout.strip())
	except OSError:
		revision = None
	metadata: dict[str, Any] = {
		"platform": platform.platform(),
		"processor": platform.processor(),
		"cpu_count": os.cpu_count(),
		"python": sys.version.split()[0],
		"pytorch": str(torch.__version__),
		"cuda_available": torch.cuda.is_available(),
		"cuda_version": torch.version.cuda,
		"cudnn_version": torch.backends.cudnn.version(),
		"device": str(device),
		"gpu": None,
		"gpu_total_memory_bytes": None,
		"gpu_compute_capability": None,
		"gpu_driver_version": None,
		"source_revision": revision,
		"source_worktree_dirty": worktree_dirty,
	}
	if device.type == "cuda":
		properties = torch.cuda.get_device_properties(device)
		metadata.update({
			"gpu": properties.name,
			"gpu_total_memory_bytes": properties.total_memory,
			"gpu_compute_capability": f"{properties.major}.{properties.minor}",
		})
		try:
			driver_result = subprocess.run(
				["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
				capture_output=True,
				check=False,
				text=True,
				timeout=5,
			)
			driver_lines = driver_result.stdout.splitlines()
			if driver_result.returncode == 0 and driver_lines:
				metadata["gpu_driver_version"] = driver_lines[0].strip()
		except (FileNotFoundError, subprocess.TimeoutExpired):
			pass
	return metadata


def _model_config_sha256(model_config: ModelConfig) -> str:
	encoded = json.dumps(model_config.__dict__, sort_keys=True, separators=(",", ":")).encode()
	return hashlib.sha256(encoded).hexdigest()


def _precision_training_step(
	model: torch.nn.Module,
	optimizer: torch.optim.Optimizer,
	scaler: Any,
	inputs: torch.Tensor,
	targets: torch.Tensor,
	*,
	device_type: str,
	dtype: torch.dtype,
	autocast_enabled: bool,
) -> None:
	optimizer.zero_grad(set_to_none=True)
	with torch.autocast(device_type, dtype=dtype, enabled=autocast_enabled):
		_, loss = model(inputs, targets)
	if loss is None:
		raise RuntimeError("Model did not return loss for benchmark targets")
	scaler.scale(loss).backward()
	scaler.step(optimizer)
	scaler.update()


def _inference_forward(
	model: torch.nn.Module,
	tokens: torch.Tensor,
	*,
	device_type: str,
	dtype: torch.dtype,
	autocast_enabled: bool,
) -> None:
	with torch.inference_mode(), torch.autocast(
		device_type=device_type,
		dtype=dtype,
		enabled=autocast_enabled,
	):
		logits, _ = model(tokens)
	del logits


def benchmark_precisions(model_config: ModelConfig, batch_size: int = 4,
						 warmup_steps: int = 3, steps: int = 10) -> list[dict[str, float | int | str]]:
	if not torch.cuda.is_available():
		raise RuntimeError("Precision benchmarking requires a CUDA device")
	if min(batch_size, steps) < 1 or warmup_steps < 0:
		raise ValueError("batch_size and steps must be positive; warmup_steps cannot be negative")
	device = torch.device("cuda")
	initial_model = PAMHACore(model_config)
	initial_state = {key: value.detach().clone() for key, value in initial_model.state_dict().items()}
	inputs = torch.randint(0, model_config.vocab_size,
						   (batch_size, model_config.context_length), device=device)
	targets = torch.randint(0, model_config.vocab_size, inputs.shape, device=device)
	results: list[dict[str, float | int | str]] = []

	for precision in ("fp32", "fp16", "bf16"):
		try:
			dtype, autocast_enabled, scaler_enabled = precision_settings(precision, device)
		except ValueError as exc:
			results.append({"precision": precision, "status": f"skipped: {exc}"})
			continue
		model = PAMHACore(model_config).to(device)
		model.load_state_dict(initial_state)
		optimizer = torch.optim.AdamW(model.parameters(), lr=1e-4)
		scaler = create_grad_scaler(enabled=scaler_enabled)

		model.train()
		for _ in range(warmup_steps):
			_precision_training_step(
				model, optimizer, scaler, inputs, targets,
				device_type="cuda", dtype=dtype,
				autocast_enabled=autocast_enabled,
			)
		torch.cuda.synchronize(device)
		started = perf_counter()
		for _ in range(steps):
			_precision_training_step(
				model, optimizer, scaler, inputs, targets,
				device_type="cuda", dtype=dtype,
				autocast_enabled=autocast_enabled,
			)
		torch.cuda.synchronize(device)
		elapsed = perf_counter() - started
		results.append({"precision": precision, "status": "ok", "steps": steps,
						"seconds_per_step": elapsed / steps,
						"steps_per_second": steps / elapsed})
		del optimizer, model, scaler
		torch.cuda.empty_cache()
	return results


def benchmark_training_paths(
	model_config: ModelConfig,
	*,
	batch_size: int = 2,
	accumulation: int = 2,
	warmup_steps: int = 3,
	steps: int = 10,
	device: str = "auto",
	dataloader_workers: int = 0,
	activation_checkpointing: bool = False,
	seed: int = 42,
	repeats: int = 3,
	precision: str = "fp32",
) -> dict:
	"""Compare the prior synchronous loop with the resource-aware training path.

	This synthetic benchmark measures software-path overhead and throughput; it
	does not estimate production model quality or promise hardware performance.
	"""
	if min(batch_size, accumulation, steps, repeats) < 1 or warmup_steps < 0:
		raise ValueError(
			"batch_size, accumulation, steps and repeats must be positive; "
			"warmup_steps cannot be negative"
		)
	if dataloader_workers < 0:
		raise ValueError("dataloader_workers must be non-negative")
	if device not in {"auto", "cpu", "cuda"}:
		raise ValueError("device must be auto, cpu or cuda")
	if device == "cuda" and not torch.cuda.is_available():
		raise RuntimeError("CUDA was requested but is unavailable")
	if precision not in {"fp32", "fp16", "bf16"}:
		raise ValueError("precision must be fp32, fp16 or bf16")
	started_at = datetime.now(timezone.utc).isoformat()
	selected_device = torch.device(
		"cuda" if device == "cuda" or (device == "auto" and torch.cuda.is_available())
		else "cpu"
	)
	config = TrainingConfig(
		model=model_config,
		steps=warmup_steps + steps,
		batch_size=batch_size,
		accumulation=accumulation,
		dataloader_workers=dataloader_workers,
		activation_checkpointing=activation_checkpointing,
		precision=precision,
	)
	documents = [
		" ".join(str((document + position) % model_config.vocab_size)
				 for position in range(model_config.context_length * 4))
		for document in range(32)
	]

	class SyntheticTokenizer:
		def encode(self, text: str, add_bos: bool = True, add_eos: bool = True) -> list[int]:
			return [int(token) for token in text.split()]

	from .data import CausalLanguageDataset
	from .trainer import (
		_accumulate_gradients,
		_load_cpu_batch,
		_require_finite_gradients,
		_require_finite_loss,
		_train_cpu_gradients,
		_training_loader,
	)

	dataset = CausalLanguageDataset(
		documents, SyntheticTokenizer(), model_config.context_length,
	)
	effective_batch_size = batch_size * accumulation
	dtype, autocast_enabled, scaler_enabled = precision_settings(precision, selected_device)

	def measure(hardened: bool) -> dict:
		random.seed(seed)
		torch.manual_seed(seed)
		if selected_device.type == "cuda":
			torch.cuda.manual_seed_all(seed)
			torch.cuda.reset_peak_memory_stats(selected_device)
		model = PAMHACore(model_config).to(selected_device)
		model.activation_checkpointing = activation_checkpointing if hardened else False
		model.train()
		optimizer = torch.optim.AdamW(model.parameters(), lr=3e-4)
		scaler = create_grad_scaler(enabled=scaler_enabled)
		loader = (
			_training_loader(
				dataset,
				config,
				selected_device,
				start_step=0,
				total_steps=warmup_steps + steps,
				effective_batch_size=effective_batch_size,
			)
			if hardened else None
		)
		loader_iterator = iter(loader) if loader is not None else None
		step_durations = []
		for step in range(warmup_steps + steps):
			started = perf_counter()
			if hardened:
				if selected_device.type == "cpu" and loader_iterator is None:
					_train_cpu_gradients(
						model, optimizer, scaler, dataset, config, step + 1,
					)
				else:
					inputs_cpu, targets_cpu = _load_cpu_batch(
						dataset, config, selected_device, loader_iterator,
					)
					_accumulate_gradients(
						model,
						optimizer,
						scaler,
						inputs_cpu,
						targets_cpu,
						selected_device,
						dtype,
						autocast_enabled,
						batch_size,
						effective_batch_size,
						config.gradient_clip_norm,
						step + 1,
					)
			else:
				optimizer.zero_grad(set_to_none=True)
				for _ in range(accumulation):
					inputs, targets = dataset.batch(batch_size, selected_device)
					with torch.autocast(
						device_type=selected_device.type,
						dtype=dtype,
						enabled=autocast_enabled,
					):
						_, loss = model(inputs, targets)
					if loss is None:
						raise RuntimeError("Model did not return loss for benchmark targets")
					_require_finite_loss(loss, phase="benchmark", step=step + 1)
					scaler.scale(loss / accumulation).backward()
				scaler.unscale_(optimizer)
				_require_finite_gradients(model, step=step + 1)
				torch.nn.utils.clip_grad_norm_(
					model.parameters(), config.gradient_clip_norm,
				)
			scaler.step(optimizer)
			scaler.update()
			if selected_device.type == "cuda":
				torch.cuda.synchronize(selected_device)
			if step >= warmup_steps:
				step_durations.append(perf_counter() - started)
		elapsed = sum(step_durations)
		result = {
			"steps_per_second": steps / elapsed,
			"tokens_per_second": (
				steps * effective_batch_size * model_config.context_length / elapsed
			),
			"mean_step_seconds": elapsed / steps,
			"peak_gpu_memory_bytes": (
				torch.cuda.max_memory_allocated(selected_device)
				if selected_device.type == "cuda" else None
			),
			"peak_gpu_reserved_memory_bytes": (
				torch.cuda.max_memory_reserved(selected_device)
				if selected_device.type == "cuda" else None
			),
		}
		del optimizer, model, scaler, loader_iterator, loader
		if selected_device.type == "cuda":
			torch.cuda.empty_cache()
		return result

	runs: dict[str, list[dict]] = {"baseline": [], "hardened": []}
	for repeat in range(repeats):
		order = ("baseline", "hardened") if repeat % 2 == 0 else ("hardened", "baseline")
		for path in order:
			runs[path].append(measure(hardened=path == "hardened"))

	def summarize(results: list[dict]) -> dict:
		summary = {}
		for metric in results[0]:
			values = [result[metric] for result in results]
			if values[0] is None:
				summary[metric] = None
			else:
				summary[metric] = statistics.median(values)
				summary[f"{metric}_runs"] = values
		return summary

	baseline = summarize(runs["baseline"])
	hardened = summarize(runs["hardened"])
	baseline_rate = baseline["tokens_per_second"]
	hardened_rate = hardened["tokens_per_second"]
	throughput_change = (
		(hardened_rate / baseline_rate - 1) * 100 if baseline_rate else None
	)
	return {
		"schema_version": 1,
		"benchmark_type": "synthetic_training_path_comparison",
		"started_at": started_at,
		"finished_at": datetime.now(timezone.utc).isoformat(),
		"hardware": _runtime_metadata(selected_device),
		"model_config_sha256": _model_config_sha256(model_config),
		"configuration": {
			"trainable_parameters": model_config.trainable_parameter_count,
			"context_length": model_config.context_length,
			"microbatch_size": batch_size,
			"gradient_accumulation": accumulation,
			"effective_batch_size": effective_batch_size,
			"warmup_steps": warmup_steps,
			"measured_steps": steps,
			"dataloader_workers": dataloader_workers if dataloader_workers else 0,
			"activation_checkpointing": activation_checkpointing,
			"precision": precision,
			"repeats": repeats,
			"torch_cpu_threads": torch.get_num_threads(),
			"synthetic_data": True,
			"seed": seed,
		},
		"baseline": baseline,
		"hardened": hardened,
		"tokens_per_second_change_percent": throughput_change,
	}


def benchmark_inference_profile(
	model_config: ModelConfig,
	*,
	batch_size: int = 1,
	sequence_length: int | None = None,
	warmup_steps: int = 3,
	steps: int = 10,
	device: str = "auto",
	precision: str = "fp32",
	seed: int = 42,
) -> dict[str, Any]:
	"""Measure synthetic forward-pass throughput and peak device memory."""
	if batch_size < 1 or steps < 1 or warmup_steps < 0:
		raise ValueError("batch_size and steps must be positive; warmup_steps cannot be negative")
	if device not in {"auto", "cpu", "cuda"}:
		raise ValueError("device must be auto, cpu or cuda")
	if device == "cuda" and not torch.cuda.is_available():
		raise RuntimeError("CUDA was requested but is unavailable")
	if precision not in {"fp32", "fp16", "bf16"}:
		raise ValueError("precision must be fp32, fp16 or bf16")
	if sequence_length is None:
		sequence_length = model_config.context_length
	if sequence_length < 1 or sequence_length > model_config.context_length:
		raise ValueError("sequence_length must be within the configured context length")
	selected_device = torch.device(
		"cuda" if device == "cuda" or (device == "auto" and torch.cuda.is_available())
		else "cpu"
	)
	dtype, autocast_enabled, _ = precision_settings(precision, selected_device)
	random.seed(seed)
	torch.manual_seed(seed)
	if selected_device.type == "cuda":
		torch.cuda.manual_seed_all(seed)
		torch.cuda.empty_cache()
		torch.cuda.reset_peak_memory_stats(selected_device)
	model = PAMHACore(model_config).to(selected_device).eval()
	tokens = torch.randint(
		0,
		model_config.vocab_size,
		(batch_size, sequence_length),
		device=selected_device,
	)

	started_at = datetime.now(timezone.utc).isoformat()
	with torch.inference_mode():
		for _ in range(warmup_steps):
			_inference_forward(
				model, tokens, device_type=selected_device.type,
				dtype=dtype, autocast_enabled=autocast_enabled,
			)
		if selected_device.type == "cuda":
			torch.cuda.synchronize(selected_device)
		started = perf_counter()
		for _ in range(steps):
			_inference_forward(
				model, tokens, device_type=selected_device.type,
				dtype=dtype, autocast_enabled=autocast_enabled,
			)
		if selected_device.type == "cuda":
			torch.cuda.synchronize(selected_device)
		elapsed = perf_counter() - started
	result = {
		"schema_version": 1,
		"benchmark_type": "synthetic_inference_forward",
		"started_at": started_at,
		"finished_at": datetime.now(timezone.utc).isoformat(),
		"hardware": _runtime_metadata(selected_device),
		"model_config_sha256": _model_config_sha256(model_config),
		"configuration": {
			"trainable_parameters": model_config.trainable_parameter_count,
			"context_length": model_config.context_length,
			"batch_size": batch_size,
			"sequence_length": sequence_length,
			"warmup_steps": warmup_steps,
			"measured_steps": steps,
			"precision": precision,
			"seed": seed,
			"synthetic_data": True,
		},
		"steps_per_second": steps / elapsed,
		"tokens_per_second": steps * batch_size * sequence_length / elapsed,
		"mean_step_seconds": elapsed / steps,
		"model_storage_bytes": sum(
			parameter.numel() * parameter.element_size()
			for parameter in model.parameters()
		) + sum(buffer.numel() * buffer.element_size() for buffer in model.buffers()),
		"peak_gpu_memory_bytes": (
			torch.cuda.max_memory_allocated(selected_device)
			if selected_device.type == "cuda" else None
		),
		"peak_gpu_reserved_memory_bytes": (
			torch.cuda.max_memory_reserved(selected_device)
			if selected_device.type == "cuda" else None
		),
	}
	del model, tokens
	if selected_device.type == "cuda":
		torch.cuda.empty_cache()
	return result


def benchmark_model_profiles(
	profiles: Mapping[str, ModelConfig],
	*,
	device: str = "cuda",
	batch_size: int = 1,
	accumulation: int = 1,
	warmup_steps: int = 3,
	steps: int = 10,
	repeats: int = 3,
	dataloader_workers: int = 0,
	activation_checkpointing: bool = False,
	precision: str = "bf16",
	sequence_length: int | None = None,
	seed: int = 42,
	training_tokens: int | None = None,
	accelerator_hourly_cost_usd: float | None = None,
) -> dict[str, Any]:
	"""Run comparable synthetic training and inference profiles for named models."""
	if not profiles or any(not name for name in profiles):
		raise ValueError("profiles must contain at least one non-empty profile name")
	if (training_tokens is None) != (accelerator_hourly_cost_usd is None):
		raise ValueError("training_tokens and accelerator_hourly_cost_usd must be supplied together")
	if training_tokens is not None and (
		isinstance(training_tokens, bool)
		or not isinstance(training_tokens, int)
		or training_tokens < 1
	):
		raise ValueError("training_tokens must be a positive integer")
	if accelerator_hourly_cost_usd is not None and (
		isinstance(accelerator_hourly_cost_usd, bool)
		or not isinstance(accelerator_hourly_cost_usd, (int, float))
		or not math.isfinite(accelerator_hourly_cost_usd)
		or accelerator_hourly_cost_usd <= 0
	):
		raise ValueError("accelerator_hourly_cost_usd must be positive and finite")
	if sequence_length is not None and sequence_length < 1:
		raise ValueError("sequence_length must be positive")

	started_at = datetime.now(timezone.utc).isoformat()
	results: dict[str, Any] = {}
	for name, model_config in profiles.items():
		training = benchmark_training_paths(
			model_config,
			batch_size=batch_size,
			accumulation=accumulation,
			warmup_steps=warmup_steps,
			steps=steps,
			device=device,
			dataloader_workers=dataloader_workers,
			activation_checkpointing=activation_checkpointing,
			seed=seed,
			repeats=repeats,
			precision=precision,
		)
		inference = benchmark_inference_profile(
			model_config,
			batch_size=batch_size,
			sequence_length=sequence_length,
			warmup_steps=warmup_steps,
			steps=steps,
			device=device,
			precision=precision,
			seed=seed,
		)
		cost: dict[str, Any] = {
			"training_tokens": training_tokens,
			"accelerator_hourly_cost_usd": accelerator_hourly_cost_usd,
			"estimated_training_hours": None,
			"estimated_training_cost_usd": None,
			"estimated_inference_forward_cost_per_million_tokens_usd": None,
			"basis": "Steady-state synthetic throughput only; inference is a forward-pass/prefill measurement. Excludes setup, evaluation, checkpointing, retries and storage.",
		}
		if training_tokens is not None and accelerator_hourly_cost_usd is not None:
			training_tokens_per_second = training["hardened"]["tokens_per_second"]
			cost["estimated_training_hours"] = (
				training_tokens / training_tokens_per_second / 3600
			)
			cost["estimated_training_cost_usd"] = (
				cost["estimated_training_hours"] * accelerator_hourly_cost_usd
			)
			cost["estimated_inference_forward_cost_per_million_tokens_usd"] = (
				1_000_000 / inference["tokens_per_second"] / 3600
				* accelerator_hourly_cost_usd
			)
		results[name] = {
			"model": model_config.__dict__,
			"trainable_parameters": model_config.trainable_parameter_count,
			"training": training,
			"inference": inference,
			"cost": cost,
		}
	return {
		"schema_version": 1,
		"report_type": "model_size_benchmark",
		"started_at": started_at,
		"finished_at": datetime.now(timezone.utc).isoformat(),
		"comparison_conditions": {
			"device": device,
			"batch_size": batch_size,
			"accumulation": accumulation,
			"warmup_steps": warmup_steps,
			"measured_steps": steps,
			"repeats": repeats,
			"dataloader_workers": dataloader_workers,
			"activation_checkpointing": activation_checkpointing,
			"precision": precision,
			"sequence_length": sequence_length,
			"seed": seed,
			"synthetic_data": True,
		},
		"profiles": results,
		"qualification_status": "unqualified",
		"qualification_reason": (
			"Benchmark results alone do not provide approved task-quality evidence "
			"or authorized acceptance thresholds."
		),
	}
