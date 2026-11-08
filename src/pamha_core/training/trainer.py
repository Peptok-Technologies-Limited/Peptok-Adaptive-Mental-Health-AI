from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import random
import shutil
import time

import torch

from .. import __version__
from ..configs import TrainingConfig
from ..data.preparation import verify_prepared_dataset
from ..evaluation import evaluate
from ..model import PAMHACore
from ..tokenizer import load_tokenizer
from .checkpoint import load_checkpoint, save_checkpoint
from .precision import precision_settings


def _identity(config: TrainingConfig, dataset_manifest: dict, tokenizer_metadata: dict) -> str:
	payload = {"config": config.to_dict(), "dataset_version": dataset_manifest["dataset_version"],
			   "dataset_identity": dataset_manifest["dataset_identity"],
			   "dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
			   "tokenizer": tokenizer_metadata}
	encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
	return hashlib.sha256(encoded).hexdigest()


def train(dataset_dir: Path, output: Path, config: TrainingConfig,
		  resume: bool = False, force_cpu: bool = False) -> None:
	dataset_dir = dataset_dir.resolve(strict=True)
	dataset_manifest = verify_prepared_dataset(dataset_dir)
	prepared_validation_fraction = dataset_manifest["processing_configuration"]["validation_fraction"]
	if not math.isclose(config.validation_fraction, prepared_validation_fraction, rel_tol=0, abs_tol=1e-12):
		raise ValueError("Training config validation_fraction must match the prepared dataset split")
	try:
		from datasets import load_dataset
	except ImportError as exc:
		raise RuntimeError("Install pamha-core[corpus] to load prepared Hugging Face Datasets") from exc
	dataset_splits = load_dataset("json", data_files={
		name: str(dataset_dir / f"{name}.jsonl") for name in ("train", "validation", "test")
	})
	tokenizer = load_tokenizer(dataset_dir / "tokenizer")
	train_ids = torch.tensor([
		token for text in dataset_splits["train"]["text"] for token in tokenizer.encode(text)
	], dtype=torch.long)
	validation_ids = torch.tensor([
		token for text in dataset_splits["validation"]["text"] for token in tokenizer.encode(text)
	], dtype=torch.long)
	tokenizer_metadata = json.loads((dataset_dir / "tokenizer" / "tokenizer.json").read_text(encoding="utf-8"))
	requested_vocab_size = tokenizer_metadata.get("requested_vocab_size")
	if not isinstance(requested_vocab_size, int):
		raise ValueError("Prepared tokenizer is missing requested_vocab_size metadata")
	config.model.vocab_size = tokenizer.vocab_size
	if len(train_ids) <= config.model.context_length or len(validation_ids) <= config.model.context_length:
		raise ValueError("Prepared train/validation splits are too small for the configured context length")
	seed = config.seed
	random.seed(seed)
	torch.manual_seed(seed)
	if torch.cuda.is_available():
		torch.cuda.manual_seed_all(seed)
	output.mkdir(parents=True, exist_ok=True)
	checkpoint_path = output / "checkpoint.pt"
	if resume and not checkpoint_path.is_file():
		raise FileNotFoundError(f"Cannot resume; checkpoint not found: {checkpoint_path}")
	if not resume and checkpoint_path.exists():
		raise FileExistsError(f"Checkpoint already exists; use --resume or choose another output: {checkpoint_path}")
	device = torch.device("cuda" if torch.cuda.is_available() and not force_cpu else "cpu")
	autocast_dtype, autocast_enabled, scaler_enabled = precision_settings(config.precision, device)
	model = PAMHACore(config.model).to(device)
	optimizer = torch.optim.AdamW(model.parameters(), lr=config.lr, weight_decay=config.weight_decay)
	scaler = torch.cuda.amp.GradScaler(enabled=scaler_enabled)
	run_manifest = {
		"dataset_version": dataset_manifest["dataset_version"],
		"dataset_identity": dataset_manifest["dataset_identity"],
		"dataset_manifest_sha256": dataset_manifest["manifest_sha256"],
		"config": config.to_dict(), "tokenizer": tokenizer_metadata,
		"tokenizer_requested_vocab_size": requested_vocab_size, "seed": seed,
		"pamha_core_version": __version__,
	}
	identity = _identity(config, dataset_manifest, tokenizer_metadata)
	start_step = 0
	if resume:
		start_step = load_checkpoint(checkpoint_path, identity, model, optimizer, scaler, device)
		if start_step >= config.steps:
			print(f"Checkpoint already reached configured step {start_step}.")
			return
	shutil.copy2(dataset_dir / "tokenizer" / "tokenizer.json", output / "tokenizer.json")
	shutil.copy2(dataset_dir / "tokenizer" / "tokenizer.model", output / "tokenizer.model")
	shutil.copy2(dataset_dir / "dataset_manifest.json", output / "dataset_manifest.json")
	(output / "run_manifest.json").write_text(json.dumps({**run_manifest, "identity": identity},
																	 indent=2), encoding="utf-8")
	print(f"device={device} parameters={sum(p.numel() for p in model.parameters()):,} "
		  f"precision={config.precision} train_tokens={len(train_ids):,} "
		  f"validation_tokens={len(validation_ids):,}")
	start = time.time()
	model.train()
	for step in range(start_step + 1, config.steps + 1):
		warm = min(1.0, step / max(1, config.warmup_steps))
		progress = max(0.0, (step - config.warmup_steps) / max(1, config.steps - config.warmup_steps))
		lr = config.lr * warm * (0.1 + 0.9 * 0.5 * (1 + math.cos(math.pi * progress)))
		for group in optimizer.param_groups:
			group["lr"] = lr
		optimizer.zero_grad(set_to_none=True)
		for _ in range(config.accumulation):
			starts = torch.randint(0, len(train_ids) - config.model.context_length,
								   (config.batch_size,))
			x = torch.stack([train_ids[i:i + config.model.context_length] for i in starts]).to(device)
			y = torch.stack([train_ids[i + 1:i + config.model.context_length + 1] for i in starts]).to(device)
			with torch.autocast(device_type=device.type, dtype=autocast_dtype,
							enabled=autocast_enabled):
				_, loss = model(x, y)
				loss = loss / config.accumulation
			scaler.scale(loss).backward()
		scaler.unscale_(optimizer)
		torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
		scaler.step(optimizer)
		scaler.update()
		if step == 1 or step % config.log_every == 0 or step == config.steps:
			val_loss = evaluate(model, validation_ids, config.batch_size, device, config.eval_batches)
			print(f"step={step} train_loss={loss.item() * config.accumulation:.4f} "
				  f"val_loss={val_loss:.4f} lr={lr:.2e}")
		if step % config.save_every == 0 or step == config.steps:
			save_checkpoint(checkpoint_path, model, optimizer, scaler, step,
							identity, run_manifest, seed)
	print(f"Finished through step {config.steps} in {time.time() - start:.1f}s; checkpoint: {checkpoint_path}")