"""Approved domain-adaptive causal language-model training."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import torch
import torch.nn.functional as F

from ..data import CausalLanguageDataset
from ..stages import train_approved_stage


def causal_lm_loss(logits: torch.Tensor, targets: torch.Tensor) -> torch.Tensor:
	if logits.ndim != 3 or targets.shape != logits.shape[:2]:
		raise ValueError("causal-LM logits and targets have incompatible shapes")
	return F.cross_entropy(logits.reshape(-1, logits.size(-1)), targets.reshape(-1))


def _dataset(
	records: list[dict[str, Any]],
	tokenizer: Any,
	context_length: int,
) -> CausalLanguageDataset:
	return CausalLanguageDataset(
		[record["text"] for record in records],
		tokenizer,
		context_length,
	)


def _collate(
	examples: Sequence[tuple[torch.Tensor, torch.Tensor]],
	device: torch.device,
) -> tuple[torch.Tensor, torch.Tensor]:
	return (
		torch.stack([inputs for inputs, _ in examples]).to(device),
		torch.stack([targets for _, targets in examples]).to(device),
	)


def _loss(model, _, batch) -> torch.Tensor:
	inputs, targets = batch
	logits, _ = model(inputs)
	return causal_lm_loss(logits, targets)


def train_domain_adaptation(
	dataset_dir: Path,
	base_checkpoint: Path,
	output: Path,
	*,
	steps: int,
	batch_size: int = 1,
	learning_rate: float = 3e-4,
	seed: int = 42,
	checkpoint_every: int = 500,
	resume: bool = False,
	max_steps: int | None = None,
	device: torch.device | str = "cpu",
	gradient_clip_norm: float = 1.0,
) -> dict[str, Any]:
	"""Continue causal pretraining on a separately approved domain dataset."""
	return train_approved_stage(
		stage="domain_adaptive_pretraining",
		purpose="domain_adaptive_pretraining",
		data_file="train.jsonl",
		expected_base_stage="foundation_model_pretraining",
		dataset_dir=dataset_dir,
		base_checkpoint=base_checkpoint,
		output=output,
		steps=steps,
		batch_size=batch_size,
		learning_rate=learning_rate,
		seed=seed,
		checkpoint_every=checkpoint_every,
		dataset_factory=_dataset,
		collate=_collate,
		loss_function=_loss,
		resume=resume,
		max_steps=max_steps,
		device=device,
		gradient_clip_norm=gradient_clip_norm,
	)


__all__ = ["causal_lm_loss", "train_domain_adaptation"]
