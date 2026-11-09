from __future__ import annotations

import hashlib
import json
import math
import os
import random
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

import torch

from .. import __version__
from ..configs import TrainingConfig
from ..data.preparation import verify_prepared_dataset
from ..model import PAMHACore
from ..tokenizer import load_tokenizer
from .checkpoint import load_checkpoint, save_checkpoint
from .data import CausalLanguageDataset, read_split_documents
from .precision import create_grad_scaler, precision_settings


def _identity(config: TrainingConfig, dataset_manifest: dict, tokenizer_metadata: dict) -> str:
	payload = {
		"config": config.to_dict(),
		"dataset_version": dataset_manifest["dataset_version"],
		"dataset_identity": dataset_manifest["dataset_identity"],
		"dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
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


def _learning_rate(config: TrainingConfig, step: int, total_steps: int) -> float:
	if config.warmup_steps and step <= config.warmup_steps:
		return config.lr * step / config.warmup_steps
	if config.lr_schedule == "constant":
		return config.lr
	decay_steps = max(1, total_steps - config.warmup_steps)
	progress = min(1.0, max(0.0, (step - config.warmup_steps) / decay_steps))
	return config.lr * 0.5 * (1 + math.cos(math.pi * progress))


def _device_memory_bytes(device: torch.device) -> int | None:
	if device.type != "cuda":
		return None
	return torch.cuda.max_memory_allocated(device)


def train(
	dataset_dir: Path,
	output: Path,
	config: TrainingConfig,
	resume: bool = False,
	force_cpu: bool = False,
	tokenizer_dir: Path | None = None,
) -> None:
	dataset_dir = dataset_dir.resolve(strict=True)
	dataset_manifest = verify_prepared_dataset(dataset_dir)
	prepared_validation_fraction = dataset_manifest["processing_configuration"]["validation_fraction"]
	if not math.isclose(
		config.validation_fraction,
		prepared_validation_fraction,
		rel_tol=0,
		abs_tol=1e-12,
	):
		raise ValueError("Training config validation_fraction must match the prepared dataset split")

	train_documents = read_split_documents(dataset_dir / "train.jsonl")
	validation_documents = read_split_documents(dataset_dir / "validation.jsonl")
	selected_tokenizer_dir = (tokenizer_dir or dataset_dir / "tokenizer").resolve(strict=True)
	tokenizer_metadata = json.loads((selected_tokenizer_dir / "tokenizer.json").read_text(encoding="utf-8"))
	if tokenizer_dir is not None:
		from ..tokenizer.training import validate_tokenizer_for_dataset

		tokenizer_metadata = validate_tokenizer_for_dataset(selected_tokenizer_dir, dataset_dir)
	tokenizer = load_tokenizer(selected_tokenizer_dir)
	config.model.vocab_size = tokenizer.vocab_size
	train_data = CausalLanguageDataset(train_documents, tokenizer, config.model.context_length)
	validation_data = CausalLanguageDataset(validation_documents, tokenizer, config.model.context_length)
	if len(train_data) == 0:
		raise ValueError("Training split has no documents longer than the configured context length")
	if len(validation_data) == 0:
		raise ValueError("Validation split has no documents longer than the configured context length")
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
	optimizer = torch.optim.AdamW(model.parameters(), lr=config.lr, weight_decay=config.weight_decay)
	scaler = create_grad_scaler(enabled=scaler_enabled)
	run_manifest = {
		"dataset_version": dataset_manifest["dataset_version"],
		"dataset_identity": dataset_manifest["dataset_identity"],
		"dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
		"config": config.to_dict(),
		"tokenizer": tokenizer_metadata,
		"pamha_core_version": __version__,
		"total_steps": total_steps,
		"steps_per_epoch": steps_per_epoch,
		"training_window_count": len(train_data),
		"validation_window_count": len(validation_data),
		"discarded_short_train_documents": train_data.discarded_short_documents,
		"discarded_short_validation_documents": validation_data.discarded_short_documents,
		"test_split_used": False,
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
	if resume:
		if not checkpoint_path.is_file():
			raise FileNotFoundError(f"Cannot resume; checkpoint not found: {checkpoint_path}")
		manifest_path = output / "run_manifest.json"
		if not manifest_path.is_file():
			raise FileNotFoundError(f"Cannot resume; run manifest not found: {manifest_path}")
		previous_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
		if previous_manifest.get("identity") != identity:
			raise ValueError("Training run configuration or dataset identity changed since checkpoint")
	elif output.exists() and any(output.iterdir()):
		raise FileExistsError(f"Refusing to overwrite non-empty training output: {output}")
	output.mkdir(parents=True, exist_ok=True)

	start_step = 0
	tokens_processed = 0
	elapsed_before_resume = 0.0
	if resume:
		restored = load_checkpoint(
			checkpoint_path,
			identity,
			model,
			optimizer,
			scaler,
			device,
			return_training_state=True,
		)
		start_step, training_state = restored
		tokens_processed = int(training_state.get("tokens_processed", 0))
		elapsed_before_resume = float(training_state.get("elapsed_seconds", 0.0))
		if start_step >= total_steps:
			print(f"Checkpoint already reached configured step {start_step}.")
			return
		if device.type == "cuda":
			torch.cuda.reset_peak_memory_stats(device)
	elif device.type == "cuda":
		torch.cuda.reset_peak_memory_stats(device)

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
	_write_json(output / "run_manifest.json", run_manifest)
	history_path = output / "training_history.jsonl"
	checkpoint_history_path = output / "checkpoint_history.jsonl"
	if not resume:
		initial_validation = _evaluate_documents(
			model, validation_data, config.batch_size, config.eval_batches, device, seed
		)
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
		)

	print(
		f"device={device} parameters={sum(p.numel() for p in model.parameters()):,} "
		f"precision={config.precision} train_windows={len(train_data):,} "
		f"validation_windows={len(validation_data):,} steps={total_steps:,}"
	)
	start_time = time.monotonic()
	model.train()
	for step in range(start_step + 1, total_steps + 1):
		learning_rate = _learning_rate(config, step, total_steps)
		for group in optimizer.param_groups:
			group["lr"] = learning_rate
		optimizer.zero_grad(set_to_none=True)
		microbatch_losses = []
		for _ in range(config.accumulation):
			inputs, targets = train_data.batch(config.batch_size, device)
			with torch.autocast(device_type=device.type, dtype=autocast_dtype, enabled=autocast_enabled):
				_, loss = model(inputs, targets)
				if loss is None:
					raise RuntimeError("Model did not return loss for training targets")
				microbatch_losses.append(loss.detach().item())
				scaler.scale(loss / config.accumulation).backward()
		scaler.unscale_(optimizer)
		gradient_norm = torch.nn.utils.clip_grad_norm_(model.parameters(), config.gradient_clip_norm).item()
		scaler.step(optimizer)
		scaler.update()
		step_tokens = config.batch_size * config.accumulation * config.model.context_length
		tokens_processed += step_tokens
		elapsed = elapsed_before_resume + time.monotonic() - start_time
		epoch = step / steps_per_epoch

		should_validate = step % validation_every == 0 or step == total_steps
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
				"gpu_memory_bytes": _device_memory_bytes(device),
			}
			_append_jsonl(history_path, validation_record)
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
					"gpu_memory_bytes": _device_memory_bytes(device),
					"timestamp": time.time(),
				},
			)
		if step % config.save_every == 0 or step == total_steps:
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
			)
	print(
		f"Finished through step {total_steps} in "
		f"{elapsed_before_resume + time.monotonic() - start_time:.1f}s; checkpoint: {checkpoint_path}"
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
) -> None:
	save_checkpoint(
		path,
		model,
		optimizer,
		scaler,
		step,
		identity,
		run_manifest,
		seed,
		training_state={
			"tokens_processed": tokens_processed,
			"elapsed_seconds": elapsed_seconds,
		},
	)
	_append_jsonl(
		history_path,
		{
			"event": "checkpoint",
			"step": step,
			"path": str(path),
			"timestamp": time.time(),
			"tokens_processed": tokens_processed,
			"duration_seconds": elapsed_seconds,
		},
	)
