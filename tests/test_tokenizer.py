import builtins
import json

import pytest

from pamha_core.tokenizer import ByteTokenizer, load_tokenizer
from pamha_core.tokenizer.tokenizer import make_tokenizer


def test_byte_tokenizer_round_trip_and_metadata(tmp_path):
	tokenizer = ByteTokenizer()
	text = "Peptok café"
	ids = tokenizer.encode(text)
	assert ids[0] == tokenizer.bos_id
	assert ids[-1] == tokenizer.eos_id
	assert tokenizer.decode(ids) == text
	tokenizer.save(tmp_path)
	metadata = json.loads((tmp_path / "tokenizer.json").read_text(encoding="utf-8"))
	assert metadata["vocab_size"] == tokenizer.vocab_size
	assert metadata["eos_id"] == tokenizer.eos_id
	assert isinstance(load_tokenizer(tmp_path), ByteTokenizer)


def test_byte_fallback_records_requested_and_actual_vocabulary(monkeypatch, tmp_path):
	original_import = builtins.__import__

	def import_without_sentencepiece(name, *args, **kwargs):
		if name == "sentencepiece":
			raise ImportError("not installed")
		return original_import(name, *args, **kwargs)

	monkeypatch.setattr(builtins, "__import__", import_without_sentencepiece)
	tokenizer = make_tokenizer(["Synthetic training document."], tmp_path, 8000, allow_byte_fallback=True)
	metadata = json.loads((tmp_path / "tokenizer.json").read_text(encoding="utf-8"))
	assert tokenizer.vocab_size == 259
	assert metadata["vocab_size"] == 259
	assert metadata["requested_vocab_size"] == 8000
	assert metadata["training"]["algorithm"] == "utf8-byte"


def test_tokenizer_rejects_metadata_vocab_mismatch(tmp_path):
	ByteTokenizer().save(tmp_path)
	metadata_path = tmp_path / "tokenizer.json"
	metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
	metadata["vocab_size"] += 1
	metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
	with pytest.raises(ValueError, match="metadata mismatch for vocab_size"):
		load_tokenizer(tmp_path)