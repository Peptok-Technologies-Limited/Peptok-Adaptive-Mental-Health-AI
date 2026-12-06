from __future__ import annotations

import hashlib
import importlib.metadata
import json
import math
import os
import platform
import random
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import torch
from torch.utils.data import DataLoader

from ... import __version__
from ...configs import TrainingConfig
from ...data.preparation import (
	verify_prepared_approvals,
	verify_prepared_dataset,
	verify_prepared_dataset_manifest,
)
from ...model import PAMHACore, load_pretrained_checkpoint
from ...tokenizer import load_tokenizer
from ..checkpoint import (
	CheckpointManager,
	_checkpoint_signing_key,
	load_checkpoint,
	save_checkpoint,
)
from ..data import (
	CausalLanguageDataset,
	DeterministicWindowSampler,
	read_split_documents,
)
from ..precision import create_grad_scaler, resolve_precision_settings


def _identity(
	config: TrainingConfig,
	dataset_manifest: dict,
	tokenizer_metadata: dict,
	pretrained_checkpoint: dict[str, Any] | None = None,
) -> str:
	payload = {
		"config": config.identity_dict(),
		"dataset_version": dataset_manifest["dataset_version"],
		"dataset_identity": dataset_manifest["dataset_identity"],
		"dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
		"dataset_integrity_signature": dataset_manifest["integrity_signature"],
		"tokenizer": tokenizer_metadata,
	}
	if pretrained_checkpoint is not None:
		payload["pretrained_checkpoint"] = {
			"checkpoint_sha256": pretrained_checkpoint["checkpoint_sha256"],
			"checkpoint_identity": pretrained_checkpoint["checkpoint_identity"],
		}
	encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
	return hashlib.sha256(encoded).hexdigest()


def _write_json(path: Path, value: dict[str, Any]) -> None:
	fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
	os.close(fd)
	try:
		Path(temporary_name).write_text(
			json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n",
			encoding="utf-8",
		)
		os.replace(temporary_name, path)
	finally:
		if os.path.exists(temporary_name):
			os.unlink(temporary_name)


def _append_jsonl(path: Path, value: dict[str, Any]) -> None:
	with path.open("a", encoding="utf-8") as log_file:
		log_file.write(json.dumps(value, sort_keys=True, allow_nan=False) + "\n")
		log_file.flush()
		os.fsync(log_file.fileno())


@torch.no_grad()
def _evaluate_documents(
	model: PAMHACore,
	dataset: CausalLanguageDataset,
	batch_size: int,
	batches: int,
	device: torch.device,
	seed: int,
	oom_retries: int = 2,
) -> dict[str, float | int]:
	if batches < 1:
		raise ValueError("batches must be positive")
	was_training = model.training
	model.eval()
	evaluation_batch_size = batch_size
	evaluation_examples = batches * batch_size
	retries = 0
	try:
		while True:
			generator = torch.Generator(device="cpu").manual_seed(seed)
			losses = []
			try:
				evaluation_batches = evaluation_examples // evaluation_batch_size
				for _ in range(evaluation_batches):
					inputs, targets = dataset.batch(
						evaluation_batch_size, device, generator=generator,
					)
					_, loss = model(inputs, targets)
					if loss is None:
						raise RuntimeError("Model did not return loss for validation targets")
					_require_finite_loss(loss, phase="validation", step=0)
					losses.append(loss.item())
				mean_loss = sum(losses) / len(losses)
				return {
					"loss": mean_loss,
					"perplexity": math.exp(mean_loss),
					"batches": evaluation_batches,
					"batch_size": evaluation_batch_size,
					"tokens_evaluated": evaluation_examples * dataset.context_length,
					"oom_retries": retries,
				}
			except torch.cuda.OutOfMemoryError as exc:
				if device.type != "cuda" or retries >= oom_retries:
					if device.type == "cuda":
						torch.cuda.empty_cache()
					raise ValidationOutOfMemoryError(
						"Validation stopped after CUDA out-of-memory; reduce batch_size "
						"or context_length and resume from the latest checkpoint."
					) from exc
				next_size = _next_microbatch_size(
					evaluation_batch_size, evaluation_examples,
				)
				if next_size >= evaluation_batch_size:
					torch.cuda.empty_cache()
					raise ValidationOutOfMemoryError(
						"Validation ran out of CUDA memory at batch size 1; reduce "
						"context_length and resume from the latest checkpoint."
					) from exc
				evaluation_batch_size = next_size
				retries += 1
				torch.cuda.empty_cache()
	finally:
		model.train(was_training)


def _device_memory_bytes(device: torch.device) -> int | None:
	if device.type != "cuda":
		return None
	return torch.cuda.max_memory_allocated(device)


def _device_reserved_memory_bytes(device: torch.device) -> int | None:
	if device.type != "cuda":
		return None
	return torch.cuda.max_memory_reserved(device)


def _device_current_memory_bytes(device: torch.device) -> int | None:
	if device.type != "cuda":
		return None
	return torch.cuda.memory_allocated(device)


def _device_current_reserved_memory_bytes(device: torch.device) -> int | None:
	if device.type != "cuda":
		return None
	return torch.cuda.memory_reserved(device)


def _next_microbatch_size(current: int, effective_batch_size: int) -> int:
	candidate = current // 2
	while candidate > 1 and effective_batch_size % candidate:
		candidate -= 1
	if candidate >= 1 and effective_batch_size % candidate == 0:
		return candidate
	return 1


