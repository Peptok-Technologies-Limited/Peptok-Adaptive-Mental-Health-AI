from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import tempfile
import time
import unicodedata
from collections.abc import Sequence
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from .composition import balance_training_records
from .term_benchmark import load_specialist_term_benchmark
from .tokenizer import ByteLevelBPETokenizer, SentencePieceTokenizer, WordPieceTokenizer

ALGORITHMS = ("bytelevel_bpe", "bpe", "unigram", "wordpiece")
SPECIALIST_TERMS = (
	"psychotherapy", "neuroplasticity", "cognitive-behavioural", "psychopharmacology",
	"alexithymia", "psychoeducation", "trauma-informed", "psychosocial",
	"Amina", "Chukwuemeka", "Nkosazana", "Ifeoma", "Kofi", "Ubuntu",
	"ọ̀rẹ́", "አማካሪ", "السلام",
)
SPECIAL_TOKENS = {
	"pad_token": "<pad>",
	"bos_token": "<s>",
	"eos_token": "</s>",
	"unk_token": "<unk>",
	"pad_id": 0,
	"bos_id": 1,
	"eos_id": 2,
	"unk_id": 3,
}
WORDPIECE_SPECIAL_TOKENS = ("[PAD]", "[BOS]", "[EOS]", "[UNK]")


def _sha256_file(path: Path) -> str:
	digest = hashlib.sha256()
	with path.open("rb") as stream:
		for chunk in iter(lambda: stream.read(1024 * 1024), b""):
			digest.update(chunk)
	return digest.hexdigest()


def _canonical_sha256(value: Any) -> str:
	payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
	return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _load_split_records(
	dataset_dir: Path,
	manifest: dict[str, Any],
	split_name: str,
) -> tuple[list[dict[str, Any]], str]:
	split_path = dataset_dir / f"{split_name}.jsonl"
	file_hashes = manifest.get("file_sha256")
	if not isinstance(file_hashes, dict):
		raise TypeError("Verified corpus manifest file_sha256 must be an object")
	expected_hash = file_hashes.get(split_path.name)
	if expected_hash is None:
		raise ValueError(f"Verified corpus manifest has no {split_name} split checksum")
	if not isinstance(expected_hash, str):
		raise TypeError(f"Verified corpus manifest {split_name} checksum must be text")
	actual_hash = _sha256_file(split_path)
	if actual_hash != expected_hash:
		raise ValueError(f"{split_name.capitalize()} split checksum does not match the verified corpus manifest")
	records = []
	with split_path.open(encoding="utf-8") as stream:
		for line_number, line in enumerate(stream, start=1):
			record = json.loads(line)
			if not isinstance(record, dict):
				raise TypeError(f"Invalid {split_name} record at line {line_number}")
			text = record.get("text")
			if not isinstance(text, str) or not text.strip():
				raise ValueError(f"Invalid {split_name} text at line {line_number}")
			if record.get("approval_status") not in (
				"APPROVED_FOR_TRAINING", "APPROVED_WITH_CONDITIONS"
			):
				raise ValueError(f"Non-approved document found in {split_name} split at line {line_number}")
			if record.get("license_verification_status") != "verified":
				raise ValueError(
					f"Unverified licence found in {split_name} split at line {line_number}")
			approvals = record.get("authority_approvals")
			if not isinstance(approvals, list) or {
				item.get("authority_role") for item in approvals if isinstance(item, dict)
			} != {
				"Data Compliance Officer",
				"Approved Mental Health Professional",
				"Chief Executive Officer",
			}:
				raise ValueError(f"Missing three-authority approval in {split_name} split at line {line_number}")
			if record.get("assigned_split") != split_name:
				raise ValueError(f"Record has an invalid split assignment at line {line_number}")
			records.append(record)
	if not records:
		raise ValueError(f"Verified {split_name} split is empty")
	return records, actual_hash


