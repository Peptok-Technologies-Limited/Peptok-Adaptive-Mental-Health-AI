from __future__ import annotations

import json
from bisect import bisect_right
from collections.abc import Iterator
from pathlib import Path
from typing import Protocol

import torch
from torch.utils.data import Dataset, Sampler


class Tokenizer(Protocol):
	def encode(self, text: str, add_bos: bool = True, add_eos: bool = True) -> list[int]: ...


def read_split_documents(path: Path) -> list[str]:
	documents = []
	with path.open(encoding="utf-8") as split_file:
		for line_number, line in enumerate(split_file, start=1):
			record = json.loads(line)
			if not isinstance(record, dict) or not isinstance(record.get("text"), str):
				raise TypeError(f"Prepared split record must contain text at {path}:{line_number}")
			documents.append(record["text"])
	return documents


class CausalLanguageDataset(Dataset[tuple[torch.Tensor, torch.Tensor]]):
	"""Document-isolated token windows; no sequence crosses a document boundary."""

	def __init__(self, documents: list[str], tokenizer: Tokenizer, context_length: int):
		if context_length < 1:
			raise ValueError("context_length must be positive")
		self.documents: list[torch.Tensor] = []
		self.cumulative_windows: list[int] = []
		window_count = 0
		self.discarded_short_documents = 0
		for text in documents:
			encoded = tokenizer.encode(text)
			if len(encoded) <= context_length:
				self.discarded_short_documents += 1
				continue
			tokens = torch.tensor(encoded, dtype=torch.long)
			self.documents.append(tokens)
			window_count += len(tokens) - context_length
			self.cumulative_windows.append(window_count)
		self.window_count = window_count
		self.context_length = context_length

	def __len__(self) -> int:
		return self.window_count

	def __getitem__(self, global_start: int) -> tuple[torch.Tensor, torch.Tensor]:
		if isinstance(global_start, bool) or not isinstance(global_start, int):
			raise TypeError("window index must be an integer")
		if not 0 <= global_start < self.window_count:
			raise IndexError("window index is outside the dataset")
		document_index = bisect_right(self.cumulative_windows, global_start)
		document_start = self.cumulative_windows[document_index - 1] if document_index else 0
		start = global_start - document_start
		tokens = self.documents[document_index]
		return (
			tokens[start:start + self.context_length],
			tokens[start + 1:start + self.context_length + 1],
		)

	def batch(
		self,
		batch_size: int,
		device: torch.device,
		*,
		generator: torch.Generator | None = None,
	) -> tuple[torch.Tensor, torch.Tensor]:
		if batch_size < 1:
			raise ValueError("batch_size must be positive")
		if self.window_count < 1:
			raise ValueError("No document contains enough tokens for the configured context length")
		global_starts = torch.randint(self.window_count, (batch_size,), generator=generator).tolist()
		inputs = []
		targets = []
		for global_start in global_starts:
			inputs_item, targets_item = self[global_start]
			inputs.append(inputs_item)
			targets.append(targets_item)
		return torch.stack(inputs).to(device), torch.stack(targets).to(device)


class DeterministicWindowSampler(Sampler[int]):
	"""Map global sample positions to windows without mutable sampler state."""

	_MASK = (1 << 64) - 1

	def __init__(
		self, dataset_size: int, seed: int, start_sample: int, num_samples: int,
	):
		if dataset_size < 1:
			raise ValueError("dataset_size must be positive")
		if start_sample < 0 or num_samples < 0:
			raise ValueError("sample offsets and counts must be non-negative")
		self.dataset_size = dataset_size
		self.seed = seed & self._MASK
		self.start_sample = start_sample
		self.num_samples = num_samples

	def __iter__(self) -> Iterator[int]:
		for sample_number in range(self.start_sample, self.start_sample + self.num_samples):
			value = (self.seed + sample_number + 0x9E3779B97F4A7C15) & self._MASK
			value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & self._MASK
			value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & self._MASK
			value ^= value >> 31
			yield value % self.dataset_size

	def __len__(self) -> int:
		return self.num_samples
