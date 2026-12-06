from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ModelConfig:
	vocab_size: int = 21255
	context_length: int = 512
	width: int = 1280
	layers: int = 24
	heads: int = 20
	dropout: float = 0.1
	feed_forward_dim: int | None = 5120
	activation: str = "gelu"
	normalization: str = "layernorm"
	positional_encoding: str = "learned"

	def __post_init__(self) -> None:
		for name in ("vocab_size", "context_length", "width", "layers", "heads"):
			value = getattr(self, name)
			if isinstance(value, bool) or not isinstance(value, int):
				raise ValueError(f"{name} must be an integer")
		if min(self.vocab_size, self.context_length, self.width, self.layers, self.heads) < 1:
			raise ValueError("model dimensions must be positive")
		if self.feed_forward_dim is not None and (
			isinstance(self.feed_forward_dim, bool)
			or not isinstance(self.feed_forward_dim, int)
			or self.feed_forward_dim < 1
		):
			raise ValueError("feed_forward_dim must be a positive integer or None")
		if self.width % self.heads:
			raise ValueError("width must be divisible by heads")
		if self.positional_encoding not in ("learned", "rotary"):
			raise ValueError("positional_encoding must be 'learned' or 'rotary'")
		if self.positional_encoding == "rotary" and (self.width // self.heads) % 2:
			raise ValueError("rotary positional encoding requires an even attention head dimension")
		if self.activation not in ("gelu", "relu", "silu"):
			raise ValueError("activation must be one of: gelu, relu, silu")
		if self.normalization not in ("layernorm", "rmsnorm"):
			raise ValueError("normalization must be 'layernorm' or 'rmsnorm'")
		if isinstance(self.dropout, bool) or not isinstance(self.dropout, (int, float)):
			raise ValueError("dropout must be numeric")
		if not math.isfinite(self.dropout) or not 0 <= self.dropout < 1:
			raise ValueError("dropout must be in [0, 1)")

	@property
	def resolved_feed_forward_dim(self) -> int:
		return self.feed_forward_dim or 4 * self.width

	@property
	def trainable_parameter_count(self) -> int:
		norm_parameters_per_layer = 4 if self.normalization == "layernorm" else 2
		final_norm_parameters = 2 if self.normalization == "layernorm" else 1
		feed_forward_dim = self.resolved_feed_forward_dim
		layer_parameters = (
			4 * self.width * self.width
			+ 2 * self.width * feed_forward_dim
			+ feed_forward_dim
			+ (1 + norm_parameters_per_layer) * self.width
		)
		position_parameters = (
			self.context_length * self.width
			if self.positional_encoding == "learned"
			else 0
		)
		return (
			self.vocab_size * self.width
			+ position_parameters
			+ self.layers * layer_parameters
			+ final_norm_parameters * self.width
		)


@dataclass
class TrainingConfig:
	model: ModelConfig
	steps: int | None = 1000
	epochs: int | None = None
	batch_size: int = 16
	accumulation: int = 1
	lr: float = 3e-4
	weight_decay: float = 0.1
	warmup_steps: int = 100
	lr_schedule: str = "cosine"
	gradient_clip_norm: float = 1.0
	validation_fraction: float = 0.05
	eval_batches: int = 20
	log_every: int = 50
	validation_every: int | None = None
	save_every: int = 500
	seed: int = 42
	precision: str = "fp32"
	precision_fallback: str = "fp32"
	dataloader_workers: int = 0
	pin_memory: bool | None = None
	prefetch_factor: int = 2
	activation_checkpointing: bool = False
	oom_retries: int = 2
	checkpoint_retention: int | None = 3
	model_size_policy: ModelSizePolicy = field(default_factory=lambda: ModelSizePolicy())

	def __post_init__(self) -> None:
		if self.steps is not None and (
			isinstance(self.steps, bool) or not isinstance(self.steps, int) or self.steps < 1
		):
			raise ValueError("steps must be a positive integer or None")
		if self.epochs is not None and (
			isinstance(self.epochs, bool) or not isinstance(self.epochs, int) or self.epochs < 1
		):
			raise ValueError("epochs must be a positive integer or None")
		if (self.steps is None) == (self.epochs is None):
			raise ValueError("specify exactly one of steps or epochs")
		if min(self.batch_size, self.accumulation, self.eval_batches, self.log_every,
			   self.save_every) < 1:
			raise ValueError("training counts must be positive")
		if self.lr <= 0 or self.weight_decay < 0:
			raise ValueError("lr must be positive and weight_decay non-negative")
		if self.warmup_steps < 0:
			raise ValueError("warmup_steps must be non-negative")
		if self.lr_schedule not in ("cosine", "constant"):
			raise ValueError("lr_schedule must be 'cosine' or 'constant'")
		if (isinstance(self.gradient_clip_norm, bool)
			or not math.isfinite(self.gradient_clip_norm)
			or self.gradient_clip_norm <= 0):
			raise ValueError("gradient_clip_norm must be positive and finite")
		if self.validation_every is not None and self.validation_every < 1:
			raise ValueError("validation_every must be positive or None")
		if not 0 < self.validation_fraction < 1:
			raise ValueError("validation_fraction must be between 0 and 1")
		if self.precision not in ("fp32", "fp16", "bf16"):
			raise ValueError("precision must be one of: fp32, fp16, bf16")
		if self.precision_fallback not in ("fp32", "error"):
			raise ValueError("precision_fallback must be 'fp32' or 'error'")
		if (
			isinstance(self.dataloader_workers, bool)
			or not isinstance(self.dataloader_workers, int)
			or self.dataloader_workers < 0
		):
			raise ValueError("dataloader_workers must be a non-negative integer")
		if self.pin_memory is not None and not isinstance(self.pin_memory, bool):
			raise ValueError("pin_memory must be a boolean or None")
		if (
			isinstance(self.prefetch_factor, bool)
			or not isinstance(self.prefetch_factor, int)
			or self.prefetch_factor < 1
		):
			raise ValueError("prefetch_factor must be a positive integer")
		if not isinstance(self.activation_checkpointing, bool):
			raise ValueError("activation_checkpointing must be a boolean")
		if isinstance(self.oom_retries, bool) or not isinstance(self.oom_retries, int) or self.oom_retries < 0:
			raise ValueError("oom_retries must be a non-negative integer")
		if self.checkpoint_retention is not None and (
			isinstance(self.checkpoint_retention, bool)
			or not isinstance(self.checkpoint_retention, int)
			or self.checkpoint_retention < 1
		):
			raise ValueError("checkpoint_retention must be a positive integer or None")
		if not isinstance(self.model_size_policy, ModelSizePolicy):
			raise ValueError("model_size_policy must be a ModelSizePolicy")

	def validate_model_parameter_count(self) -> int:
		parameter_count = self.model.trainable_parameter_count
		self.model_size_policy.validate(parameter_count)
		return parameter_count

	@classmethod
	def from_json(cls, path: Path) -> TrainingConfig:
		data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
		data["model"] = ModelConfig(**data["model"])
		policy_data = data.pop("model_size_policy", None)
		legacy_minimum = data.pop("minimum_trainable_parameters", None)
		legacy_maximum = data.pop("maximum_trainable_parameters", None)
		data.pop("allow_subminimum_for_testing", None)
		if policy_data is not None and (
			legacy_minimum is not None or legacy_maximum is not None
		):
			raise ValueError(
				"Use model_size_policy or legacy parameter bounds, not both"
			)
		if policy_data is None:
			policy_data = {}
			if legacy_minimum is not None:
				policy_data["minimum_trainable_parameters"] = legacy_minimum
			if legacy_maximum is not None:
				policy_data["maximum_trainable_parameters"] = legacy_maximum
		if not isinstance(policy_data, dict):
			raise ValueError("model_size_policy must be an object")
		data["model_size_policy"] = ModelSizePolicy(**policy_data)
		return cls(**data)

	def to_dict(self) -> dict[str, Any]:
		return asdict(self)

	def identity_dict(self) -> dict[str, Any]:
		"""Keep default resource settings from invalidating legacy run identities."""
		data = self.to_dict()
		legacy_defaults = {
			"precision_fallback": "fp32",
			"dataloader_workers": 0,
			"pin_memory": None,
			"prefetch_factor": 2,
			"activation_checkpointing": False,
			"oom_retries": 2,
			"checkpoint_retention": 3,
		}
		for name, default in legacy_defaults.items():
			if data[name] == default:
				del data[name]
		return data


@dataclass(frozen=True)
class ModelSizePolicy:
	"""Configurable inclusive bounds for a training model's trainable parameters."""

	minimum_trainable_parameters: int = 1
	maximum_trainable_parameters: int | None = None

	def __post_init__(self) -> None:
		if (
			isinstance(self.minimum_trainable_parameters, bool)
			or not isinstance(self.minimum_trainable_parameters, int)
			or self.minimum_trainable_parameters < 1
		):
			raise ValueError("minimum_trainable_parameters must be a positive integer")
		if self.maximum_trainable_parameters is not None and (
			isinstance(self.maximum_trainable_parameters, bool)
			or not isinstance(self.maximum_trainable_parameters, int)
			or self.maximum_trainable_parameters < self.minimum_trainable_parameters
		):
			raise ValueError(
				"maximum_trainable_parameters must be an integer greater than or equal "
				"to minimum_trainable_parameters"
			)

	def validate(self, parameter_count: int) -> None:
		if parameter_count < self.minimum_trainable_parameters:
			raise ValueError(
				f"Model has {parameter_count:,} trainable parameters; "
				f"the configured minimum is {self.minimum_trainable_parameters:,}"
			)
		if (
			self.maximum_trainable_parameters is not None
			and parameter_count > self.maximum_trainable_parameters
		):
			raise ValueError(
				f"Model has {parameter_count:,} trainable parameters; "
				f"the configured maximum is {self.maximum_trainable_parameters:,}"
			)