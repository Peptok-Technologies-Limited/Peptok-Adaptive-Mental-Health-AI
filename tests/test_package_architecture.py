from importlib import import_module
from pathlib import Path

from pamha_core.configs import ModelConfig
from pamha_core.model import PAMHACore


def test_architecture_package_boundaries_are_importable():
	root = Path(__file__).parents[1]
	packages = (
		"src/pamha_core/model/architecture",
		"src/pamha_core/model/attention",
		"src/pamha_core/model/embeddings",
		"src/pamha_core/model/transformer",
		"src/pamha_core/data/acquisition",
		"src/pamha_core/data/governance",
		"src/pamha_core/data/registry",
		"src/pamha_core/data/preparation",
		"src/pamha_core/training/pretraining",
		"src/pamha_core/training/domain_adaptation",
		"src/pamha_core/training/fine_tuning",
		"src/pamha_core/training/checkpoint",
		"src/pamha_core/evaluation/language",
		"src/pamha_core/evaluation/mental_health",
		"src/pamha_core/evaluation/safety",
		"src/pamha_core/evaluation/benchmarking",
		"src/pamha_core/alignment",
		"src/pamha_core/inference",
		"src/pamha_core/safety",
		"configs/model",
		"configs/tokenizer",
		"configs/datasets",
		"configs/training",
		"configs/evaluation",
		"configs/safety",
		"data",
		"checkpoints",
		"experiments",
		"docs/architecture",
		"tests",
	)
	assert all((root / package).is_dir() for package in packages)

	for module in (
		"pamha_core.model.architecture",
		"pamha_core.model.attention",
		"pamha_core.model.embeddings",
		"pamha_core.model.transformer",
		"pamha_core.data.acquisition",
		"pamha_core.data.governance",
		"pamha_core.data.registry",
		"pamha_core.data.preparation",
		"pamha_core.training.domain_adaptation",
		"pamha_core.training.fine_tuning",
		"pamha_core.evaluation.language",
		"pamha_core.evaluation.mental_health",
		"pamha_core.evaluation.safety",
		"pamha_core.evaluation.benchmarking",
		"pamha_core.alignment",
		"pamha_core.safety",
	):
		import_module(module)


def test_legacy_training_path_is_same_module_and_model_parameters_keep_names():
	legacy_trainer = import_module("pamha_core.training.trainer")
	pretraining_trainer = import_module("pamha_core.training.pretraining.trainer")
	assert legacy_trainer is pretraining_trainer

	model = PAMHACore(
		ModelConfig(
			vocab_size=16,
			context_length=8,
			width=8,
			layers=1,
			heads=2,
			feed_forward_dim=16,
		)
	)
	assert "token_embedding.weight" in model.state_dict()
	assert "position_embedding.weight" in model.state_dict()
