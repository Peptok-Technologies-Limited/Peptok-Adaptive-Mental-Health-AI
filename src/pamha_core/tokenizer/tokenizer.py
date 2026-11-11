from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any


class ByteTokenizer:
	vocab_size = 259
	pad_id, bos_id, eos_id, unk_id = 0, 1, 2, None

	def encode(self, text: str, add_bos: bool = True, add_eos: bool = True) -> list[int]:
		ids = [byte + 3 for byte in text.encode("utf-8", errors="replace")]
		return ([self.bos_id] if add_bos else []) + ids + ([self.eos_id] if add_eos else [])

	def decode(self, ids: list[int]) -> str:
		return bytes(token - 3 for token in ids if 3 <= token < self.vocab_size).decode("utf-8", errors="replace")

	def metadata(self) -> dict[str, Any]:
		return {"type": "byte", "vocab_size": self.vocab_size, "pad_id": self.pad_id,
				"bos_id": self.bos_id, "eos_id": self.eos_id, "unk_id": self.unk_id}

	def save(self, directory: Path) -> None:
		directory.mkdir(parents=True, exist_ok=True)
		(directory / "tokenizer.json").write_text(json.dumps(self.metadata(), indent=2), encoding="utf-8")


class SentencePieceTokenizer:
	def __init__(self, model_path: Path):
		import sentencepiece as spm
		self.model_path = model_path
		self.sp = spm.SentencePieceProcessor(model_file=str(model_path))
		self.vocab_size = self.sp.get_piece_size()
		self.pad_id, self.bos_id = self.sp.pad_id(), self.sp.bos_id()
		self.eos_id, self.unk_id = self.sp.eos_id(), self.sp.unk_id()

	def encode(self, text: str, add_bos: bool = True, add_eos: bool = True) -> list[int]:
		ids = self.sp.encode(text, out_type=int)
		return ([self.bos_id] if add_bos and self.bos_id >= 0 else []) + ids + (
			[self.eos_id] if add_eos and self.eos_id >= 0 else [])

	def decode(self, ids: list[int]) -> str:
		special = {self.pad_id, self.bos_id, self.eos_id}
		return self.sp.decode([token for token in ids if token not in special])

	def metadata(self) -> dict[str, Any]:
		return {"type": "sentencepiece", "vocab_size": self.vocab_size, "pad_id": self.pad_id,
				"bos_id": self.bos_id, "eos_id": self.eos_id, "unk_id": self.unk_id}

	def save(self, directory: Path) -> None:
		directory.mkdir(parents=True, exist_ok=True)
		target = directory / "tokenizer.model"
		if self.model_path.resolve() != target.resolve():
			shutil.copyfile(self.model_path, target)
		(directory / "tokenizer.json").write_text(json.dumps(self.metadata(), indent=2), encoding="utf-8")


class WordPieceTokenizer:
	def __init__(self, model_path: Path):
		try:
			from tokenizers import Tokenizer
		except ImportError as exc:
			raise RuntimeError("Install pamha-core[tokenizer] for WordPiece support") from exc
		self.model_path = model_path
		self.tokenizer = Tokenizer.from_file(str(model_path))
		self.vocab_size = self.tokenizer.get_vocab_size()
		vocabulary = self.tokenizer.get_vocab()
		self.pad_id = vocabulary.get("[PAD]")
		self.bos_id = vocabulary.get("[BOS]")
		self.eos_id = vocabulary.get("[EOS]")
		self.unk_id = vocabulary.get("[UNK]")
		if (self.pad_id, self.bos_id, self.eos_id, self.unk_id) != (0, 1, 2, 3):
			raise ValueError("WordPiece special-token IDs must be PAD=0, BOS=1, EOS=2, UNK=3")

	def encode(self, text: str, add_bos: bool = True, add_eos: bool = True) -> list[int]:
		ids = self.tokenizer.encode(text, add_special_tokens=False).ids
		return ([self.bos_id] if add_bos else []) + ids + ([self.eos_id] if add_eos else [])

	def decode(self, ids: list[int]) -> str:
		special_ids = {self.pad_id, self.bos_id, self.eos_id}
		return self.tokenizer.decode([token for token in ids if token not in special_ids],
									skip_special_tokens=False)

	def metadata(self) -> dict[str, Any]:
		return {"type": "wordpiece", "vocab_size": self.vocab_size, "pad_id": self.pad_id,
				"bos_id": self.bos_id, "eos_id": self.eos_id, "unk_id": self.unk_id}

	def save(self, directory: Path) -> None:
		directory.mkdir(parents=True, exist_ok=True)
		target = directory / "tokenizer.model.json"
		if self.model_path.resolve() != target.resolve():
			shutil.copyfile(self.model_path, target)
		(directory / "tokenizer.json").write_text(json.dumps(self.metadata(), indent=2), encoding="utf-8")


