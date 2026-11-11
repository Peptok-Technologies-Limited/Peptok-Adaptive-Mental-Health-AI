import builtins
import hashlib
import json
import unicodedata

import pytest

from pamha_core.tokenizer import (
	ByteLevelBPETokenizer,
	ByteTokenizer,
	WordPieceTokenizer,
	load_tokenizer,
)
from pamha_core.tokenizer.composition import (
	TOKENIZER_CATEGORIES,
	balance_training_records,
)
from pamha_core.tokenizer.term_benchmark import load_specialist_term_benchmark
from pamha_core.tokenizer.tokenizer import make_tokenizer
from pamha_core.tokenizer.training import _train_bytelevel_bpe, evaluate_tokenizer

_AUTHORITY_APPROVALS = [
	{"authority_role": role, "decision": "APPROVED_FOR_TRAINING"}
	for role in (
		"Data Compliance Officer",
		"Approved Mental Health Professional",
		"Chief Executive Officer",
	)
]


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


def test_bytelevel_bpe_round_trip_preserves_unicode_without_unknowns(tmp_path):
	pytest.importorskip("tokenizers")
	training_text = [
		"Psychotherapy, neuroplasticity, and cognitive-behavioural research.",
		"Chukwuemeka, Nkosazana, and Ifeoma discuss wellbeing.",
		"Unicode: ọ̀rẹ́, አማካሪ, العربية, and café.",
		"Symbols: ∑, μg/mL, αβγ, and 2026.",
	]
	tokenizer = _train_bytelevel_bpe(training_text, tmp_path, 512)
	assert isinstance(tokenizer, ByteLevelBPETokenizer)
	assert (tokenizer.pad_id, tokenizer.bos_id, tokenizer.eos_id, tokenizer.unk_id) == (0, 1, 2, 3)
	probes = training_text + ["An unseen rare term: 🧠 naïve façade."]
	for text in probes:
		ids = tokenizer.encode(text)
		assert tokenizer.unk_id not in ids
		assert tokenizer.decode(ids) == text

	artifact_dir = tmp_path / "artifact"
	tokenizer.save(artifact_dir)
	loaded = load_tokenizer(artifact_dir)
	assert isinstance(loaded, ByteLevelBPETokenizer)
	assert loaded.metadata()["byte_fallback"] is True
	assert loaded.decode(loaded.encode(probes[-1])) == probes[-1]
	assert evaluate_tokenizer(loaded, probes)["decoded_exact_document_rate"] == 1


def test_composition_sampler_hits_configured_reference_token_proportions():
	proportions = {
		"mental_health_psychology": 0.4,
		"biomedical_neuroscience": 0.2,
		"general_english": 0.25,
		"conversational_everyday": 0.1,
		"medical_terminology": 0.05,
	}
	records = []
	for category in TOKENIZER_CATEGORIES:
		for source_index in range(4):
			for document_index in range(10):
				records.append({
					"document_id": f"{category}-{source_index}-{document_index}",
					"source_id": f"{category}-source-{source_index}",
					"tokenizer_category": category,
					"approval_status": "APPROVED_FOR_TRAINING",
					"authority_approvals": _AUTHORITY_APPROVALS,
					"assigned_split": "train",
					"text": " ".join(f"w{index}" for index in range(10)),
				})

	selected, report = balance_training_records(
		records,
		proportions=proportions,
		max_source_fraction=0.25,
		max_absolute_deviation=0.01,
		seed=42,
	)
	assert len(selected) == 100
	assert report["actual_proportions"] == proportions
	assert report["reference_tokenizer"] == "unicode_word_and_punctuation_v1"
	assert max(report["source_reference_tokens"].values()) <= (
		report["target_reference_token_budget"] * 0.25)


def test_composition_sampler_rejects_missing_bucket():
	with pytest.raises(ValueError, match="Insufficient training material"):
		balance_training_records(
			[{
				"document_id": "doc-1",
				"source_id": "source-1",
				"tokenizer_category": "general_english",
				"approval_status": "APPROVED_FOR_TRAINING",
				"authority_approvals": _AUTHORITY_APPROVALS,
				"assigned_split": "train",
				"text": "one two three",
			}],
			proportions={category: 0.2 for category in TOKENIZER_CATEGORIES},
			max_source_fraction=0.25,
		)


def test_specialist_benchmark_requires_three_authorities_and_verified_term_hash(tmp_path):
	terms = [f"verified medical term {index}" for index in range(5000)]
	benchmark = {
		"schema_version": 1,
		"term_count": len(terms),
		"terms_sha256": hashlib.sha256(
			json.dumps(terms, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
		).hexdigest(),
		"source": {
			"name": "Approved controlled vocabulary",
			"url": "https://example.invalid/terms",
			"version": "2026",
			"license": "Test-only verified terms",
			"purpose": "tokenizer_fitting",
			"approval_status": "APPROVED_FOR_TRAINING",
			"authority_approvals": [
				{
					"authority_role": role,
					"decision": "APPROVED_FOR_TRAINING",
					"identity": f"Synthetic {role}",
					"decided_at": "2026-01-03",
					"rationale": f"Synthetic test decision by {role}.",
				}
				for role in (
					"Data Compliance Officer",
					"Approved Mental Health Professional",
					"Chief Executive Officer",
				)
			],
			"source_file_sha256": hashlib.sha256(b"controlled vocabulary source").hexdigest(),
		},
		"terms": terms,
	}
	path = tmp_path / "benchmark.json"
	path.write_text(json.dumps(benchmark), encoding="utf-8")
	loaded = load_specialist_term_benchmark(path)
	assert len(loaded["terms"]) == 5000
	assert loaded["metadata"]["status"] == "APPROVED_FOR_TRAINING"

	benchmark["source"]["approval_status"] = "PENDING_COMPLIANCE_REVIEW"
	path.write_text(json.dumps(benchmark), encoding="utf-8")
	with pytest.raises(ValueError, match="three-authority approval status"):
		load_specialist_term_benchmark(path)