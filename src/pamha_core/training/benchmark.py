from __future__ import annotations

import os
import platform
import random
import statistics
from time import perf_counter

import torch

from ..configs import ModelConfig, TrainingConfig
from ..model import PAMHACore
from .precision import create_grad_scaler, precision_settings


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

		def training_step() -> None:
			optimizer.zero_grad(set_to_none=True)
			with torch.autocast("cuda", dtype=dtype, enabled=autocast_enabled):
				_, loss = model(inputs, targets)
			scaler.scale(loss).backward()
			scaler.step(optimizer)
			scaler.update()

		model.train()
		for _ in range(warmup_steps):
			training_step()
		torch.cuda.synchronize(device)
		started = perf_counter()
		for _ in range(steps):
			training_step()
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
		allow_subminimum_for_testing=True,
		minimum_trainable_parameters=1,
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
	dtype, autocast_enabled, scaler_enabled = precision_settings("fp32", selected_device)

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
		"hardware": {
			"platform": platform.platform(),
			"processor": platform.processor(),
			"cpu_count": os.cpu_count(),
			"device": str(selected_device),
			"pytorch": str(torch.__version__),
			"cuda_available": torch.cuda.is_available(),
			"gpu": (
				torch.cuda.get_device_name(selected_device)
				if selected_device.type == "cuda" else None
			),
		},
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
			"repeats": repeats,
			"torch_cpu_threads": torch.get_num_threads(),
			"synthetic_data": True,
			"seed": seed,
		},
		"baseline": baseline,
		"hardened": hardened,
		"tokens_per_second_change_percent": throughput_change,
	}
