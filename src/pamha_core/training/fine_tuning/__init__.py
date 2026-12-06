"""Approved supervised fine-tuning datasets, objectives, and training."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import torch
import torch.nn.functional as F
from torch.utils.data import Dataset

from ..stages import collate_token_pairs, train_approved_stage

_IGNORE_INDEX = -100


class SupervisedFineTuningDataset(Dataset[tuple[torch.Tensor, torch.Tensor]]):
	"""Prompt/completion samples with prompt tokens excluded from the loss."""

	def __init__(
		self,
		records: list[dict[str, Any]],
		tokenizer: Any,
		context_length: int,
	):
		if context_length < 1:
			raise ValueError("context_length must be positive")
		self.samples: list[tuple[torch.Tensor, torch.Tensor]] = []
		for index, record in enumerate(records, start=1):
			prompt = record.get("prompt")
			response = record.get("response")
			if (
				not isinstance(prompt, str)
				or not prompt.strip()
				or not isinstance(response, str)
				or not response.strip()
			):
				raise ValueError(f"SFT example {index} must contain non-empty prompt and response")
			prompt_tokens = tokenizer.encode(prompt, add_bos=True, add_eos=False)
			response_tokens = tokenizer.encode(response, add_bos=False, add_eos=True)
			if not prompt_tokens or not response_tokens:
				raise ValueError(f"SFT example {index} has an empty tokenized prompt or response")
			sequence = prompt_tokens + response_tokens
			inputs = sequence[:-1]
			if len(inputs) > context_length:
				raise ValueError(f"SFT example {index} exceeds the configured context length")
			labels = [_IGNORE_INDEX] * (len(prompt_tokens) - 1) + response_tokens
			self.samples.append((
				torch.tensor(inputs, dtype=torch.long),
				torch.tensor(labels, dtype=torch.long),
			))
		if not self.samples:
			raise ValueError("SFT dataset must contain at least one example")

	def __len__(self) -> int:
		return len(self.samples)

	def __getitem__(self, index: int) -> tuple[torch.Tensor, torch.Tensor]:
		return self.samples[index]


def masked_sft_loss(logits: torch.Tensor, labels: torch.Tensor) -> torch.Tensor:
	if logits.ndim != 3 or labels.shape != logits.shape[:2]:
		raise ValueError("SFT logits and labels have incompatible shapes")
	if not torch.any(labels != _IGNORE_INDEX):
		raise ValueError("SFT batch has no completion tokens to train on")
	return F.cross_entropy(
		logits.reshape(-1, logits.size(-1)),
		labels.reshape(-1),
		ignore_index=_IGNORE_INDEX,
	)


def _dataset(records: list[dict[str, Any]], tokenizer: Any, context_length: int):
	return SupervisedFineTuningDataset(records, tokenizer, context_length)


def _loss(model, _, batch) -> torch.Tensor:
	inputs, labels = batch
	logits, _ = model(inputs)
	return masked_sft_loss(logits, labels)


def train_supervised_finetuning(
	dataset_dir: Path,
	base_checkpoint: Path,
	output: Path,
	*,
	steps: int,
	batch_size: int = 1,
	learning_rate: float = 1e-4,
	seed: int = 42,
	checkpoint_every: int = 500,
	resume: bool = False,
	max_steps: int | None = None,
	device: torch.device | str = "cpu",
	gradient_clip_norm: float = 1.0,
) -> dict[str, Any]:
	"""Train on signed, purpose-approved prompt/response examples."""
	return train_approved_stage(
		stage="supervised_finetuning",
		purpose="supervised_finetuning",
		data_file="supervised_finetuning_train.jsonl",
		expected_base_stage=(
			"domain_adaptive_pretraining", "foundation_model_pretraining",
		),
		dataset_dir=dataset_dir,
		base_checkpoint=base_checkpoint,
		output=output,
		steps=steps,
		batch_size=batch_size,
		learning_rate=learning_rate,
		seed=seed,
		checkpoint_every=checkpoint_every,
		dataset_factory=_dataset,
		collate=collate_token_pairs,
		loss_function=_loss,
		resume=resume,
		max_steps=max_steps,
		device=device,
		gradient_clip_norm=gradient_clip_norm,
	)


__all__ = [
	"SupervisedFineTuningDataset",
	"masked_sft_loss",
	"train_supervised_finetuning",
]