def _process_peak_rss_bytes() -> int | None:
	if platform.system() == "Windows":
		import ctypes
		from ctypes import wintypes

		class ProcessMemoryCounters(ctypes.Structure):
			_fields_ = [
				("cb", wintypes.DWORD),
				("PageFaultCount", wintypes.DWORD),
				("PeakWorkingSetSize", ctypes.c_size_t),
				("WorkingSetSize", ctypes.c_size_t),
				("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
				("QuotaPagedPoolUsage", ctypes.c_size_t),
				("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
				("QuotaNonPagedPoolUsage", ctypes.c_size_t),
				("PagefileUsage", ctypes.c_size_t),
				("PeakPagefileUsage", ctypes.c_size_t),
				("PrivateUsage", ctypes.c_size_t),
			]

		counters = ProcessMemoryCounters()
		counters.cb = ctypes.sizeof(counters)
		process = ctypes.windll.kernel32.GetCurrentProcess()
		if not ctypes.windll.psapi.GetProcessMemoryInfo(
			process, ctypes.byref(counters), counters.cb
		):
			return None
		return int(counters.PeakWorkingSetSize)
	import resource

	peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
	return int(peak if platform.system() == "Darwin" else peak * 1024)


class TrainingScheduler:
	def __init__(self, optimizer: torch.optim.Optimizer, config: TrainingConfig, total_steps: int):
		self.optimizer = optimizer
		self.schedule = config.lr_schedule
		self.base_lr = config.lr
		self.warmup_steps = config.warmup_steps
		self.total_steps = total_steps
		self.completed_steps = 0
		self.last_lr = config.lr

	def step(self, step: int) -> float:
		if step < 0 or step > self.total_steps:
			raise ValueError("Scheduler step is outside the configured training range")
		lr = _learning_rate_config(
			self.base_lr, self.schedule, self.warmup_steps, step, self.total_steps
		)
		for group in self.optimizer.param_groups:
			group["lr"] = lr
		self.completed_steps = step
		self.last_lr = lr
		return lr

	def state_dict(self) -> dict[str, Any]:
		return {
			"schedule": self.schedule,
			"base_lr": self.base_lr,
			"warmup_steps": self.warmup_steps,
			"total_steps": self.total_steps,
			"completed_steps": self.completed_steps,
			"last_lr": self.last_lr,
		}

	def load_state_dict(self, state: dict[str, Any]) -> None:
		for key in ("schedule", "base_lr", "warmup_steps", "total_steps"):
			if state.get(key) != getattr(self, key):
				raise ValueError(f"Checkpoint scheduler {key} does not match this run")
		completed_steps = state.get("completed_steps")
		last_lr = state.get("last_lr")
		if not isinstance(completed_steps, int) or not 0 <= completed_steps <= self.total_steps:
			raise ValueError("Checkpoint scheduler progress is invalid")
		if not isinstance(last_lr, (int, float)) or not math.isfinite(last_lr) or last_lr < 0:
			raise ValueError("Checkpoint scheduler learning rate is invalid")
		self.completed_steps = completed_steps
		self.last_lr = float(last_lr)
		for group in self.optimizer.param_groups:
			group["lr"] = self.last_lr


class ValidationOutOfMemoryError(RuntimeError):
	pass


def _learning_rate_config(
	base_lr: float, schedule: str, warmup_steps: int, step: int, total_steps: int,
) -> float:
	if warmup_steps and step <= warmup_steps:
		return base_lr * step / warmup_steps
	if schedule == "constant":
		return base_lr
	decay_steps = max(1, total_steps - warmup_steps)
	progress = min(1.0, max(0.0, (step - warmup_steps) / decay_steps))
	return base_lr * 0.5 * (1 + math.cos(math.pi * progress))


def _tokenizer_checkpoint_metadata(directory: Path, metadata: dict[str, Any]) -> dict[str, Any]:
	assets = ["tokenizer.json", "tokenizer.model", "tokenizer.model.json"]
	artifact_path = directory / "artifact.json"
	if artifact_path.is_file():
		artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
		assets.extend(artifact.get("files", {}))
		assets.append("artifact.json")
	files = {
		relative: hashlib.sha256((directory / relative).read_bytes()).hexdigest()
		for relative in sorted(set(assets))
		if (directory / relative).is_file()
	}
	if not files or "tokenizer.json" not in files:
		raise ValueError("Training output is missing tokenizer assets required by its checkpoint")
	version_payload = json.dumps(files, sort_keys=True, separators=(",", ":")).encode("utf-8")
	version = metadata.get("tokenizer_version") or hashlib.sha256(version_payload).hexdigest()
	return {
		"version": version,
		"location": ".",
		"metadata": metadata,
		"files": files,
	}


def _software_versions() -> dict[str, str]:
	versions = {
		"python": platform.python_version(),
		"pytorch": str(torch.__version__),
		"pamha_core": __version__,
	}
	for distribution in ("sentencepiece", "tokenizers"):
		try:
			versions[distribution] = importlib.metadata.version(distribution)
		except importlib.metadata.PackageNotFoundError:
			continue
	return versions


def _source_provenance() -> dict[str, Any]:
	repository_root = Path(__file__).resolve().parents[3]
	try:
		revision = subprocess.run(
			["git", "rev-parse", "HEAD"],
			cwd=repository_root,
			check=True,
			capture_output=True,
			text=True,
		).stdout.strip()
		status = subprocess.run(
			["git", "status", "--porcelain"],
			cwd=repository_root,
			check=True,
			capture_output=True,
			text=True,
		).stdout
	except (OSError, subprocess.CalledProcessError) as exc:
		return {"status": "unavailable", "reason": f"{type(exc).__name__}: {exc}"}
	return {
		"status": "available",
		"revision": revision,
		"dirty": bool(status),
		"worktree_change_count": len(status.splitlines()),
	}


def _hardware_profile(
	device: torch.device, trainable_parameter_count: int | None = None,
) -> dict[str, Any]:
	profile: dict[str, Any] = {
		"platform": platform.platform(),
		"system": platform.system(),
		"release": platform.release(),
		"kernel_version": platform.version(),
		"machine": platform.machine(),
		"processor": platform.processor(),
		"cpu_count": os.cpu_count(),
		"device": str(device),
		"cuda_available": torch.cuda.is_available(),
		"pytorch_cuda_version": torch.version.cuda,
		"cudnn_version": torch.backends.cudnn.version(),
	}
	if device.type == "cuda":
		properties = torch.cuda.get_device_properties(device)
		free_memory, total_memory = torch.cuda.mem_get_info(device)
		profile["gpu"] = {
			"name": properties.name,
			"total_memory_bytes": properties.total_memory,
			"free_memory_bytes": free_memory,
			"runtime_total_memory_bytes": total_memory,
			"compute_capability": [properties.major, properties.minor],
			"bf16_supported": (
				torch.cuda.is_bf16_supported()
				if hasattr(torch.cuda, "is_bf16_supported") else False
			),
		}
		if trainable_parameter_count is not None:
			profile["resource_estimate"] = {
				"fp32_adamw_state_floor_bytes": trainable_parameter_count * 16,
				"device_total_memory_bytes": properties.total_memory,
				"device_capacity_below_state_floor": (
					properties.total_memory < trainable_parameter_count * 16
				),
				"note": (
					"The estimate excludes activations, workspaces, fragmentation and "
					"other processes; compare with currently free memory and do not treat "
					"this estimate as a fit guarantee."
				),
			}
	return profile


def _training_loader(
	dataset: CausalLanguageDataset,
	config: TrainingConfig,
	device: torch.device,
	*,
	start_step: int,
	total_steps: int,
	effective_batch_size: int,
) -> DataLoader | None:
	if config.dataloader_workers == 0:
		return None
	sampler = DeterministicWindowSampler(
		len(dataset),
		config.seed,
		start_sample=start_step * effective_batch_size,
		num_samples=(total_steps - start_step) * effective_batch_size,
	)
	pin_memory = (
		device.type == "cuda"
		and (config.pin_memory if config.pin_memory is not None else True)
	)
	options: dict[str, Any] = {
		"dataset": dataset,
		"batch_size": effective_batch_size,
		"sampler": sampler,
		"num_workers": config.dataloader_workers,
		"pin_memory": pin_memory,
		"drop_last": True,
		"generator": torch.Generator().manual_seed(config.seed),
	}
	if config.dataloader_workers > 0:
		options["prefetch_factor"] = config.prefetch_factor
		options["persistent_workers"] = True
	return DataLoader(**options)


def _load_cpu_batch(
	dataset: CausalLanguageDataset,
	config: TrainingConfig,
	device: torch.device,
	loader_iterator: Any,
) -> tuple[list[torch.Tensor], list[torch.Tensor]]:
	if loader_iterator is not None:
		try:
			inputs, targets = next(loader_iterator)
		except StopIteration as exc:
			raise RuntimeError("Training data loader ended before the configured step count") from exc
		return [inputs], [targets]
	input_batches = []
	target_batches = []
	for _ in range(config.accumulation):
		inputs, targets = dataset.batch(config.batch_size, torch.device("cpu"))
		input_batches.append(inputs)
		target_batches.append(targets)
	pin_memory = config.pin_memory if config.pin_memory is not None else device.type == "cuda"
	if pin_memory and device.type == "cuda":
		input_batches = [inputs.pin_memory() for inputs in input_batches]
		target_batches = [targets.pin_memory() for targets in target_batches]
	return input_batches, target_batches


def _accumulate_gradients(
	model: PAMHACore,
	optimizer: torch.optim.Optimizer,
	scaler: Any,
	input_batches_cpu: list[torch.Tensor],
	target_batches_cpu: list[torch.Tensor],
	device: torch.device,
	dtype: torch.dtype,
	autocast_enabled: bool,
	microbatch_size: int,
	effective_batch_size: int,
	gradient_clip_norm: float,
	step: int,
) -> tuple[float, float]:
	optimizer.zero_grad(set_to_none=True)
	microbatch_losses = []
	for inputs_cpu, targets_cpu in zip(input_batches_cpu, target_batches_cpu, strict=True):
		for start in range(0, len(inputs_cpu), microbatch_size):
			inputs = inputs_cpu[start:start + microbatch_size].to(
				device, non_blocking=inputs_cpu.is_pinned(),
			)
			targets = targets_cpu[start:start + microbatch_size].to(
				device, non_blocking=targets_cpu.is_pinned(),
			)
			actual_microbatch_size = len(inputs)
			with torch.autocast(device_type=device.type, dtype=dtype, enabled=autocast_enabled):
				_, loss = model(inputs, targets)
				if loss is None:
					raise RuntimeError("Model did not return loss for training targets")
				_require_finite_loss(loss, phase="training", step=step)
				microbatch_losses.append(loss.detach().item())
				scaler.scale(loss * (actual_microbatch_size / effective_batch_size)).backward()
	del inputs, targets, loss
	scaler.unscale_(optimizer)
	_require_finite_gradients(model, step=step)
	gradient_norm = torch.nn.utils.clip_grad_norm_(
		model.parameters(), gradient_clip_norm,
	).item()
	if not math.isfinite(gradient_norm):
		raise FloatingPointError(f"Non-finite gradient norm at step {step}")
	return sum(microbatch_losses) / len(microbatch_losses), gradient_norm


def _train_cpu_gradients(
	model: PAMHACore,
	optimizer: torch.optim.Optimizer,
	scaler: Any,
	dataset: CausalLanguageDataset,
	config: TrainingConfig,
	step: int,
) -> tuple[float, float]:
	optimizer.zero_grad(set_to_none=True)
	losses = []
	for _ in range(config.accumulation):
		inputs, targets = dataset.batch(config.batch_size, torch.device("cpu"))
		_, loss = model(inputs, targets)
		if loss is None:
			raise RuntimeError("Model did not return loss for training targets")
		_require_finite_loss(loss, phase="training", step=step)
		losses.append(loss.detach().item())
		scaler.scale(loss / config.accumulation).backward()
	scaler.unscale_(optimizer)
	_require_finite_gradients(model, step=step)
	gradient_norm = torch.nn.utils.clip_grad_norm_(
		model.parameters(), config.gradient_clip_norm,
	).item()
	if not math.isfinite(gradient_norm):
		raise FloatingPointError(f"Non-finite gradient norm at step {step}")
	return sum(losses) / len(losses), gradient_norm


def _require_finite_loss(loss: torch.Tensor, *, phase: str, step: int) -> None:
	if not torch.isfinite(loss).all().item():
		raise FloatingPointError(f"Non-finite {phase} loss at step {step}")


def _require_finite_gradients(model: torch.nn.Module, *, step: int) -> None:
	if any(
		parameter.grad is not None and not torch.isfinite(parameter.grad).all().item()
		for parameter in model.parameters()
	):
		raise FloatingPointError(f"Non-finite gradient at step {step}")


def train(
	dataset_dir: Path,
	output: Path,
	config: TrainingConfig,
	resume: bool = False,
	force_cpu: bool = False,
	tokenizer_dir: Path | None = None,
	pretrained_checkpoint: Path | None = None,
) -> None:
	_checkpoint_signing_key()
	dataset_dir = dataset_dir.resolve(strict=True)
	dataset_manifest = verify_prepared_dataset(dataset_dir)
	training_approval_snapshot = verify_prepared_approvals(
		dataset_manifest, purpose="foundation_model_pretraining")
	if training_approval_snapshot is None:
		raise RuntimeError("Foundation pretraining approval snapshot was not created")
	pretrained_source_dataset_manifest = None
	pretrained_source_approval_snapshot = None
	pretrained_checkpoint_record = None

	def verify_training_authorizations() -> None:
		verify_prepared_approvals(
			dataset_manifest,
			purpose="foundation_model_pretraining",
			purpose_snapshot=training_approval_snapshot,
		)
		if pretrained_source_dataset_manifest is not None:
			verify_prepared_approvals(
				pretrained_source_dataset_manifest,
				purpose="foundation_model_pretraining",
				purpose_snapshot=pretrained_source_approval_snapshot,
			)

	prepared_validation_fraction = dataset_manifest["processing_configuration"]["validation_fraction"]
	if not math.isclose(
		config.validation_fraction,
		prepared_validation_fraction,
		rel_tol=0,
		abs_tol=1e-12,
	):
		raise ValueError("Training config validation_fraction must match the prepared dataset split")

	input_pipeline_started = time.perf_counter()
	train_documents = read_split_documents(dataset_dir / "train.jsonl")
	validation_documents = read_split_documents(dataset_dir / "validation.jsonl")
	selected_tokenizer_dir = (tokenizer_dir or dataset_dir / "tokenizer").resolve(strict=True)
	tokenizer_metadata = json.loads((selected_tokenizer_dir / "tokenizer.json").read_text(encoding="utf-8"))
	if tokenizer_dir is not None:
		from ...tokenizer.training import validate_tokenizer_for_dataset

		tokenizer_metadata = validate_tokenizer_for_dataset(selected_tokenizer_dir, dataset_dir)
	tokenizer = load_tokenizer(selected_tokenizer_dir)
	config.model.vocab_size = tokenizer.vocab_size
	expected_parameter_count = config.validate_model_parameter_count()
	train_data = CausalLanguageDataset(train_documents, tokenizer, config.model.context_length)
	validation_data = CausalLanguageDataset(validation_documents, tokenizer, config.model.context_length)
	if len(train_data) == 0:
		raise ValueError("Training split has no documents longer than the configured context length")
	if len(validation_data) == 0:
		raise ValueError("Validation split has no documents longer than the configured context length")
	input_pipeline_seconds = time.perf_counter() - input_pipeline_started
	steps_per_epoch = math.ceil(len(train_data) / (config.batch_size * config.accumulation))
	total_steps = config.steps if config.steps is not None else config.epochs * steps_per_epoch
	validation_every = config.validation_every or config.log_every

	seed = config.seed
	random.seed(seed)
	torch.manual_seed(seed)
	if torch.cuda.is_available():
		torch.cuda.manual_seed_all(seed)
	device = torch.device("cuda" if torch.cuda.is_available() and not force_cpu else "cpu")
	autocast_dtype, autocast_enabled, scaler_enabled, effective_precision = (
		resolve_precision_settings(config.precision, device, config.precision_fallback)
	)
	model = PAMHACore(config.model).to(device)
	if pretrained_checkpoint is not None:
		pretrained_provenance = load_pretrained_checkpoint(model, pretrained_checkpoint)
		pretrained_source_dataset_dir = pretrained_provenance.dataset_dir
		pretrained_source_approval_snapshot = pretrained_provenance.training_approval_snapshot
		pretrained_source_dataset_manifest = verify_prepared_dataset_manifest(
			pretrained_source_dataset_dir / "dataset_manifest.json",
		)
		pretrained_checkpoint_record = pretrained_provenance.to_dict()
		target_tokenizer_version = _tokenizer_checkpoint_metadata(
			selected_tokenizer_dir, tokenizer_metadata,
		)["version"]
		if pretrained_provenance.tokenizer_version != target_tokenizer_version:
			raise ValueError("Pretrained checkpoint tokenizer does not match the configured tokenizer")
	model.activation_checkpointing = config.activation_checkpointing
	actual_parameter_count = sum(
		parameter.numel() for parameter in model.parameters() if parameter.requires_grad
	)
	if actual_parameter_count != expected_parameter_count:
		raise ValueError(
			"Constructed model parameter count does not match the validated configuration: "
			f"expected {expected_parameter_count:,}, found {actual_parameter_count:,}"
		)
	optimizer = torch.optim.AdamW(model.parameters(), lr=config.lr, weight_decay=config.weight_decay)
	scaler = create_grad_scaler(enabled=scaler_enabled)
	scheduler = TrainingScheduler(optimizer, config, total_steps)
	software_versions = _software_versions()
	run_manifest = {
		"stage": "foundation_model_pretraining",
		"dataset_version": dataset_manifest["dataset_version"],
		"dataset_identity": dataset_manifest["dataset_identity"],
		"dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
		"dataset_integrity_signature": dataset_manifest["integrity_signature"],
		"training_approval_snapshot": training_approval_snapshot,
		"config": config.to_dict(),
		"resource_settings": {
			"requested_precision": config.precision,
			"effective_precision": effective_precision,
			"precision_fallback": config.precision_fallback,
			"activation_checkpointing": config.activation_checkpointing,
			"configured_microbatch_size": config.batch_size,
			"configured_gradient_accumulation": config.accumulation,
			"effective_batch_size": config.batch_size * config.accumulation,
			"effective_microbatch_size": config.batch_size,
			"effective_gradient_accumulation": config.accumulation,
			"dataloader_workers": config.dataloader_workers,
			"pin_memory": (
				device.type == "cuda"
				and (config.pin_memory if config.pin_memory is not None else True)
			),
			"prefetch_factor": config.prefetch_factor if config.dataloader_workers else None,
			"oom_retries": config.oom_retries,
			"checkpoint_retention": config.checkpoint_retention,
		},
		"trainable_parameter_count": config.model.trainable_parameter_count,
		"actual_parameter_count": actual_parameter_count,
		"tokenizer": tokenizer_metadata,
		"pamha_core_version": __version__,
		"total_steps": total_steps,
		"steps_per_epoch": steps_per_epoch,
		"training_window_count": len(train_data),
		"validation_window_count": len(validation_data),
		"input_pipeline_seconds": input_pipeline_seconds,
		"input_documents_per_second": (
			(len(train_documents) + len(validation_documents)) / input_pipeline_seconds
			if input_pipeline_seconds > 0 else None
		),
		"input_windows_per_second": (
			(len(train_data) + len(validation_data)) / input_pipeline_seconds
			if input_pipeline_seconds > 0 else None
		),
		"discarded_short_train_documents": train_data.discarded_short_documents,
		"discarded_short_validation_documents": validation_data.discarded_short_documents,
		"test_split_used": False,
		"planned_token_budget": total_steps * config.batch_size * config.accumulation
		* config.model.context_length,
		"tokens_processed": 0,
		"source_provenance": _source_provenance(),
		"hardware": _hardware_profile(device, actual_parameter_count),
		"software_versions": software_versions,
		"recovery_history": [],
		"initialization": {
			"pretrained_weights_used": pretrained_checkpoint_record is not None,
			"strategy": (
				"signed PAMHA checkpoint initialization"
				if pretrained_checkpoint_record is not None
				else "random model constructor initialization"
			),
			"seed": seed,
			**(pretrained_checkpoint_record or {}),
		},
	}
	identity = _identity(
		config, dataset_manifest, tokenizer_metadata, pretrained_checkpoint_record,
	)
	run_manifest["identity"] = identity
	output = output.resolve()
	checkpoint_path = output / "checkpoint.pt"
	checkpoint_manager = CheckpointManager(output)
	recovered_checkpoint_from: Path | None = None
	if resume:
		manifest_path = output / "run_manifest.json"
		if not manifest_path.is_file():
			raise FileNotFoundError(f"Cannot resume; run manifest not found: {manifest_path}")
		previous_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
		if previous_manifest.get("identity") != identity:
			raise ValueError("Training run configuration or dataset identity changed since checkpoint")
		if previous_manifest.get("training_approval_snapshot") != training_approval_snapshot:
			raise ValueError("Foundation pretraining approval changed since the checkpoint")
		recovery_history = previous_manifest.get("recovery_history", [])
		if not isinstance(recovery_history, list):
			raise ValueError("Training run manifest recovery history is invalid")
		run_manifest["recovery_history"] = recovery_history
		checkpoint_path, recovered_checkpoint_from = checkpoint_manager.recover_latest(identity)
	elif output.exists() and any(output.iterdir()):
		raise FileExistsError(f"Refusing to overwrite non-empty training output: {output}")
	output.mkdir(parents=True, exist_ok=True)

	start_step = 0
	tokens_processed = 0
	elapsed_before_resume = 0.0
	best_validation_loss = math.inf
	if resume:
		restored = load_checkpoint(
			checkpoint_path,
			identity,
			model,
			optimizer,
			scaler,
			device,
			scheduler=scheduler,
			return_training_state=True,
		)
		start_step, training_state = restored
		tokens_processed = int(training_state.get("tokens_processed", 0))
		if tokens_processed < 0:
			raise ValueError("Checkpoint consumed-token count is invalid")
		elapsed_before_resume = float(training_state.get("elapsed_seconds", 0.0))
		best_validation_loss = float(training_state.get("best_validation_loss", math.inf))
		if start_step >= total_steps:
			print(f"Checkpoint already reached configured step {start_step}.")
			return
		if device.type == "cuda":
			torch.cuda.reset_peak_memory_stats(device)
	elif device.type == "cuda":
		torch.cuda.reset_peak_memory_stats(device)

	attempt = {
		"event": "resumed" if resume else "started",
		"attempt_id": str(uuid.uuid4()),
		"timestamp": time.time(),
		"resume_from_step": start_step if resume else None,
		"tokens_processed_before_attempt": tokens_processed,
		"recovered_checkpoint_from": (
			recovered_checkpoint_from.relative_to(output).as_posix()
			if recovered_checkpoint_from is not None else None
		),
		"hardware": _hardware_profile(device, actual_parameter_count),
	}
	run_manifest["recovery_history"].append(attempt)
	run_manifest["tokens_processed"] = tokens_processed
	_append_jsonl(output / "recovery_history.jsonl", attempt)
	effective_batch_size = config.batch_size * config.accumulation
	train_loader = _training_loader(
		train_data,
		config,
		device,
		start_step=start_step,
		total_steps=total_steps,
		effective_batch_size=effective_batch_size,
	)
	loader_iterator = iter(train_loader) if train_loader is not None else None

	shutil.copy2(selected_tokenizer_dir / "tokenizer.json", output / "tokenizer.json")
	for name in ("tokenizer.model", "tokenizer.model.json"):
		asset = selected_tokenizer_dir / name
		if asset.is_file():
			shutil.copy2(asset, output / name)
	for name in (
		"tokenizer.vocab",
		"vocab.txt",
		"token_to_id.json",
		"tokenizer_config.json",
	):
		asset = selected_tokenizer_dir / name
		if asset.is_file():
			shutil.copy2(asset, output / name)
	artifact_manifest = selected_tokenizer_dir / "artifact.json"
	if artifact_manifest.is_file():
		artifact = json.loads(artifact_manifest.read_text(encoding="utf-8"))
		source_root = selected_tokenizer_dir.resolve()
		output_root = output.resolve()
		for relative in artifact.get("files", {}):
			relative_path = Path(relative)
			source = (source_root / relative_path).resolve()
			destination = (output_root / relative_path).resolve()
			if not source.is_relative_to(source_root) or not source.is_file():
				raise ValueError(f"Missing or unsafe tokenizer artifact file: {relative}")
			if not destination.is_relative_to(output_root):
				raise ValueError(f"Unsafe tokenizer output path: {relative}")
			destination.parent.mkdir(parents=True, exist_ok=True)
			if not destination.is_file():
				shutil.copy2(source, destination)
		shutil.copy2(artifact_manifest, output / artifact_manifest.name)
	shutil.copy2(dataset_dir / "dataset_manifest.json", output / "dataset_manifest.json")
	tokenizer_checkpoint = _tokenizer_checkpoint_metadata(output, tokenizer_metadata)
	_write_json(output / "run_manifest.json", run_manifest)
	history_path = output / "training_history.jsonl"
	checkpoint_history_path = output / "checkpoint_history.jsonl"
	if not resume:
		initial_validation = _evaluate_documents(
			model, validation_data, config.batch_size, config.eval_batches, device, seed
		)
		best_validation_loss = float(initial_validation["loss"])
		initial_validation.update({"event": "validation", "step": 0, "timestamp": time.time()})
		_append_jsonl(history_path, initial_validation)
		_write_json(
			output / "validation_report.json",
			{
				**initial_validation,
				"dataset_version": dataset_manifest["dataset_version"],
				"final": False,
				"test_split_used": False,
			},
		)
		if device.type == "cuda":
			torch.cuda.reset_peak_memory_stats(device)
		verify_training_authorizations()
		_save_training_checkpoint(
			checkpoint_path,
			model,
			optimizer,
			scaler,
			0,
			identity,
			run_manifest,
			seed,
			tokens_processed,
			elapsed_before_resume,
			checkpoint_history_path,
			checkpoint_manager=checkpoint_manager,
			scheduler_state=scheduler.state_dict(),
			epoch=0,
			dataset_version=dataset_manifest["dataset_version"],
			tokenizer=tokenizer_checkpoint,
			training_configuration=config.to_dict(),
			software_versions=software_versions,
			best_validation_loss=best_validation_loss,
			validation_loss=best_validation_loss,
			max_periodic_checkpoints=config.checkpoint_retention,
		)

	print(
		f"device={device} parameters={sum(p.numel() for p in model.parameters()):,} "
		f"precision={effective_precision} microbatch={config.batch_size} "
		f"accumulation={config.accumulation} train_windows={len(train_data):,} "
		f"validation_windows={len(validation_data):,} steps={total_steps:,}"
	)
	start_time = time.perf_counter()
	model.train()
	microbatch_size = config.batch_size
	for step in range(start_step + 1, total_steps + 1):
		verify_training_authorizations()
		step_started = time.perf_counter()
		learning_rate = scheduler.step(step)
		retry_count = 0
		oom_adjustments = []
		if device.type == "cpu" and loader_iterator is None:
			training_loss, gradient_norm = _train_cpu_gradients(
				model, optimizer, scaler, train_data, config, step,
			)
		else:
			inputs_cpu, targets_cpu = _load_cpu_batch(
				train_data, config, device, loader_iterator,
			)
			while True:
				try:
					training_loss, gradient_norm = _accumulate_gradients(
						model,
						optimizer,
						scaler,
						inputs_cpu,
						targets_cpu,
						device,
						autocast_dtype,
						autocast_enabled,
						microbatch_size,
						effective_batch_size,
						config.gradient_clip_norm,
						step,
					)
					break
				except torch.cuda.OutOfMemoryError as exc:
					optimizer.zero_grad(set_to_none=True)
					if device.type == "cuda":
						torch.cuda.empty_cache()
						scaler = create_grad_scaler(enabled=scaler_enabled)
					next_size = _next_microbatch_size(microbatch_size, effective_batch_size)
					if (
						device.type != "cuda" or retry_count >= config.oom_retries
						or next_size >= microbatch_size
					):
						if device.type == "cuda":
							scheduler.step(step - 1)
							oom_event = {
								"event": "cuda_oom",
								"step": step,
								"last_completed_step": step - 1,
								"microbatch_size": microbatch_size,
								"effective_batch_size": effective_batch_size,
								"adjustments": oom_adjustments,
								"timestamp": time.time(),
								"error": str(exc),
							}
							_append_jsonl(history_path, oom_event)
							run_manifest.setdefault("oom_events", []).append(oom_event)
							run_manifest["resource_settings"]["effective_microbatch_size"] = (
								microbatch_size
							)
							run_manifest["resource_settings"]["effective_gradient_accumulation"] = (
								effective_batch_size // microbatch_size
							)
							_write_json(output / "run_manifest.json", run_manifest)
							verify_training_authorizations()
							_save_training_checkpoint(
								checkpoint_path,
								model,
								optimizer,
								scaler,
								step - 1,
								identity,
								run_manifest,
								seed,
								tokens_processed,
								elapsed_before_resume + time.perf_counter() - start_time,
								checkpoint_history_path,
								checkpoint_manager=checkpoint_manager,
								scheduler_state=scheduler.state_dict(),
								epoch=(step - 1) / steps_per_epoch,
								dataset_version=dataset_manifest["dataset_version"],
								tokenizer=tokenizer_checkpoint,
								training_configuration=config.to_dict(),
								software_versions=software_versions,
								best_validation_loss=best_validation_loss,
								max_periodic_checkpoints=config.checkpoint_retention,
							)
						raise RuntimeError(
							"Training stopped after CUDA out-of-memory; the last completed "
							"step was checkpointed when safe. Reduce batch_size, context_length, "
							"or enable activation_checkpointing before resuming."
						) from exc
					retry_count += 1
					oom_adjustments.append({
						"from_microbatch_size": microbatch_size,
						"to_microbatch_size": next_size,
					})
					microbatch_size = next_size
			if oom_adjustments:
				oom_event = {
					"event": "cuda_oom_recovered",
					"step": step,
					"microbatch_size": microbatch_size,
					"effective_batch_size": effective_batch_size,
					"adjustments": oom_adjustments,
					"timestamp": time.time(),
				}
				_append_jsonl(history_path, oom_event)
				run_manifest.setdefault("oom_events", []).append(oom_event)
				run_manifest["resource_settings"]["effective_microbatch_size"] = microbatch_size
				run_manifest["resource_settings"]["effective_gradient_accumulation"] = (
					effective_batch_size // microbatch_size
				)
				_write_json(output / "run_manifest.json", run_manifest)
		try:
			verify_training_authorizations()
			scaler.step(optimizer)
			scaler.update()
		except torch.cuda.OutOfMemoryError as exc:
			optimizer.zero_grad(set_to_none=True)
			if device.type == "cuda":
				torch.cuda.empty_cache()
			raise RuntimeError(
				"CUDA out-of-memory occurred during the optimizer update; the in-memory "
				"optimizer state may be partially updated. Preserve and resume from the "
				"last verified checkpoint."
			) from exc
		step_tokens = effective_batch_size * config.model.context_length
		tokens_processed += step_tokens
		run_manifest["tokens_processed"] = tokens_processed
		epoch = step / steps_per_epoch

		should_validate = step % validation_every == 0 or step == total_steps
		should_log = step % config.log_every == 0 or step == 1 or step == total_steps
		if device.type == "cuda" and (should_validate or should_log):
			torch.cuda.synchronize(device)
		elapsed = elapsed_before_resume + time.perf_counter() - start_time
		step_elapsed = max(time.perf_counter() - step_started, 1e-12)
		improved_validation = False
		if should_validate:
			verify_training_authorizations()
			try:
				validation_metrics = _evaluate_documents(
					model,
					validation_data,
					config.batch_size,
					config.eval_batches,
					device,
					seed,
				)
			except ValidationOutOfMemoryError as exc:
				oom_event = {
					"event": "validation_cuda_oom",
					"step": step,
					"tokens_processed": tokens_processed,
					"timestamp": time.time(),
					"error": str(exc),
				}
				_append_jsonl(history_path, oom_event)
				run_manifest.setdefault("oom_events", []).append(oom_event)
				_write_json(output / "run_manifest.json", run_manifest)
				verify_training_authorizations()
				_save_training_checkpoint(
					checkpoint_path,
					model,
					optimizer,
					scaler,
					step,
					identity,
					run_manifest,
					seed,
					tokens_processed,
					elapsed,
					checkpoint_history_path,
					checkpoint_manager=checkpoint_manager,
					scheduler_state=scheduler.state_dict(),
					epoch=epoch,
					dataset_version=dataset_manifest["dataset_version"],
					tokenizer=tokenizer_checkpoint,
					training_configuration=config.to_dict(),
					software_versions=software_versions,
					best_validation_loss=best_validation_loss,
					periodic=step % config.save_every == 0,
					max_periodic_checkpoints=config.checkpoint_retention,
				)
				raise RuntimeError(
					"Validation ran out of CUDA memory; the completed training step "
					"was checkpointed. Reduce batch_size or context_length and resume."
				) from exc
			validation_record = {
				**validation_metrics,
				"event": "validation",
				"step": step,
				"epoch": epoch,
				"timestamp": time.time(),
				"tokens_processed": tokens_processed,
				"duration_seconds": elapsed,
				"tokens_per_second": tokens_processed / elapsed if elapsed > 0 else None,
				"step_seconds": step_elapsed,
				"steps_per_second": 1 / step_elapsed,
				"step_tokens_per_second": step_tokens / step_elapsed,
				"microbatch_size": microbatch_size,
				"gradient_accumulation": effective_batch_size // microbatch_size,
				"oom_retries": retry_count,
				"oom_adjustments": oom_adjustments,
				"gpu_memory_bytes": _device_memory_bytes(device),
				"gpu_reserved_memory_bytes": _device_reserved_memory_bytes(device),
				"gpu_current_allocated_bytes": _device_current_memory_bytes(device),
				"gpu_current_reserved_memory_bytes": _device_current_reserved_memory_bytes(device),
				"process_peak_rss_bytes": _process_peak_rss_bytes(),
			}
			_append_jsonl(history_path, validation_record)
			if validation_record["loss"] < best_validation_loss:
				best_validation_loss = float(validation_record["loss"])
				improved_validation = True
			_write_json(
				output / "validation_report.json",
				{
					**validation_record,
					"dataset_version": dataset_manifest["dataset_version"],
					"final": step == total_steps,
					"test_split_used": False,
				},
			)
		if should_log:
			_append_jsonl(
				history_path,
				{
					"event": "training",
					"step": step,
					"epoch": epoch,
					"training_loss": training_loss,
					"learning_rate": learning_rate,
					"gradient_norm": gradient_norm,
					"tokens_processed": tokens_processed,
					"duration_seconds": elapsed,
					"tokens_per_second": tokens_processed / elapsed if elapsed > 0 else None,
					"step_seconds": step_elapsed,
					"steps_per_second": 1 / step_elapsed,
					"step_tokens_per_second": step_tokens / step_elapsed,
					"microbatch_size": microbatch_size,
					"gradient_accumulation": effective_batch_size // microbatch_size,
					"oom_retries": retry_count,
					"oom_adjustments": oom_adjustments,
					"gpu_memory_bytes": _device_memory_bytes(device),
					"gpu_reserved_memory_bytes": _device_reserved_memory_bytes(device),
					"gpu_current_allocated_bytes": _device_current_memory_bytes(device),
					"gpu_current_reserved_memory_bytes": _device_current_reserved_memory_bytes(device),
					"process_peak_rss_bytes": _process_peak_rss_bytes(),
					"timestamp": time.time(),
				},
			)
		if should_validate or step % config.save_every == 0 or step == total_steps:
			verify_training_authorizations()
			_save_training_checkpoint(
				checkpoint_path,
				model,
				optimizer,
				scaler,
				step,
				identity,
				run_manifest,
				seed,
				tokens_processed,
				elapsed,
				checkpoint_history_path,
				checkpoint_manager=checkpoint_manager,
				scheduler_state=scheduler.state_dict(),
				epoch=epoch,
				dataset_version=dataset_manifest["dataset_version"],
				tokenizer=tokenizer_checkpoint,
				training_configuration=config.to_dict(),
				software_versions=software_versions,
				best_validation_loss=best_validation_loss,
				validation_loss=best_validation_loss if improved_validation else None,
				periodic=step % config.save_every == 0,
				final=step == total_steps,
				max_periodic_checkpoints=config.checkpoint_retention,
			)
	print(
		f"Finished through step {total_steps} in "
		f"{elapsed_before_resume + time.perf_counter() - start_time:.1f}s; checkpoint: {checkpoint_path}"
	)


def _save_training_checkpoint(
	path: Path,
	model: PAMHACore,
	optimizer: torch.optim.Optimizer,
	scaler: Any,
	step: int,
	identity: str,
	run_manifest: dict[str, Any],
	seed: int,
	tokens_processed: int,
	elapsed_seconds: float,
	history_path: Path,
	*,
	checkpoint_manager: CheckpointManager,
	scheduler_state: dict[str, Any],
	epoch: float,
	dataset_version: str,
	tokenizer: dict[str, Any],
	training_configuration: dict[str, Any],
	software_versions: dict[str, str],
	best_validation_loss: float,
	validation_loss: float | None = None,
	periodic: bool = False,
	final: bool = False,
	max_periodic_checkpoints: int | None = None,
) -> None:
	checkpoint_started = time.perf_counter()
	training_state = {
		"tokens_processed": tokens_processed,
		"elapsed_seconds": elapsed_seconds,
		"epoch": epoch,
		"best_validation_loss": best_validation_loss,
	}
	save_checkpoint(
		path,
		model,
		optimizer,
		scaler,
		step,
		identity,
		run_manifest,
		seed,
		training_state=training_state,
		scheduler_state=scheduler_state,
		epoch=epoch,
		dataset_version=dataset_version,
		tokenizer=tokenizer,
		training_configuration=training_configuration,
		software_versions=software_versions,
	)
	checkpoint_manager.save(
		path,
		step=step,
		validation_loss=validation_loss,
		periodic=periodic,
		final=final,
		max_periodic_checkpoints=max_periodic_checkpoints,
	)
	checkpoint_duration = time.perf_counter() - checkpoint_started
	checkpoint_record = {
		"event": "checkpoint",
		"step": step,
		"path": str(path),
		"timestamp": time.time(),
		"tokens_processed": tokens_processed,
		"duration_seconds": elapsed_seconds,
		"checkpoint_duration_seconds": checkpoint_duration,
		"checkpoint_size_bytes": path.stat().st_size,
		"gpu_memory_bytes": _device_memory_bytes(next(model.parameters()).device),
		"gpu_reserved_memory_bytes": _device_reserved_memory_bytes(next(model.parameters()).device),
		"gpu_current_allocated_bytes": _device_current_memory_bytes(next(model.parameters()).device),
		"gpu_current_reserved_memory_bytes": _device_current_reserved_memory_bytes(next(model.parameters()).device),
		"process_peak_rss_bytes": _process_peak_rss_bytes(),
	}
	run_manifest["tokens_processed"] = tokens_processed
	run_manifest["last_checkpoint"] = checkpoint_record
	run_manifest["recovery_history"].append({
		"event": "checkpoint_saved",
		"step": step,
		"timestamp": checkpoint_record["timestamp"],
		"tokens_processed": tokens_processed,
		"checkpoint_size_bytes": checkpoint_record["checkpoint_size_bytes"],
	})
	_write_json(path.parent / "run_manifest.json", run_manifest)
	_append_jsonl(history_path, checkpoint_record)
