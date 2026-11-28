from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import torch

from ..configs import ModelConfig
from .transformer import PAMHACore


@dataclass(frozen=True)
class PretrainedCheckpointProvenance:
	checkpoint_sha256: str
	checkpoint_identity: str
	dataset_version: str
	dataset_identity: str
	dataset_manifest_sha256: str
	tokenizer_version: str
	dataset_dir: Path
	training_approval_snapshot: dict[str, Any]

	def to_dict(self) -> dict[str, str]:
		return {
			"checkpoint_sha256": self.checkpoint_sha256,
			"checkpoint_identity": self.checkpoint_identity,
			"dataset_version": self.dataset_version,
			"dataset_identity": self.dataset_identity,
			"dataset_manifest_sha256": self.dataset_manifest_sha256,
			"tokenizer_version": self.tokenizer_version,
		}


def load_pretrained_checkpoint(
	model: PAMHACore,
	checkpoint_path: Path,
) -> PretrainedCheckpointProvenance:
	"""Load compatible weights from a signed PAMHA run with active source approvals."""
	from ..data.preparation import (
		verify_prepared_approvals,
		verify_prepared_dataset_manifest,
	)
	from ..training.checkpoint import (
		CHECKPOINT_FORMAT_VERSION,
		load_checkpoint_payload,
		verify_checkpoint,
	)

	checkpoint_path = checkpoint_path.resolve(strict=True)
	checkpoint = load_checkpoint_payload(checkpoint_path)
	if checkpoint.get("format_version") != CHECKPOINT_FORMAT_VERSION:
		raise ValueError("Pretrained initialization requires a signed current-format PAMHA checkpoint")
	step = checkpoint.get("step")
	if isinstance(step, bool) or not isinstance(step, int) or step < 1:
		raise ValueError("Pretrained initialization requires a checkpoint with completed training steps")
	if checkpoint.get("config") != model.config.__dict__:
		raise ValueError("Pretrained checkpoint architecture does not match the configured model")
	run_manifest = checkpoint.get("run_manifest")
	identity = checkpoint.get("identity")
	if (
		not isinstance(identity, str)
		or not re.fullmatch(r"[0-9a-f]{64}", identity)
		or not isinstance(run_manifest, dict)
		or run_manifest.get("identity") != identity
	):
		raise ValueError("Pretrained checkpoint has no valid training-run provenance")

	dataset_dir = next(
		(
			parent for parent in (checkpoint_path.parent, *checkpoint_path.parents)
			if (parent / "dataset_manifest.json").is_file()
		),
		None,
	)
	if dataset_dir is None:
		raise ValueError("Pretrained checkpoint has no adjacent prepared-dataset manifest")
	dataset_manifest = verify_prepared_dataset_manifest(
		dataset_dir / "dataset_manifest.json",
	)
	if (
		run_manifest.get("dataset_version") != dataset_manifest.get("dataset_version")
		or run_manifest.get("dataset_identity") != dataset_manifest.get("dataset_identity")
		or run_manifest.get("dataset_manifest_sha256") != dataset_manifest.get("manifest_sha256")
		or checkpoint.get("dataset_version") != dataset_manifest.get("dataset_version")
	):
		raise ValueError("Pretrained checkpoint dataset provenance does not match its manifest")
	approval_snapshot = run_manifest.get("training_approval_snapshot")
	if not isinstance(approval_snapshot, dict):
		raise ValueError("Pretrained checkpoint is missing its training approval snapshot")
	verify_prepared_approvals(
		dataset_manifest,
		purpose="foundation_model_pretraining",
		purpose_snapshot=approval_snapshot,
	)

	tokenizer = checkpoint.get("tokenizer")
	if (
		not isinstance(tokenizer, dict)
		or not isinstance(tokenizer.get("version"), str)
		or not isinstance(tokenizer.get("metadata"), dict)
		or tokenizer["metadata"] != run_manifest.get("tokenizer")
		or not isinstance(tokenizer.get("files"), dict)
		or not tokenizer["files"]
	):
		raise ValueError("Pretrained checkpoint is missing tokenizer version metadata")
	dataset_root = dataset_dir.resolve()
	for relative, expected_hash in tokenizer["files"].items():
		if not isinstance(relative, str):
			raise ValueError("Pretrained checkpoint has invalid tokenizer asset metadata")
		asset = (dataset_root / relative).resolve()
		if (
			not isinstance(expected_hash, str)
			or not re.fullmatch(r"[0-9a-f]{64}", expected_hash)
			or not asset.is_relative_to(dataset_root)
			or not asset.is_file()
		):
			raise ValueError(f"Pretrained checkpoint has invalid tokenizer asset metadata: {relative}")
		digest = hashlib.sha256()
		with asset.open("rb") as stream:
			for chunk in iter(lambda: stream.read(1024 * 1024), b""):
				digest.update(chunk)
		if digest.hexdigest() != expected_hash:
			raise ValueError(f"Pretrained checkpoint tokenizer asset checksum mismatch: {relative}")
	state_dict = checkpoint.get("model")
	if not isinstance(state_dict, dict):
		raise ValueError("Pretrained checkpoint is missing model weights")
	try:
		model.load_state_dict(state_dict, strict=True)
	except (RuntimeError, TypeError, ValueError) as exc:
		raise ValueError(f"Pretrained checkpoint weights are incompatible: {exc}") from exc

	return PretrainedCheckpointProvenance(
		checkpoint_sha256=verify_checkpoint(checkpoint_path),
		checkpoint_identity=identity,
		dataset_version=dataset_manifest["dataset_version"],
		dataset_identity=dataset_manifest["dataset_identity"],
		dataset_manifest_sha256=dataset_manifest["manifest_sha256"],
		tokenizer_version=tokenizer["version"],
		dataset_dir=dataset_dir,
		training_approval_snapshot=approval_snapshot,
	)


