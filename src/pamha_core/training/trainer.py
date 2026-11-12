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

from .. import __version__
from ..configs import TrainingConfig
from ..data.preparation import verify_prepared_approvals, verify_prepared_dataset
from ..model import PAMHACore
from ..tokenizer import load_tokenizer
from .checkpoint import (
	CheckpointManager,
	_checkpoint_signing_key,
	load_checkpoint,
	save_checkpoint,
)
from .data import CausalLanguageDataset, read_split_documents
from .precision import create_grad_scaler, precision_settings


def _identity(config: TrainingConfig, dataset_manifest: dict, tokenizer_metadata: dict) -> str:
	payload = {
		"config": config.to_dict(),
		"dataset_version": dataset_manifest["dataset_version"],
		"dataset_identity": dataset_manifest["dataset_identity"],
		"dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
		"dataset_integrity_signature": dataset_manifest["integrity_signature"],
		"tokenizer": tokenizer_metadata,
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
) -> dict[str, float | int]:
	if batches < 1:
		raise ValueError("batches must be positive")
	generator = torch.Generator(device="cpu").manual_seed(seed)
	was_training = model.training
	model.eval()
	try:
		losses = []
		for _ in range(batches):
			inputs, targets = dataset.batch(batch_size, device, generator=generator)
			_, loss = model(inputs, targets)
			if loss is None:
				raise RuntimeError("Model did not return loss for validation targets")
			_require_finite_loss(loss, phase="validation", step=0)
			losses.append(loss.item())
		mean_loss = sum(losses) / len(losses)
		return {
			"loss": mean_loss,
			"perplexity": math.exp(mean_loss),
			"batches": batches,
			"tokens_evaluated": batches * batch_size * dataset.context_length,
		}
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


def _hardware_profile(device: torch.device) -> dict[str, Any]:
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
		profile["gpu"] = {
			"name": properties.name,
			"total_memory_bytes": properties.total_memory,
			"compute_capability": [properties.major, properties.minor],
		}
	return profile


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
) -> None:
	_checkpoint_signing_key()
	dataset_dir = dataset_dir.resolve(strict=True)
	dataset_manifest = verify_prepared_dataset(dataset_dir)
	training_approval_snapshot = verify_prepared_approvals(
		dataset_manifest, purpose="foundation_model_pretraining")
	if training_approval_snapshot is None:
		raise RuntimeError("Foundation pretraining approval snapshot was not created")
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
		from ..tokenizer.training import validate_tokenizer_for_dataset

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
	autocast_dtype, autocast_enabled, scaler_enabled = precision_settings(config.precision, device)
	model = PAMHACore(config.model).to(device)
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
		"dataset_version": dataset_manifest["dataset_version"],
		"dataset_identity": dataset_manifest["dataset_identity"],
		"dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
		"dataset_integrity_signature": dataset_manifest["integrity_signature"],
		"training_approval_snapshot": training_approval_snapshot,
		"config": config.to_dict(),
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
		"hardware": _hardware_profile(device),
		"software_versions": software_versions,
		"recovery_history": [],
		"initialization": {
			"pretrained_weights_used": False,
			"strategy": "random model constructor initialization",
			"seed": seed,
		},
	}
	identity = _identity(config, dataset_manifest, tokenizer_metadata)
	run_manifest["identity"] = identity
	output = output.resolve()
	checkpoint_path = output / "checkpoint.pt"
	checkpoint_manager = CheckpointManager(output)
	if resume:
		if not checkpoint_path.is_file():
			raise FileNotFoundError(f"Cannot resume; checkpoint not found: {checkpoint_path}")
		if (
			checkpoint_manager.index.get("latest") is not None
			and checkpoint_manager.resolve("latest") != checkpoint_path
		):
			raise ValueError("Checkpoint manager latest role does not point to checkpoint.pt")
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
		"hardware": _hardware_profile(device),
	}
	run_manifest["recovery_history"].append(attempt)
	run_manifest["tokens_processed"] = tokens_processed
	_append_jsonl(output / "recovery_history.jsonl", attempt)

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
		verify_prepared_approvals(
			dataset_manifest,
			purpose="foundation_model_pretraining",
			purpose_snapshot=training_approval_snapshot,
		)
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
		)

	print(
		f"device={device} parameters={sum(p.numel() for p in model.parameters()):,} "
		f"precision={config.precision} train_windows={len(train_data):,} "
		f"validation_windows={len(validation_data):,} steps={total_steps:,}"
	)
	start_time = time.perf_counter()
	model.train()
	for step in range(start_step + 1, total_steps + 1):
		learning_rate = scheduler.step(step)
		optimizer.zero_grad(set_to_none=True)
		microbatch_losses = []
		for _ in range(config.accumulation):
			inputs, targets = train_data.batch(config.batch_size, device)
			with torch.autocast(device_type=device.type, dtype=autocast_dtype, enabled=autocast_enabled):
				_, loss = model(inputs, targets)
				if loss is None:
					raise RuntimeError("Model did not return loss for training targets")
				_require_finite_loss(loss, phase="training", step=step)
				microbatch_losses.append(loss.detach().item())
				scaler.scale(loss / config.accumulation).backward()
		scaler.unscale_(optimizer)
		_require_finite_gradients(model, step=step)
		gradient_norm = torch.nn.utils.clip_grad_norm_(model.parameters(), config.gradient_clip_norm).item()
		if not math.isfinite(gradient_norm):
			raise FloatingPointError(f"Non-finite gradient norm at step {step}")
		scaler.step(optimizer)
		scaler.update()
		step_tokens = config.batch_size * config.accumulation * config.model.context_length
		tokens_processed += step_tokens
		run_manifest["tokens_processed"] = tokens_processed
		elapsed = elapsed_before_resume + time.perf_counter() - start_time
		epoch = step / steps_per_epoch

		should_validate = step % validation_every == 0 or step == total_steps
		improved_validation = False
		if should_validate:
			validation_metrics = _evaluate_documents(
				model,
				validation_data,
				config.batch_size,
				config.eval_batches,
				device,
				seed,
			)
			validation_record = {
				**validation_metrics,
				"event": "validation",
				"step": step,
				"epoch": epoch,
				"timestamp": time.time(),
				"tokens_processed": tokens_processed,
				"duration_seconds": elapsed,
				"tokens_per_second": tokens_processed / elapsed if elapsed > 0 else None,
				"gpu_memory_bytes": _device_memory_bytes(device),
				"gpu_reserved_memory_bytes": _device_reserved_memory_bytes(device),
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
		if step % config.log_every == 0 or step == 1 or step == total_steps:
			_append_jsonl(
				history_path,
				{
					"event": "training",
					"step": step,
					"epoch": epoch,
					"training_loss": sum(microbatch_losses) / len(microbatch_losses),
					"learning_rate": learning_rate,
					"gradient_norm": gradient_norm,
					"tokens_processed": tokens_processed,
					"duration_seconds": elapsed,
					"tokens_per_second": tokens_processed / elapsed if elapsed > 0 else None,
					"gpu_memory_bytes": _device_memory_bytes(device),
					"gpu_reserved_memory_bytes": _device_reserved_memory_bytes(device),
					"process_peak_rss_bytes": _process_peak_rss_bytes(),
					"timestamp": time.time(),
				},
			)
		if should_validate or step % config.save_every == 0 or step == total_steps:
			verify_prepared_approvals(
				dataset_manifest,
				purpose="foundation_model_pretraining",
				purpose_snapshot=training_approval_snapshot,
			)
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
