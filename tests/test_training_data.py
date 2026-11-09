import json

import pytest

torch = pytest.importorskip("torch")

from pamha_core.training.data import CausalLanguageDataset, read_split_documents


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