class ByteLevelBPETokenizer:
	def __init__(self, model_path: Path):
		try:
			from tokenizers import Tokenizer
		except ImportError as exc:
			raise RuntimeError("Install pamha-core[tokenizer] for byte-level BPE support") from exc
		self.model_path = model_path
		self.tokenizer = Tokenizer.from_file(str(model_path))
		self.vocab_size = self.tokenizer.get_vocab_size()
		vocabulary = self.tokenizer.get_vocab()
		self.pad_id = vocabulary.get("<pad>")
		self.bos_id = vocabulary.get("<s>")
		self.eos_id = vocabulary.get("</s>")
		self.unk_id = vocabulary.get("<unk>")
		if (self.pad_id, self.bos_id, self.eos_id, self.unk_id) != (0, 1, 2, 3):
			raise ValueError("Byte-level BPE special-token IDs must be PAD=0, BOS=1, EOS=2, UNK=3")

	def encode(self, text: str, add_bos: bool = True, add_eos: bool = True) -> list[int]:
		ids = self.tokenizer.encode(text, add_special_tokens=False).ids
		return ([self.bos_id] if add_bos else []) + ids + ([self.eos_id] if add_eos else [])

	def decode(self, ids: list[int]) -> str:
		special_ids = {self.pad_id, self.bos_id, self.eos_id}
		return self.tokenizer.decode(
			[token for token in ids if token not in special_ids],
			skip_special_tokens=False,
		)

	def metadata(self) -> dict[str, Any]:
		return {
			"type": "bytelevel_bpe",
			"vocab_size": self.vocab_size,
			"pad_id": self.pad_id,
			"bos_id": self.bos_id,
			"eos_id": self.eos_id,
			"unk_id": self.unk_id,
			"byte_fallback": True,
			"normalization": "none",
		}

	def save(self, directory: Path) -> None:
		directory.mkdir(parents=True, exist_ok=True)
		target = directory / "tokenizer.model.json"
		if self.model_path.resolve() != target.resolve():
			shutil.copyfile(self.model_path, target)
		(directory / "tokenizer.json").write_text(
			json.dumps(self.metadata(), indent=2), encoding="utf-8")


def make_tokenizer(documents: list[str], output: Path, vocab_size: int,
				   allow_byte_fallback: bool = False) -> ByteTokenizer | SentencePieceTokenizer:
	if vocab_size < 4:
		raise ValueError("vocab_size must allow the four SentencePiece special/unknown tokens")
	output.mkdir(parents=True, exist_ok=True)
	try:
		import sentencepiece as spm
	except ImportError as exc:
		if not allow_byte_fallback:
			raise RuntimeError("SentencePiece is required; install pamha-core[tokenizer]") from exc
		tokenizer = ByteTokenizer()
		metadata = tokenizer.metadata()
		metadata["requested_vocab_size"] = vocab_size
		metadata["training"] = {"algorithm": "utf8-byte", "fallback": "sentencepiece-unavailable"}
		(output / "tokenizer.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
		return tokenizer
	corpus_path = output / "tokenizer_corpus.txt"
	corpus_path.write_text("\n".join(documents), encoding="utf-8")
	try:
		spm.SentencePieceTrainer.train(
			input=str(corpus_path), model_prefix=str(output / "tokenizer"),
			vocab_size=vocab_size, model_type="bpe", pad_id=0, bos_id=1,
			eos_id=2, unk_id=3, character_coverage=0.9995, hard_vocab_limit=False,
		)
	finally:
		corpus_path.unlink(missing_ok=True)
	tokenizer = SentencePieceTokenizer(output / "tokenizer.model")
	if tokenizer.vocab_size > vocab_size:
		raise ValueError("Trained tokenizer vocabulary exceeds the requested vocabulary size")
	metadata = tokenizer.metadata()
	metadata["requested_vocab_size"] = vocab_size
	metadata["training"] = {"algorithm": "sentencepiece-bpe", "character_coverage": 0.9995,
							"hard_vocab_limit": False}
	(output / "tokenizer.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
	return tokenizer


def load_tokenizer(
	directory: Path,
) -> ByteTokenizer | SentencePieceTokenizer | WordPieceTokenizer | ByteLevelBPETokenizer:
	metadata = json.loads((directory / "tokenizer.json").read_text(encoding="utf-8"))
	if metadata.get("type") == "byte":
		tokenizer = ByteTokenizer()
	elif metadata.get("type") == "sentencepiece":
		tokenizer = SentencePieceTokenizer(directory / "tokenizer.model")
	elif metadata.get("type") == "wordpiece":
		tokenizer = WordPieceTokenizer(directory / "tokenizer.model.json")
	elif metadata.get("type") == "bytelevel_bpe":
		tokenizer = ByteLevelBPETokenizer(directory / "tokenizer.model.json")
	else:
		raise ValueError("Unsupported tokenizer type in tokenizer.json")
	for field in ("vocab_size", "pad_id", "bos_id", "eos_id", "unk_id"):
		if metadata.get(field) != getattr(tokenizer, field):
			raise ValueError(f"Tokenizer metadata mismatch for {field}")
	return tokenizer