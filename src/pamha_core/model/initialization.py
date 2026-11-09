from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

import torch

from ..configs import ModelConfig
from .transformer import PAMHACore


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
