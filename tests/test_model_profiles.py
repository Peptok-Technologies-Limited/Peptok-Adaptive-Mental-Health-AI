import json
from pathlib import Path

import pytest
import torch

from pamha_core.configs import ModelConfig, ModelSizePolicy, TrainingConfig
from pamha_core.model import PAMHACore

ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize(
	("config_path", "expected_parameters"),
	[
		(ROOT / "configs" / "default.json", 500_000_000),
		(ROOT / "configs" / "model-small.json", 601_436_160),
		(ROOT / "configs" / "model-600m.json", 600_000_000),
		(ROOT / "configs" / "model-750m.json", 750_000_000),
		(ROOT / "configs" / "training" / "hardware-qualification-500m.json", 500_000_000),
	],
)
def test_configured_profiles_have_exact_trainable_parameter_counts(
	config_path, expected_parameters,
):
	config_data = json.loads(config_path.read_text(encoding="utf-8"))
	if "model" in config_data:
		training_config = TrainingConfig.from_json(config_path)
		config = training_config.model
		assert training_config.validate_model_parameter_count() == expected_parameters
	else:
		config = ModelConfig(**config_data)
	assert config.trainable_parameter_count == expected_parameters

	with torch.device("meta"):
		model = PAMHACore(config)
	assert sum(parameter.numel() for parameter in model.parameters()) == expected_parameters
	assert sum(
		parameter.numel() for parameter in model.parameters() if parameter.requires_grad
	) == expected_parameters


def test_default_training_config_accepts_configurable_parameter_sizes():
	config = TrainingConfig.from_json(ROOT / "configs" / "default.json")
	config.model.vocab_size = 512

	assert config.validate_model_parameter_count() == config.model.trainable_parameter_count


def test_training_config_rejects_invalid_parameter_floor():
	with pytest.raises(ValueError, match="minimum_trainable_parameters"):
		ModelSizePolicy(minimum_trainable_parameters=0)


def test_training_config_rejects_model_above_configured_maximum():
	model = ModelConfig(vocab_size=8, context_length=4, width=8, layers=1, heads=2)
	config = TrainingConfig(model=model, model_size_policy=ModelSizePolicy(
		minimum_trainable_parameters=1,
		maximum_trainable_parameters=model.trainable_parameter_count - 1,
	))
	with pytest.raises(ValueError, match="configured maximum"):
		config.validate_model_parameter_count()


def test_hardware_qualification_profile_keeps_explicit_500m_policy():
	config = TrainingConfig.from_json(
		ROOT / "configs" / "training" / "hardware-qualification-500m.json",
	)
	config.model.vocab_size = 512
	with pytest.raises(ValueError, match="configured minimum is 500,000,000"):
		config.validate_model_parameter_count()


def test_model_config_dataclass_default_is_500m_but_policy_is_not():
	assert ModelConfig().trainable_parameter_count == 500_000_000
	assert TrainingConfig(model=ModelConfig()).model_size_policy == ModelSizePolicy()