def _write_vocabulary(
	tokenizer: SentencePieceTokenizer | WordPieceTokenizer | ByteLevelBPETokenizer,
	output: Path,
) -> None:
	if isinstance(tokenizer, SentencePieceTokenizer):
		import sentencepiece as spm
		processor = spm.SentencePieceProcessor(model_file=str(tokenizer.model_path))
		vocabulary = {processor.id_to_piece(index): index for index in range(processor.get_piece_size())}
		(output / "tokenizer.vocab").write_text(
			"".join(f"{token}\t{processor.get_score(index)}\n" for token, index in vocabulary.items()),
			encoding="utf-8",
		)
	else:
		vocabulary = tokenizer.tokenizer.get_vocab()
		ordered_tokens = sorted(vocabulary, key=vocabulary.__getitem__)
		(output / "vocab.txt").write_text("\n".join(ordered_tokens) + "\n", encoding="utf-8")
	(output / "token_to_id.json").write_text(
		json.dumps(vocabulary, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")


def _train_sentencepiece(
	texts: Sequence[str], output: Path, *, algorithm: str, vocab_size: int,
	character_coverage: float,
) -> SentencePieceTokenizer:
	try:
		import sentencepiece as spm
	except ImportError as exc:
		raise RuntimeError("Install pamha-core[tokenizer] for SentencePiece training") from exc
	model_type = {"bpe": "bpe", "unigram": "unigram"}[algorithm]
	corpus_path = output / ".training-corpus.txt"
	corpus_path.write_text("\n".join(texts), encoding="utf-8")
	try:
		spm.SentencePieceTrainer.train(
			input=str(corpus_path),
			model_prefix=str(output / "tokenizer"),
			model_type=model_type,
			vocab_size=vocab_size,
			pad_id=0,
			bos_id=1,
			eos_id=2,
			unk_id=3,
			pad_piece=SPECIAL_TOKENS["pad_token"],
			bos_piece=SPECIAL_TOKENS["bos_token"],
			eos_piece=SPECIAL_TOKENS["eos_token"],
			unk_piece=SPECIAL_TOKENS["unk_token"],
			character_coverage=character_coverage,
			hard_vocab_limit=False,
			shuffle_input_sentence=False,
			num_threads=1,
			minloglevel=2,
		)
	finally:
		corpus_path.unlink(missing_ok=True)
	return SentencePieceTokenizer(output / "tokenizer.model")


def _train_wordpiece(texts: Sequence[str], output: Path, vocab_size: int) -> WordPieceTokenizer:
	try:
		from tokenizers import (
			Tokenizer,
			decoders,
			models,
			normalizers,
			pre_tokenizers,
			trainers,
		)
	except ImportError as exc:
		raise RuntimeError("Install pamha-core[tokenizer] for WordPiece training") from exc
	tokenizer = Tokenizer(models.WordPiece(unk_token="[UNK]", max_input_chars_per_word=1000))
	tokenizer.normalizer = normalizers.NFKC()
	tokenizer.pre_tokenizer = pre_tokenizers.BertPreTokenizer()
	tokenizer.decoder = decoders.WordPiece(prefix="##")
	trainer = trainers.WordPieceTrainer(
		vocab_size=vocab_size,
		min_frequency=2,
		special_tokens=list(WORDPIECE_SPECIAL_TOKENS),
		continuing_subword_prefix="##",
	)
	tokenizer.train_from_iterator(texts, trainer=trainer, length=len(texts))
	tokenizer.save(str(output / "tokenizer.model.json"))
	return WordPieceTokenizer(output / "tokenizer.model.json")


def _train_bytelevel_bpe(
	texts: Sequence[str],
	output: Path,
	vocab_size: int,
) -> ByteLevelBPETokenizer:
	if vocab_size < 260:
		raise ValueError("Byte-level BPE vocabulary must reserve at least 256 byte symbols and 4 special tokens")
	try:
		from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers
	except ImportError as exc:
		raise RuntimeError("Install pamha-core[tokenizer] for byte-level BPE training") from exc
	tokenizer = Tokenizer(models.BPE(unk_token="<unk>"))
	tokenizer.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
	tokenizer.decoder = decoders.ByteLevel()
	trainer = trainers.BpeTrainer(
		vocab_size=vocab_size,
		min_frequency=2,
		special_tokens=["<pad>", "<s>", "</s>", "<unk>"],
		initial_alphabet=pre_tokenizers.ByteLevel.alphabet(),
	)
	tokenizer.train_from_iterator(texts, trainer=trainer, length=len(texts))
	model_path = output / "tokenizer.model.json"
	tokenizer.save(str(model_path))
	return ByteLevelBPETokenizer(model_path)


def _train_one(
	texts: Sequence[str], output: Path, *, algorithm: str, vocab_size: int,
	character_coverage: float,
) -> SentencePieceTokenizer | WordPieceTokenizer | ByteLevelBPETokenizer:
	if algorithm == "bytelevel_bpe":
		return _train_bytelevel_bpe(texts, output, vocab_size)
	if algorithm in ("bpe", "unigram"):
		return _train_sentencepiece(
			texts, output, algorithm=algorithm, vocab_size=vocab_size,
			character_coverage=character_coverage)
	if algorithm == "wordpiece":
		return _train_wordpiece(texts, output, vocab_size)
	raise ValueError(f"Unsupported tokenizer algorithm: {algorithm}")


def _coverage(
	tokenizer: SentencePieceTokenizer | WordPieceTokenizer | ByteLevelBPETokenizer,
	terms: Sequence[str],
) -> dict[str, Any]:
	covered = []
	term_token_counts = {}
	for term in terms:
		ids = tokenizer.encode(term, add_bos=False, add_eos=False)
		term_token_counts[term] = len(ids)
		if ids and tokenizer.unk_id not in ids:
			covered.append(term)
	return {
		"probe_terms": list(terms),
		"covered_terms": covered,
		"covered_term_count": len(covered),
		"coverage_fraction": len(covered) / max(1, len(terms)),
		"tokens_per_term": term_token_counts,
		"training_inclusion": "evaluation-only terms; not added to tokenizer training data",
	}


def evaluate_tokenizer(
	tokenizer: SentencePieceTokenizer | WordPieceTokenizer | ByteLevelBPETokenizer,
	documents: Sequence[str],
	*,
	specialist_terms: Sequence[str] = SPECIALIST_TERMS,
) -> dict[str, Any]:
	if not documents:
		raise ValueError("At least one evaluation document is required")
	token_count = 0
	unknown_count = 0
	total_bytes = 0
	exact_round_trips = 0
	total_similarity = 0.0
	start = time.perf_counter()
	for text in documents:
		ids = tokenizer.encode(text)
		token_count += len(ids)
		unknown_count += sum(token_id == tokenizer.unk_id for token_id in ids)
		total_bytes += len(text.encode("utf-8"))
		decoded = tokenizer.decode(ids)
		target = text if isinstance(tokenizer, ByteLevelBPETokenizer) else unicodedata.normalize("NFKC", text)
		if decoded == target:
			exact_round_trips += 1
		total_similarity += SequenceMatcher(None, decoded, target).ratio()
	elapsed = max(time.perf_counter() - start, 1e-12)
	content_tokens = max(0, token_count - 2 * len(documents))
	return {
		"document_count": len(documents),
		"utf8_bytes": total_bytes,
		"token_count_including_boundaries": token_count,
		"content_token_count": content_tokens,
		"utf8_bytes_per_content_token": total_bytes / max(1, content_tokens),
		"average_tokens_per_document": token_count / len(documents),
		"unknown_token_count": unknown_count,
		"unknown_token_frequency": unknown_count / max(1, token_count),
		"encoding_seconds": elapsed,
		"encoding_documents_per_second": len(documents) / elapsed,
		"encoding_tokens_per_second": token_count / elapsed,
		"decoded_exact_document_rate": exact_round_trips / len(documents),
		"decoded_character_similarity": total_similarity / len(documents),
		"specialist_term_coverage": _coverage(tokenizer, specialist_terms),
		"metric_notes": {
			"compression": "UTF-8 input bytes per content token; special boundary tokens excluded",
			"unknown_frequency": "UNK token IDs divided by all encoded IDs, including BOS/EOS",
			"decoding_accuracy": "Exact NFKC-normalized document round-trip rate and mean character similarity",
			"speed": "Single-process in-memory evaluation; descriptive, hardware-dependent",
		},
	}


def _write_candidate(
	texts: Sequence[str],
	validation_texts: Sequence[str],
	validation_records: Sequence[dict[str, Any]],
	output: Path,
	*,
	algorithm: str,
	vocab_size: int,
	character_coverage: float,
	dataset_manifest: dict[str, Any],
	training_corpus_sha256: str,
	training_sample_sha256: str,
	validation_corpus_sha256: str,
	composition_report: dict[str, Any] | None,
	specialist_terms: Sequence[str],
) -> dict[str, Any]:
	output.mkdir(parents=True)
	started = time.perf_counter()
	tokenizer = _train_one(
		texts, output, algorithm=algorithm, vocab_size=vocab_size,
		character_coverage=character_coverage)
	metadata = tokenizer.metadata()
	if (metadata["pad_id"], metadata["bos_id"], metadata["eos_id"], metadata["unk_id"]) != (0, 1, 2, 3):
		raise ValueError("Tokenizer special-token IDs must be PAD=0, BOS=1, EOS=2, UNK=3")
	if algorithm == "wordpiece":
		metadata["pad_token"], metadata["bos_token"], metadata["eos_token"], metadata["unk_token"] = (
			WORDPIECE_SPECIAL_TOKENS)
	else:
		metadata.update({name: SPECIAL_TOKENS[name] for name in (
			"pad_token", "bos_token", "eos_token", "unk_token")})
	metadata.update({
		"requested_vocab_size": vocab_size,
		"dataset_version": dataset_manifest["dataset_version"],
		"dataset_identity": dataset_manifest["dataset_identity"],
		"training_corpus_sha256": training_corpus_sha256,
		"training_sample_sha256": training_sample_sha256,
		"validation_corpus_sha256": validation_corpus_sha256,
		"algorithm": algorithm,
		"pretrained_assets_used": False,
	})
	_write_vocabulary(tokenizer, output)
	config = {
		"schema_version": 1,
		"algorithm": algorithm,
		"requested_vocab_size": vocab_size,
		"actual_vocab_size": tokenizer.vocab_size,
		"normalization": (
			"none; reversible UTF-8 byte mapping" if algorithm == "bytelevel_bpe"
			else "Unicode NFKC; SentencePiece nmt_nfkc or WordPiece NFKC"),
		"byte_fallback": algorithm == "bytelevel_bpe",
		"character_coverage": character_coverage if algorithm in ("bpe", "unigram") else None,
		"training_split": "train.jsonl only",
		"evaluation_split": "validation.jsonl only",
		"dataset_version": dataset_manifest["dataset_version"],
		"dataset_identity": dataset_manifest["dataset_identity"],
		"training_corpus_sha256": training_corpus_sha256,
		"training_sample_sha256": training_sample_sha256,
		"validation_corpus_sha256": validation_corpus_sha256,
		"special_tokens": SPECIAL_TOKENS if algorithm != "wordpiece" else {
			"pad_token": "[PAD]", "bos_token": "[BOS]", "eos_token": "[EOS]", "unk_token": "[UNK]",
			"pad_id": 0, "bos_id": 1, "eos_id": 2, "unk_id": 3,
		},
		"pretrained_assets_used": False,
	}
	(output / "tokenizer_config.json").write_text(
		json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
	evaluation = evaluate_tokenizer(
		tokenizer, validation_texts, specialist_terms=specialist_terms)
	grouped_texts: dict[str, list[str]] = {}
	for record in validation_records:
		text = record["text"]
		for dimension in ("language", "tokenizer_category"):
			value = record.get(dimension)
			if isinstance(value, str) and value:
				grouped_texts.setdefault(f"{dimension}:{value}", []).append(text)
	evaluation["group_metrics"] = {}
	for group, group_documents in sorted(grouped_texts.items()):
		group_metrics = evaluate_tokenizer(tokenizer, group_documents, specialist_terms=())
		group_metrics.pop("specialist_term_coverage")
		evaluation["group_metrics"][group] = group_metrics
	evaluation.update({
		"algorithm": algorithm,
		"requested_vocab_size": vocab_size,
		"actual_vocab_size": tokenizer.vocab_size,
		"dataset_version": dataset_manifest["dataset_version"],
		"dataset_identity": dataset_manifest["dataset_identity"],
		"training_corpus_sha256": training_corpus_sha256,
		"training_sample_sha256": training_sample_sha256,
		"evaluation_split": "validation.jsonl",
		"validation_corpus_sha256": validation_corpus_sha256,
		"corpus_composition": composition_report,
	})
	(output / "evaluation.json").write_text(
		json.dumps(evaluation, ensure_ascii=False, indent=2), encoding="utf-8")
	model_name = "tokenizer.model.json" if algorithm in ("wordpiece", "bytelevel_bpe") else "tokenizer.model"
	version_assets = {
		name: _sha256_file(output / name)
		for name in (model_name, "token_to_id.json", "tokenizer_config.json")
	}
	vocab_name = "vocab.txt" if algorithm in ("wordpiece", "bytelevel_bpe") else "tokenizer.vocab"
	version_assets[vocab_name] = _sha256_file(output / vocab_name)
	artifact_hash = _canonical_sha256(version_assets)
	metadata["tokenizer_version"] = f"pamha-tok-v1-{artifact_hash[:16]}"
	(output / "tokenizer.json").write_text(
		json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
	log = [
		"PAMHA-Core tokenizer training",
		f"algorithm={algorithm}",
		f"requested_vocab_size={vocab_size}",
		f"actual_vocab_size={tokenizer.vocab_size}",
		f"dataset_version={dataset_manifest['dataset_version']}",
		f"training_corpus_sha256={training_corpus_sha256}",
		f"training_sample_sha256={training_sample_sha256}",
		"evaluation_split=validation.jsonl",
		f"validation_corpus_sha256={validation_corpus_sha256}",
		"pretrained_assets_used=false",
		f"elapsed_seconds={time.perf_counter() - started:.6f}",
	]
	(output / "training.log").write_text("\n".join(log) + "\n", encoding="utf-8")
	checksummed = sorted(path for path in output.rglob("*") if path.is_file() and path.name != "artifact.json")
	artifact = {
		"schema_version": 1,
		"tokenizer_version": metadata["tokenizer_version"],
		"algorithm": algorithm,
		"vocabulary_size": tokenizer.vocab_size,
		"dataset_version": dataset_manifest["dataset_version"],
		"dataset_identity": dataset_manifest["dataset_identity"],
		"training_corpus_sha256": training_corpus_sha256,
		"training_sample_sha256": training_sample_sha256,
		"validation_corpus_sha256": validation_corpus_sha256,
		"files": {path.relative_to(output).as_posix(): _sha256_file(path) for path in checksummed},
		"corpus_composition": composition_report,
	}
	artifact["manifest_sha256"] = _canonical_sha256(artifact)
	(output / "artifact.json").write_text(
		json.dumps(artifact, ensure_ascii=False, indent=2), encoding="utf-8")
	return evaluation


def train_tokenizer_experiments(
	dataset_dir: Path,
	output_dir: Path,
	*,
	algorithms: Sequence[str] = ("bytelevel_bpe",),
	vocab_sizes: Sequence[int] = (16000, 32000, 48000),
	selected_algorithm: str = "bytelevel_bpe",
	selected_vocab_size: int = 32000,
	character_coverage: float = 0.9995,
	composition: dict[str, Any] | None = None,
	specialist_benchmark: Path | None = None,
) -> Path:
	"""Train and evaluate local tokenizer candidates from a verified corpus train split."""
	if not algorithms or any(algorithm not in ALGORITHMS for algorithm in algorithms):
		raise ValueError(f"algorithms must be selected from: {', '.join(ALGORITHMS)}")
	if not vocab_sizes or any(isinstance(size, bool) or not isinstance(size, int) or size < 8 for size in vocab_sizes):
		raise ValueError("vocab_sizes must contain integers of at least 8")
	if "bytelevel_bpe" in algorithms and any(size < 260 for size in vocab_sizes):
		raise ValueError("bytelevel_bpe vocab_sizes must be at least 260")
	if selected_algorithm not in algorithms or selected_vocab_size not in vocab_sizes:
		raise ValueError("Selected tokenizer algorithm and vocabulary size must be included in the experiment grid")
	if not 0 < character_coverage <= 1:
		raise ValueError("character_coverage must be in (0, 1]")
	from ..data.preparation import verify_prepared_approvals, verify_prepared_dataset

	dataset_dir = dataset_dir.resolve(strict=True)
	dataset_manifest = verify_prepared_dataset(dataset_dir)
	tokenizer_approval_snapshot = verify_prepared_approvals(
		dataset_manifest, purpose="tokenizer_fitting")
	if tokenizer_approval_snapshot is None:
		raise RuntimeError("Tokenizer-fitting approval snapshot was not created")
	training_records, training_corpus_sha256 = _load_split_records(
		dataset_dir, dataset_manifest, "train")
	validation_records, validation_corpus_sha256 = _load_split_records(
		dataset_dir, dataset_manifest, "validation")
	composition_report = None
	if composition is not None:
		if not isinstance(composition, dict):
			raise TypeError("composition must be a JSON object")
		composition_report = composition
		training_records, composition_report = balance_training_records(
			training_records,
			proportions=composition.get("target_proportions", {}),
			max_source_fraction=composition.get("max_source_fraction", 0.25),
			max_absolute_deviation=composition.get("max_absolute_deviation", 0.05),
			seed=composition.get("seed", 42),
		)
	texts = [record["text"] for record in training_records]
	validation_texts = [record["text"] for record in validation_records]
	training_sample_sha256 = _canonical_sha256([
		{
			"document_id": record["document_id"],
			"source_id": record["source_id"],
			"tokenizer_category": record.get("tokenizer_category"),
			"processed_sha256": record["processed_sha256"],
		}
		for record in training_records
	])
	benchmark = (
		load_specialist_term_benchmark(specialist_benchmark)
		if specialist_benchmark is not None
		else None
	)
	specialist_terms = benchmark["terms"] if benchmark else SPECIALIST_TERMS
	output_dir = output_dir.resolve()
	output_dir.parent.mkdir(parents=True, exist_ok=True)
	if output_dir.exists():
		raise FileExistsError(f"Refusing to overwrite tokenizer experiment output: {output_dir}")
	staging = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}-", dir=output_dir.parent))
	try:
		candidate_results = []
		candidate_paths = {}
		for algorithm in algorithms:
			for vocab_size in vocab_sizes:
				verify_prepared_approvals(
					dataset_manifest,
					purpose="tokenizer_fitting",
					purpose_snapshot=tokenizer_approval_snapshot,
				)
				candidate_id = f"{algorithm}-vocab-{vocab_size}"
				candidate_path = staging / "candidates" / candidate_id
				result = _write_candidate(
					texts, validation_texts, validation_records, candidate_path,
					algorithm=algorithm, vocab_size=vocab_size,
					character_coverage=character_coverage,
					dataset_manifest=dataset_manifest,
					training_corpus_sha256=training_corpus_sha256,
					training_sample_sha256=training_sample_sha256,
					validation_corpus_sha256=validation_corpus_sha256,
					composition_report=composition_report,
					specialist_terms=specialist_terms)
				candidate_paths[(algorithm, vocab_size)] = candidate_path
				candidate_results.append(result)
		selected_path = candidate_paths[(selected_algorithm, selected_vocab_size)]
		shutil.copytree(selected_path, staging / "selected")
		report = {
			"schema_version": 1,
			"dataset_version": dataset_manifest["dataset_version"],
			"dataset_identity": dataset_manifest["dataset_identity"],
			"tokenizer_approval_snapshot": tokenizer_approval_snapshot,
			"training_corpus_sha256": training_corpus_sha256,
			"training_sample_sha256": training_sample_sha256,
			"evaluation_split": "validation.jsonl",
			"validation_corpus_sha256": validation_corpus_sha256,
			"corpus_composition": composition_report,
			"specialist_benchmark": (
				benchmark["metadata"] if benchmark else {
					"status": "not_provided",
					"required_unique_term_count": 5000,
					"probe_term_count": len(SPECIALIST_TERMS),
				}
			),
			"algorithms": list(algorithms),
			"vocabulary_sizes": list(vocab_sizes),
			"selected_candidate": {
				"algorithm": selected_algorithm,
				"requested_vocab_size": selected_vocab_size,
				"tokenizer_version": json.loads(
					(staging / "selected" / "tokenizer.json").read_text(encoding="utf-8"))["tokenizer_version"],
			},
			"candidates": candidate_results,
			"selection_note": (
				"Candidate metrics are measured on the disjoint validation split of this approved corpus "
				"version. The selected candidate is an explicit configuration choice; do not infer a "
				"production optimum from vocabulary size alone."
			),
			"python_version": platform.python_version(),
		}
		(staging / "evaluation_report.json").write_text(
			json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
		verify_prepared_approvals(
			dataset_manifest,
			purpose="tokenizer_fitting",
			purpose_snapshot=tokenizer_approval_snapshot,
		)
		os.replace(staging, output_dir)
		return output_dir / "selected"
	except Exception:
		shutil.rmtree(staging, ignore_errors=True)
		raise


def validate_tokenizer_for_dataset(tokenizer_dir: Path, dataset_dir: Path) -> dict[str, Any]:
	"""Verify tokenizer provenance against the prepared training split."""
	from ..data.preparation import verify_prepared_dataset

	dataset_dir = dataset_dir.resolve(strict=True)
	manifest = verify_prepared_dataset(dataset_dir)
	tokenizer_dir = tokenizer_dir.resolve(strict=True)
	tokenizer_metadata = json.loads((tokenizer_dir / "tokenizer.json").read_text(encoding="utf-8"))
	if not isinstance(tokenizer_metadata, dict):
		raise TypeError("Tokenizer metadata must be a JSON object")
	artifact_path = tokenizer_dir / "artifact.json"
	if not artifact_path.is_file():
		return _validate_prepared_tokenizer_copy(
			tokenizer_dir, dataset_dir, manifest, tokenizer_metadata
		)
	artifact_manifest = json.loads(artifact_path.read_text(encoding="utf-8"))
	if artifact_manifest.get("tokenizer_version") != tokenizer_metadata.get("tokenizer_version"):
		raise ValueError("Tokenizer artifact and tokenizer metadata versions do not match")
	if artifact_manifest.get("algorithm") != tokenizer_metadata.get("algorithm"):
		raise ValueError("Tokenizer artifact and tokenizer metadata algorithms do not match")
	if artifact_manifest.get("vocabulary_size") != tokenizer_metadata.get("vocab_size"):
		raise ValueError("Tokenizer artifact and tokenizer metadata vocabulary sizes do not match")
	if artifact_manifest.get("training_sample_sha256") != tokenizer_metadata.get("training_sample_sha256"):
		raise ValueError("Tokenizer artifact and metadata training samples do not match")
	if artifact_manifest.get("validation_corpus_sha256") != tokenizer_metadata.get("validation_corpus_sha256"):
		raise ValueError("Tokenizer artifact and metadata validation splits do not match")
	if tokenizer_metadata.get("dataset_version") != manifest["dataset_version"]:
		raise ValueError("Standalone tokenizer was trained from a different dataset version")
	if tokenizer_metadata.get("dataset_identity") != manifest["dataset_identity"]:
		raise ValueError("Standalone tokenizer was trained from a different dataset identity")
	if tokenizer_metadata.get("training_corpus_sha256") != manifest["file_sha256"].get("train.jsonl"):
		raise ValueError("Standalone tokenizer training split checksum does not match the dataset")
	required_assets = {"tokenizer.json", "token_to_id.json", "tokenizer_config.json"}
	if tokenizer_metadata.get("type") == "sentencepiece":
		required_assets.update(("tokenizer.model", "tokenizer.vocab"))
	elif tokenizer_metadata.get("type") == "wordpiece" or tokenizer_metadata.get("type") == "bytelevel_bpe":
		required_assets.update(("tokenizer.model.json", "vocab.txt"))
	else:
		raise ValueError("Standalone tokenizer artifact has an unsupported tokenizer type")
	if not required_assets.issubset(artifact_manifest.get("files", {})):
		raise ValueError("Standalone tokenizer artifact is missing required model or vocabulary files")
	unsigned = dict(artifact_manifest)
	claimed_hash = unsigned.pop("manifest_sha256", None)
	if claimed_hash != _canonical_sha256(unsigned):
		raise ValueError("Standalone tokenizer artifact manifest checksum mismatch")
	for relative, expected_hash in artifact_manifest["files"].items():
		path = (tokenizer_dir / relative).resolve()
		if not path.is_relative_to(tokenizer_dir) or not path.is_file():
			raise ValueError(f"Missing or unsafe tokenizer artifact file: {relative}")
		if _sha256_file(path) != expected_hash:
			raise ValueError(f"Tokenizer artifact checksum mismatch: {relative}")
	return tokenizer_metadata


def _validate_prepared_tokenizer_copy(
	tokenizer_dir: Path,
	dataset_dir: Path,
	manifest: dict[str, Any],
	tokenizer_metadata: dict[str, Any],
) -> dict[str, Any]:
	"""Validate the corpus-bundled tokenizer copied into a training output."""
	prepared_manifest_path = dataset_dir / "dataset_manifest.json"
	copied_manifest_path = tokenizer_dir / "dataset_manifest.json"
	if not copied_manifest_path.is_file() or (
		_sha256_file(copied_manifest_path) != _sha256_file(prepared_manifest_path)
	):
		raise ValueError("Bundled tokenizer is missing its matching prepared-dataset manifest")

	prepared_tokenizer = manifest.get("tokenizer", {})
	if any(prepared_tokenizer.get(key) != value for key, value in tokenizer_metadata.items()):
		raise ValueError("Bundled tokenizer metadata does not match the prepared dataset")
	if tokenizer_metadata.get("type") != "sentencepiece":
		raise ValueError("Only the prepared SentencePiece tokenizer can omit an artifact manifest")

	for relative in ("tokenizer.json", "tokenizer.model"):
		expected_hash = manifest.get("file_sha256", {}).get(f"tokenizer/{relative}")
		path = tokenizer_dir / relative
		if not isinstance(expected_hash, str) or not path.is_file():
			raise ValueError(f"Prepared dataset is missing its bundled tokenizer checksum: {relative}")
		if _sha256_file(path) != expected_hash:
			raise ValueError(f"Bundled tokenizer checksum does not match the prepared dataset: {relative}")

	for field, expected in (
		("dataset_version", manifest.get("dataset_version")),
		("training_corpus_sha256", manifest.get("file_sha256", {}).get("train.jsonl")),
	):
		if tokenizer_metadata.get(field) != expected:
			raise ValueError(f"Bundled tokenizer {field} does not match the prepared dataset")
	return tokenizer_metadata
