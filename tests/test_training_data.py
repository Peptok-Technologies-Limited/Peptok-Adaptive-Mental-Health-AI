import json

import pytest

torch = pytest.importorskip("torch")

from pamha_core.configs import ModelConfig, TrainingConfig
from pamha_core.model import PAMHACore
from pamha_core.training.data import (
	CausalLanguageDataset,
	DeterministicWindowSampler,
	read_split_documents,
)
from pamha_core.training.precision import create_grad_scaler
from pamha_core.training.trainer import (
	_accumulate_gradients,
	_next_microbatch_size,
	_require_finite_gradients,
	_require_finite_loss,
	_training_loader,
)


class FixtureTokenizer:
	def encode(self, text, add_bos=True, add_eos=True):
		return {"first": [10, 11, 12, 13, 14], "second": [20, 21, 22, 23, 24]}[text]


def test_tokenized_windows_never_cross_document_boundaries():
	dataset = CausalLanguageDataset(["first", "second"], FixtureTokenizer(), context_length=3)
	assert len(dataset) == 4
	inputs, targets = dataset.batch(
		32, torch.device("cpu"), generator=torch.Generator().manual_seed(7))
	assert inputs.shape == targets.shape == (32, 3)
	for row, target in zip(inputs, targets, strict=True):
		assert (row < 20).all() or (row >= 20).all()
		assert torch.equal(row[1:], target[:-1])


def test_indexed_windows_and_deterministic_sampler_support_resumed_loading():
	dataset = CausalLanguageDataset(["first", "second"], FixtureTokenizer(), context_length=3)
	inputs, targets = dataset[0]
	assert inputs.tolist() == [10, 11, 12]
	assert targets.tolist() == [11, 12, 13]
	with pytest.raises(IndexError):
		dataset[len(dataset)]

	full = list(DeterministicWindowSampler(len(dataset), seed=12, start_sample=0, num_samples=12))
	first = list(DeterministicWindowSampler(len(dataset), seed=12, start_sample=0, num_samples=5))
	resumed = list(DeterministicWindowSampler(len(dataset), seed=12, start_sample=5, num_samples=7))
	assert full == first + resumed
	assert all(0 <= index < len(dataset) for index in full)


def test_worker_data_loader_batches_are_stable_across_resume():
	dataset = CausalLanguageDataset(["first", "second"], FixtureTokenizer(), context_length=3)
	config = TrainingConfig(
		model=ModelConfig(vocab_size=32, context_length=3, width=8, layers=1, heads=2),
		steps=2,
		batch_size=2,
		dataloader_workers=1,
	)
	first_loader = _training_loader(
		dataset, config, torch.device("cpu"),
		start_step=0, total_steps=2, effective_batch_size=2,
	)
	first_iterator = iter(first_loader)
	next(first_iterator)
	expected_resume_batch = next(first_iterator)
	resumed_loader = _training_loader(
		dataset, config, torch.device("cpu"),
		start_step=1, total_steps=2, effective_batch_size=2,
	)
	actual_resume_batch = next(iter(resumed_loader))
	assert torch.equal(expected_resume_batch[0], actual_resume_batch[0])
	assert torch.equal(expected_resume_batch[1], actual_resume_batch[1])


@pytest.mark.parametrize(
	("current", "effective", "expected"),
	[(16, 16, 8), (6, 18, 3), (3, 3, 1), (1, 4, 1)],
)
def test_oom_microbatch_reduction_preserves_effective_batch_divisibility(
	current, effective, expected,
):
	result = _next_microbatch_size(current, effective)
	assert result == expected
	assert effective % result == 0


def test_microbatch_gradient_accumulation_matches_effective_batch_gradient():
	config = ModelConfig(
		vocab_size=31, context_length=4, width=8, layers=1, heads=2, dropout=0,
	)
	whole_batch_model = PAMHACore(config)
	split_batch_model = PAMHACore(config)
	split_batch_model.load_state_dict(whole_batch_model.state_dict())
	inputs = torch.tensor([[1, 2, 3, 4], [2, 3, 4, 5], [3, 4, 5, 6], [4, 5, 6, 7]])
	targets = torch.tensor([[2, 3, 4, 5], [3, 4, 5, 6], [4, 5, 6, 7], [5, 6, 7, 8]])
	whole_optimizer = torch.optim.AdamW(whole_batch_model.parameters(), lr=1e-3)
	split_optimizer = torch.optim.AdamW(split_batch_model.parameters(), lr=1e-3)
	whole_scaler = create_grad_scaler(enabled=False)
	split_scaler = create_grad_scaler(enabled=False)
	_accumulate_gradients(
		whole_batch_model, whole_optimizer, whole_scaler, [inputs], [targets],
		torch.device("cpu"), torch.float32, False, 4, 4, 1.0, 1,
	)
	_accumulate_gradients(
		split_batch_model, split_optimizer, split_scaler, [inputs], [targets],
		torch.device("cpu"), torch.float32, False, 2, 4, 1.0, 1,
	)
	for whole_parameter, split_parameter in zip(
		whole_batch_model.parameters(), split_batch_model.parameters(), strict=True,
	):
		assert torch.allclose(whole_parameter.grad, split_parameter.grad, atol=1e-6, rtol=1e-5)


def test_short_documents_are_reported_and_empty_training_data_fails():
	dataset = CausalLanguageDataset(["first"], FixtureTokenizer(), context_length=5)
	assert len(dataset) == 0
	assert dataset.discarded_short_documents == 1
	with pytest.raises(ValueError, match="No document"):
		dataset.batch(1, torch.device("cpu"))


def test_split_reader_requires_text_per_jsonl_record(tmp_path):
	path = tmp_path / "train.jsonl"
	path.write_text(json.dumps({"text": "valid"}) + "\n" + json.dumps({"wrong": "field"}), encoding="utf-8")
	with pytest.raises(TypeError, match="train.jsonl:2"):
		read_split_documents(path)


def test_training_rejects_non_finite_loss_and_gradients():
	_require_finite_loss(torch.tensor(1.0), phase="training", step=1)
	with pytest.raises(FloatingPointError, match="Non-finite training loss"):
		_require_finite_loss(torch.tensor(float("nan")), phase="training", step=1)

	model = torch.nn.Linear(1, 1)
	model(torch.ones(1, 1)).sum().backward()
	model.weight.grad[0, 0] = float("inf")
	with pytest.raises(FloatingPointError, match="Non-finite gradient"):
		_require_finite_gradients(model, step=1)
