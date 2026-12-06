import sys

from .benchmark import (
	benchmark_inference_profile,
	benchmark_model_profiles,
	benchmark_precisions,
	benchmark_training_paths,
)
from .checkpoint import (
	CheckpointManager,
	load_checkpoint,
	load_checkpoint_payload,
	load_model_for_inference,
	save_checkpoint,
	verify_checkpoint,
)
from .data import CausalLanguageDataset, read_split_documents
from .precision import precision_settings, resolve_precision_settings
from .pretraining import trainer as _pretraining_trainer
from .qualification import ModelAcceptancePolicy, build_qualification_report

sys.modules[f"{__name__}.trainer"] = _pretraining_trainer
trainer = _pretraining_trainer
from .trainer import train

__all__ = [
	"CausalLanguageDataset",
	"CheckpointManager",
	"ModelAcceptancePolicy",
	"benchmark_inference_profile",
	"benchmark_model_profiles",
	"benchmark_precisions",
	"benchmark_training_paths",
	"build_qualification_report",
	"load_checkpoint",
	"load_checkpoint_payload",
	"load_model_for_inference",
	"precision_settings",
	"resolve_precision_settings",
	"read_split_documents",
	"save_checkpoint",
	"train",
	"verify_checkpoint",
]