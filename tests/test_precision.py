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