def initialize_model(
	config: ModelConfig,
	seed: int,
	device: str | torch.device = "cpu",
) -> PAMHACore:
	if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
		raise ValueError("seed must be a non-negative integer")
	with torch.random.fork_rng(devices=[]):
		torch.manual_seed(seed)
		model = PAMHACore(config)
	return model.to(torch.device(device))


def initialization_report(model: PAMHACore, seed: int) -> dict[str, Any]:
	parameters = list(model.named_parameters())
	weights = [(name, parameter) for name, parameter in parameters if not name.endswith(".bias")]
	finite = all(bool(torch.isfinite(parameter).all()) for _, parameter in parameters)
	random_variation = all(
		parameter.numel() > 1 and bool(parameter.detach().std(unbiased=False) > 0)
		for _, parameter in weights
	)
	tied = model.lm_head.weight is model.token_embedding.weight
	if not finite or not random_variation or not tied:
		raise ValueError("Model initialization verification failed")
	parameter_count = sum(parameter.numel() for _, parameter in parameters)
	parameter_bytes = sum(parameter.numel() * parameter.element_size() for _, parameter in parameters)
	return {
		"architecture": "pamha_core.decoder_transformer",
		"initialization": "normal_random_weights_zero_biases_randomized_norm_scales",
		"seed": seed,
		"pretrained_weights_used": False,
		"parameter_count": parameter_count,
		"trainable_parameter_count": parameter_count,
		"parameter_storage_bytes": parameter_bytes,
		"estimated_fp32_adamw_parameter_and_optimizer_bytes": parameter_count * 16,
		"weights_finite": finite,
		"weight_tensors_have_random_variation": random_variation,
		"input_output_embeddings_tied": tied,
		"model_config": asdict(model.config),
	}


def save_initialized_model(
	output: Path,
	config: ModelConfig,
	seed: int,
	device: str | torch.device = "cpu",
) -> dict[str, Any]:
	output = output.resolve()
	output.mkdir(parents=True, exist_ok=False)
	model = initialize_model(config, seed, device)
	report = initialization_report(model, seed)
	checkpoint_path = output / "model.pt"
	fd, temporary_name = tempfile.mkstemp(
		prefix=".model.", suffix=".tmp", dir=output,
	)
	os.close(fd)
	try:
		torch.save(model.state_dict(), temporary_name)
		os.replace(temporary_name, checkpoint_path)
	finally:
		if os.path.exists(temporary_name):
			os.unlink(temporary_name)
	(output / "model_config.json").write_text(
		json.dumps(config.__dict__, indent=2, sort_keys=True) + "\n", encoding="utf-8")
	(output / "initialization_report.json").write_text(
		json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
	return report
