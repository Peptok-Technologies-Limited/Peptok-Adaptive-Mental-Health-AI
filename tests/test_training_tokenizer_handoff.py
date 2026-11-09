import hashlib
import json

import pytest

from pamha_core.data import preparation
from pamha_core.tokenizer.training import validate_tokenizer_for_dataset


def _sha256(path):
	return hashlib.sha256(path.read_bytes()).hexdigest()


def test_prepared_tokenizer_can_be_validated_after_training_handoff(tmp_path, monkeypatch):
	dataset_dir = tmp_path / "prepared"
	tokenizer_dir = dataset_dir / "tokenizer"
	model_dir = tmp_path / "model"
	tokenizer_dir.mkdir(parents=True)
	model_dir.mkdir()
	train_file = dataset_dir / "train.jsonl"
	train_file.write_text('{"text":"approved training text"}\n', encoding="utf-8")
	tokenizer_metadata = {
		"type": "sentencepiece",
		"vocab_size": 16,
		"pad_id": 0,
		"bos_id": 1,
		"eos_id": 2,
		"unk_id": 3,
		"dataset_version": "dataset-v1",
		"training_corpus_sha256": _sha256(train_file),
	}
	(tokenizer_dir / "tokenizer.json").write_text(
		json.dumps(tokenizer_metadata), encoding="utf-8"
	)
	(tokenizer_dir / "tokenizer.model").write_bytes(b"synthetic sentencepiece model")
	manifest = {
		"dataset_version": "dataset-v1",
		"dataset_identity": "dataset-identity",
		"tokenizer": {**tokenizer_metadata, "vocabulary_size": tokenizer_metadata["vocab_size"]},
		"file_sha256": {
			"train.jsonl": _sha256(train_file),
			"tokenizer/tokenizer.json": _sha256(tokenizer_dir / "tokenizer.json"),
			"tokenizer/tokenizer.model": _sha256(tokenizer_dir / "tokenizer.model"),
		},
	}
	(dataset_dir / "dataset_manifest.json").write_text(
		json.dumps(manifest), encoding="utf-8"
	)
	(model_dir / "tokenizer.json").write_bytes(
		(tokenizer_dir / "tokenizer.json").read_bytes()
	)
	(model_dir / "tokenizer.model").write_bytes(
		(tokenizer_dir / "tokenizer.model").read_bytes()
	)
	(model_dir / "dataset_manifest.json").write_bytes(
		(dataset_dir / "dataset_manifest.json").read_bytes()
	)
	monkeypatch.setattr(
		preparation, "verify_prepared_dataset", lambda _: manifest
	)

	assert validate_tokenizer_for_dataset(model_dir, dataset_dir) == tokenizer_metadata


def test_prepared_tokenizer_handoff_rejects_modified_tokenizer(tmp_path, monkeypatch):
	dataset_dir = tmp_path / "prepared"
	tokenizer_dir = dataset_dir / "tokenizer"
	model_dir = tmp_path / "model"
	tokenizer_dir.mkdir(parents=True)
	model_dir.mkdir()
	train_file = dataset_dir / "train.jsonl"
	train_file.write_text('{"text":"approved training text"}\n', encoding="utf-8")
	tokenizer_metadata = {
		"type": "sentencepiece",
		"vocab_size": 16,
		"pad_id": 0,
		"bos_id": 1,
		"eos_id": 2,
		"unk_id": 3,
		"dataset_version": "dataset-v1",
		"training_corpus_sha256": _sha256(train_file),
	}
	tokenizer_json = tokenizer_dir / "tokenizer.json"
	tokenizer_json.write_text(json.dumps(tokenizer_metadata), encoding="utf-8")
	tokenizer_model = tokenizer_dir / "tokenizer.model"
	tokenizer_model.write_bytes(b"synthetic sentencepiece model")
	manifest = {
		"dataset_version": "dataset-v1",
		"dataset_identity": "dataset-identity",
		"tokenizer": {**tokenizer_metadata, "vocabulary_size": tokenizer_metadata["vocab_size"]},
		"file_sha256": {
			"train.jsonl": _sha256(train_file),
			"tokenizer/tokenizer.json": _sha256(tokenizer_json),
			"tokenizer/tokenizer.model": _sha256(tokenizer_model),
		},
	}
	(dataset_dir / "dataset_manifest.json").write_text(
		json.dumps(manifest), encoding="utf-8"
	)
	(model_dir / "tokenizer.json").write_bytes(tokenizer_json.read_bytes())
	(model_dir / "tokenizer.model").write_bytes(b"modified tokenizer model")
	(model_dir / "dataset_manifest.json").write_bytes(
		(dataset_dir / "dataset_manifest.json").read_bytes()
	)
	monkeypatch.setattr(
		preparation, "verify_prepared_dataset", lambda _: manifest
	)

	with pytest.raises(ValueError, match="checksum"):
		validate_tokenizer_for_dataset(model_dir, dataset_dir)
