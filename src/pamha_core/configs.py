from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Any


@dataclass
class ModelConfig:
	vocab_size: int = 259
	context_length: int = 256
	width: int = 384
	layers: int = 6
	heads: int = 6
	dropout: float = 0.1

	def __post_init__(self) -> None:
		if min(self.vocab_size, self.context_length, self.width, self.layers, self.heads) < 1:
			raise ValueError("model dimensions must be positive")
		if self.width % self.heads:
			raise ValueError("width must be divisible by heads")
		if not 0 <= self.dropout < 1:
			raise ValueError("dropout must be in [0, 1)")


@dataclass
class TrainingConfig:
	model: ModelConfig
	steps: int = 1000
	batch_size: int = 16
	accumulation: int = 1
	lr: float = 3e-4
	weight_decay: float = 0.1
	warmup_steps: int = 100
	validation_fraction: float = 0.05
	eval_batches: int = 20
	log_every: int = 50
	save_every: int = 500
	seed: int = 42
	precision: str = "fp32"

	def __post_init__(self) -> None:
		if min(self.steps, self.batch_size, self.accumulation, self.eval_batches,
			   self.log_every, self.save_every) < 1:
			raise ValueError("training counts must be positive")
		if self.lr <= 0 or self.weight_decay < 0:
			raise ValueError("lr must be positive and weight_decay non-negative")
		if not 0 < self.validation_fraction < 1:
			raise ValueError("validation_fraction must be between 0 and 1")
		if self.precision not in ("fp32", "fp16", "bf16"):
			raise ValueError("precision must be one of: fp32, fp16, bf16")

	@classmethod
	def from_json(cls, path: Path) -> "TrainingConfig":
		data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
		data["model"] = ModelConfig(**data["model"])
		return cls(**data)

	def to_dict(self) -> dict[str, Any]:
		return asdict(self)