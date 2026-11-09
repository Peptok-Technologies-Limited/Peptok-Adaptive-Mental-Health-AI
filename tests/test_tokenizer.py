import builtins
import json
import unicodedata

import pytest

from pamha_core.tokenizer import ByteTokenizer, WordPieceTokenizer, load_tokenizer
from pamha_core.tokenizer.tokenizer import make_tokenizer
from pamha_core.tokenizer.training import evaluate_tokenizer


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


def test_wordpiece_encoding_special_ids_and_unicode_round_trip(tmp_path):
	tokenizers = pytest.importorskip("tokenizers")
	training_text = [
		"Mental health education supports wellbeing and emotional literacy.",
		"Chukwuemeka and Nkosazana discuss psychotherapy and cognitive science.",
		"Unicode names such as Ifeoma and Kofi belong in language coverage.",
		"Numbers 12345, symbols % & punctuation! Unknown terms remain representable.",
	]
	tokenizer = tokenizers.Tokenizer(tokenizers.models.WordPiece(unk_token="[UNK]"))
	tokenizer.normalizer = tokenizers.normalizers.NFKC()
	tokenizer.pre_tokenizer = tokenizers.pre_tokenizers.BertPreTokenizer()
	tokenizer.decoder = tokenizers.decoders.WordPiece(prefix="##")
	trainer = tokenizers.trainers.WordPieceTrainer(
		vocab_size=96, min_frequency=1,
		special_tokens=["[PAD]", "[BOS]", "[EOS]", "[UNK]"],
		continuing_subword_prefix="##")
	tokenizer.train_from_iterator(training_text, trainer=trainer, length=len(training_text))
	model_path = tmp_path / "tokenizer.model.json"
	tokenizer.save(str(model_path))
	wrapper = WordPieceTokenizer(model_path)
	wrapper.save(tmp_path)
	loaded = load_tokenizer(tmp_path)
	assert isinstance(loaded, WordPieceTokenizer)
	assert (loaded.pad_id, loaded.bos_id, loaded.eos_id, loaded.unk_id) == (0, 1, 2, 3)
	probes = [
		"",
		"Ordinary English sentences remain readable.",
		"Psychotherapy, neuroplasticity, and cognitive-behavioural terminology.",
		"Amina, Chukwuemeka, Nkosazana, Ifeoma, Kofi, Ubuntu, and ọ̀rẹ́.",
		"Rarewordwithouttrainingdigits987654321 and symbols © € ∑.",
		("Long document phrase with numbers 2026 and punctuation. " * 300),
	]
	for text in probes:
		ids = loaded.encode(text)
		assert ids[0] == loaded.bos_id
		assert ids[-1] == loaded.eos_id
		assert all(0 <= token_id < loaded.vocab_size for token_id in ids)
		if text:
			decoded = loaded.decode(ids)
			if loaded.unk_id in ids:
				assert "[UNK]" in decoded
			else:
				assert decoded == unicodedata.normalize("NFKC", text)
	evaluation = evaluate_tokenizer(loaded, probes)
	assert evaluation["document_count"] == len(probes)
	assert evaluation["unknown_token_frequency"] >= 0
	assert evaluation["encoding_tokens_per_second"] > 0
	assert "specialist_term_coverage" in evaluation