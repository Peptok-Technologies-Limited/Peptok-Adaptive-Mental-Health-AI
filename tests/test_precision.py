from pathlib import Path

import pytest
import torch

from pamha_core.configs import ModelConfig, TrainingConfig
from pamha_core.training.precision import precision_settings


def test_fp32_precision_settings_work_on_cpu():
	assert precision_settings("fp32", torch.device("cpu")) == (torch.float32, False, False)


@pytest.mark.parametrize("precision", ["fp16", "bf16"])
def test_mixed_precision_requires_cuda(precision):
	with pytest.raises(ValueError, match="requires a CUDA device"):
		precision_settings(precision, torch.device("cpu"))


def test_training_config_validates_precision():
	model = ModelConfig(vocab_size=259, context_length=8, width=16, layers=1, heads=2)
	assert TrainingConfig(model=model, precision="bf16").precision == "bf16"
	with pytest.raises(ValueError, match="precision must be"):
		TrainingConfig(model=model, precision="fp8")
	assert TrainingConfig.from_json(Path("configs/default.json")).precision == "fp32"
	epoch_config = TrainingConfig(model=model, steps=None, epochs=3, gradient_clip_norm=0.5)
	assert epoch_config.epochs == 3
	assert epoch_config.lr_schedule == "cosine"
	with pytest.raises(ValueError, match="exactly one"):
		TrainingConfig(model=model, steps=None)
	with pytest.raises(ValueError, match="exactly one"):
		TrainingConfig(model=model, steps=3, epochs=2)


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
