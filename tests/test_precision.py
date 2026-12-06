from pathlib import Path

import pytest
import torch

from pamha_core.configs import ModelConfig, TrainingConfig
from pamha_core.model import PAMHACore
from pamha_core.training import benchmark_training_paths
from pamha_core.training.benchmark import _precision_training_step
from pamha_core.training.precision import (
	create_grad_scaler,
	precision_settings,
	resolve_precision_settings,
)


def test_fp32_precision_settings_work_on_cpu():
	assert precision_settings("fp32", torch.device("cpu")) == (torch.float32, False, False)


def test_precision_benchmark_step_updates_model_on_cpu():
	model = PAMHACore(
		ModelConfig(vocab_size=32, context_length=4, width=8, layers=1, heads=2)
	)
	inputs = torch.randint(0, 32, (1, 4))
	targets = torch.randint(0, 32, (1, 4))
	optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3)
	scaler = create_grad_scaler(enabled=False)
	before = model.token_embedding.weight.detach().clone()

	_precision_training_step(
		model,
		optimizer,
		scaler,
		inputs,
		targets,
		device_type="cpu",
		dtype=torch.float32,
		autocast_enabled=False,
	)

	assert not torch.equal(before, model.token_embedding.weight)


@pytest.mark.parametrize("precision", ["fp16", "bf16"])
def test_mixed_precision_requires_cuda(precision):
	with pytest.raises(ValueError, match="requires a CUDA device"):
		precision_settings(precision, torch.device("cpu"))


@pytest.mark.parametrize("precision", ["fp16", "bf16"])
def test_mixed_precision_falls_back_to_fp32_when_requested(precision):
	assert resolve_precision_settings(precision, torch.device("cpu")) == (
		torch.float32, False, False, "fp32",
	)
	with pytest.raises(ValueError, match="requires a CUDA device"):
		resolve_precision_settings(precision, torch.device("cpu"), fallback="error")


@pytest.mark.skipif(not torch.cuda.is_available(), reason="CUDA smoke test requires an available GPU")
@pytest.mark.parametrize("precision", ["fp16", "bf16"])
def test_cuda_mixed_precision_forward_backward_smoke(precision):
	from pamha_core.model import PAMHACore
	from pamha_core.training.precision import create_grad_scaler

	device = torch.device("cuda")
	try:
		dtype, autocast_enabled, scaler_enabled, _ = resolve_precision_settings(
			precision, device,
		)
	except ValueError as exc:
		pytest.skip(str(exc))
	model = PAMHACore(
		ModelConfig(vocab_size=32, context_length=8, width=16, layers=1, heads=2)
	).to(device)
	inputs = torch.randint(0, 32, (2, 8), device=device)
	optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3)
	scaler = create_grad_scaler(enabled=scaler_enabled)
	optimizer.zero_grad(set_to_none=True)
	with torch.autocast("cuda", dtype=dtype, enabled=autocast_enabled):
		_, loss = model(inputs, inputs)
	assert loss is not None and torch.isfinite(loss)
	scaler.scale(loss).backward()
	scaler.step(optimizer)
	scaler.update()
	assert torch.cuda.max_memory_allocated(device) > 0


def test_training_config_validates_precision():
	model = ModelConfig(vocab_size=259, context_length=8, width=16, layers=1, heads=2)
	assert TrainingConfig(model=model, precision="bf16").precision == "bf16"
	with pytest.raises(ValueError, match="precision must be"):
		TrainingConfig(model=model, precision="fp8")
	assert TrainingConfig(model=model, dataloader_workers=2, pin_memory=True).prefetch_factor == 2
	with pytest.raises(ValueError, match="dataloader_workers"):
		TrainingConfig(model=model, dataloader_workers=-1)
	with pytest.raises(ValueError, match="prefetch_factor"):
		TrainingConfig(model=model, prefetch_factor=0)
	with pytest.raises(ValueError, match="checkpoint_retention"):
		TrainingConfig(model=model, checkpoint_retention=0)
	assert TrainingConfig(model=model).validate_model_parameter_count() == (
		model.trainable_parameter_count
	)
	assert TrainingConfig.from_json(Path("configs/default.json")).precision == "fp32"
	epoch_config = TrainingConfig(model=model, steps=None, epochs=3, gradient_clip_norm=0.5)
	assert epoch_config.epochs == 3
	assert epoch_config.lr_schedule == "cosine"
	with pytest.raises(ValueError, match="exactly one"):
		TrainingConfig(model=model, steps=None)
	with pytest.raises(ValueError, match="exactly one"):
		TrainingConfig(model=model, steps=3, epochs=2)


def test_default_compute_options_preserve_legacy_run_identity():
	model = ModelConfig(vocab_size=259, context_length=8, width=16, layers=1, heads=2)
	config = TrainingConfig(model=model)
	assert "dataloader_workers" not in config.identity_dict()
	assert "activation_checkpointing" not in config.identity_dict()
	assert config.to_dict()["dataloader_workers"] == 0
	config.dataloader_workers = 2
	assert config.identity_dict()["dataloader_workers"] == 2


def test_synthetic_training_benchmark_reports_comparable_throughput():
	model = ModelConfig(
		vocab_size=32, context_length=4, width=8, layers=1, heads=2, dropout=0,
	)
	result = benchmark_training_paths(
		model, batch_size=1, accumulation=1, warmup_steps=0, steps=1, device="cpu",
		repeats=1,
	)
	assert result["configuration"]["synthetic_data"] is True
	assert "tokens_per_second_change_percent" in result
	for path in ("baseline", "hardened"):
		assert result[path]["steps_per_second"] > 0
		assert result[path]["tokens_per_second"] > 0


@pytest.mark.parametrize(
	"kwargs",
	[
		{"vocab_size": True},
		{"context_length": 8.5},
		{"width": 0},
		{"heads": 0},
		{"dropout": float("nan")},
	],
)
def test_model_config_rejects_invalid_dimensions_and_dropout(kwargs):
	values = {"vocab_size": 259, "context_length": 8, "width": 16, "layers": 1, "heads": 2}
	values.update(kwargs)
	with pytest.raises(ValueError):
		ModelConfig(**values)
