"""Pairwise preference alignment over purpose-approved human-reviewed data."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import torch
import torch.nn.functional as F
from torch.utils.data import Dataset

from ..training.fine_tuning import collate_token_pairs
from ..training.stages import train_approved_stage

_IGNORE_INDEX = -100


class PreferenceDataset(
	Dataset[tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]]
):
	"""Prompt/chosen/rejected triples with prompt tokens masked from sequence scores."""

	def __init__(
		self,
		records: list[dict[str, Any]],
		tokenizer: Any,
		context_length: int,
	):
		if context_length < 1:
			raise ValueError("context_length must be positive")
		self.samples = []
		for index, record in enumerate(records, start=1):
			prompt = record.get("prompt")
			chosen = record.get("chosen")
			rejected = record.get("rejected")
			if (
				not isinstance(prompt, str)
				or not prompt.strip()
				or not isinstance(chosen, str)
				or not chosen.strip()
				or not isinstance(rejected, str)
				or not rejected.strip()
				or chosen == rejected
			):
				raise ValueError(
					f"Preference example {index} must contain distinct non-empty prompt, "
					"chosen, and rejected values"
				)
			prompt_tokens = tokenizer.encode(prompt, add_bos=True, add_eos=False)
			if not prompt_tokens:
				raise ValueError(f"Preference example {index} has an empty tokenized prompt")
			chosen_pair = self._encode_candidate(
				prompt_tokens, tokenizer.encode(chosen, add_bos=False, add_eos=True),
				context_length, index,
			)
			rejected_pair = self._encode_candidate(
				prompt_tokens, tokenizer.encode(rejected, add_bos=False, add_eos=True),
				context_length, index,
			)
			self.samples.append((*chosen_pair, *rejected_pair))
		if not self.samples:
			raise ValueError("Preference dataset must contain at least one example")

	@staticmethod
	def _encode_candidate(
		prompt_tokens: list[int],
		candidate_tokens: list[int],
		context_length: int,
		index: int,
	) -> tuple[torch.Tensor, torch.Tensor]:
		if not candidate_tokens:
			raise ValueError(f"Preference example {index} has an empty candidate")
		sequence = prompt_tokens + candidate_tokens
		inputs = sequence[:-1]
		if len(inputs) > context_length:
			raise ValueError(f"Preference example {index} exceeds the configured context length")
		labels = [_IGNORE_INDEX] * (len(prompt_tokens) - 1) + candidate_tokens
		return (
			torch.tensor(inputs, dtype=torch.long),
			torch.tensor(labels, dtype=torch.long),
		)

	def __len__(self) -> int:
		return len(self.samples)

	def __getitem__(
		self, index: int,
	) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
		return self.samples[index]


def _sequence_log_probs(
	logits: torch.Tensor,
	labels: torch.Tensor,
) -> torch.Tensor:
	if logits.ndim != 3 or labels.shape != logits.shape[:2]:
		raise ValueError("Preference logits and labels have incompatible shapes")
	mask = labels != _IGNORE_INDEX
	if not torch.all(mask.any(dim=1)):
		raise ValueError("Preference batch contains a candidate with no response tokens")
	safe_labels = labels.masked_fill(~mask, 0)
	token_log_probs = F.log_softmax(logits, dim=-1).gather(
		-1, safe_labels.unsqueeze(-1),
	).squeeze(-1)
	return token_log_probs.masked_fill(~mask, 0).sum(dim=1)


def preference_alignment_loss(
	policy_chosen_log_probs: torch.Tensor,
	policy_rejected_log_probs: torch.Tensor,
	reference_chosen_log_probs: torch.Tensor,
	reference_rejected_log_probs: torch.Tensor,
	*,
	beta: float = 0.1,
) -> torch.Tensor:
	if not _positive_finite(beta):
		raise ValueError("beta must be positive and finite")
	if not (
		policy_chosen_log_probs.shape
		== policy_rejected_log_probs.shape
		== reference_chosen_log_probs.shape
		== reference_rejected_log_probs.shape
	):
		raise ValueError("Policy and reference sequence log probabilities must have matching shapes")
	policy_ratio = policy_chosen_log_probs - policy_rejected_log_probs
	reference_ratio = reference_chosen_log_probs - reference_rejected_log_probs
	return -F.logsigmoid(beta * (policy_ratio - reference_ratio)).mean()


def _positive_finite(value: float) -> bool:
	return (
		not isinstance(value, bool)
		and isinstance(value, (int, float))
		and math.isfinite(value)
		and value > 0
	)


def _dataset(records: list[dict[str, Any]], tokenizer: Any, context_length: int):
	return PreferenceDataset(records, tokenizer, context_length)


def _collate(
	examples: Sequence[
		tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]
	],
	device: torch.device,
):
	chosen_inputs, chosen_labels = collate_token_pairs(
		[(example[0], example[1]) for example in examples], device,
	)
	rejected_inputs, rejected_labels = collate_token_pairs(
		[(example[2], example[3]) for example in examples], device,
	)
	return chosen_inputs, chosen_labels, rejected_inputs, rejected_labels


def _loss(model, reference_model, batch, *, beta: float) -> torch.Tensor:
	if reference_model is None:
		raise RuntimeError("Preference alignment requires a frozen reference model")
	chosen_inputs, chosen_labels, rejected_inputs, rejected_labels = batch
	chosen_logits, _ = model(chosen_inputs)
	rejected_logits, _ = model(rejected_inputs)
	policy_chosen = _sequence_log_probs(chosen_logits, chosen_labels)
	policy_rejected = _sequence_log_probs(rejected_logits, rejected_labels)
	with torch.no_grad():
		reference_chosen_logits, _ = reference_model(chosen_inputs)
		reference_rejected_logits, _ = reference_model(rejected_inputs)
		reference_chosen = _sequence_log_probs(reference_chosen_logits, chosen_labels)
		reference_rejected = _sequence_log_probs(reference_rejected_logits, rejected_labels)
	return preference_alignment_loss(
		policy_chosen,
		policy_rejected,
		reference_chosen,
		reference_rejected,
		beta=beta,
	)


def train_preference_alignment(
	dataset_dir: Path,
	base_checkpoint: Path,
	output: Path,
	*,
	steps: int,
	batch_size: int = 1,
	learning_rate: float = 5e-5,
	beta: float = 0.1,
	seed: int = 42,
	checkpoint_every: int = 500,
	resume: bool = False,
	max_steps: int | None = None,
	device: torch.device | str = "cpu",
	gradient_clip_norm: float = 1.0,
) -> dict[str, Any]:
	"""Train a DPO-style preference stage from the supervised checkpoint."""
	if not _positive_finite(beta):
		raise ValueError("beta must be positive and finite")

	def loss(model, reference_model, batch):
		return _loss(model, reference_model, batch, beta=beta)

	return train_approved_stage(
		stage="preference_alignment",
		purpose="preference_alignment",
		data_file="preference_alignment_train.jsonl",
		expected_base_stage="supervised_finetuning",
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
		loss_function=loss,
		resume=resume,
		max_steps=max_steps,
		device=device,
		gradient_clip_norm=gradient_clip_norm,
		reference_model=True,
		objective_config={"beta": beta, "objective": "direct_preference_optimization"},
	)


__all__ = [
	"PreferenceDataset",
	"preference_alignment_loss",
	"train_preference_alignment",
]
