from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from pamha_core.tokenizer import train_tokenizer_experiments


def _read_config(path: Path) -> dict[str, Any]:
	value = json.loads(path.read_text(encoding="utf-8"))
	if not isinstance(value, dict):
		raise TypeError("Tokenizer config must be a JSON object")
	return value


def main() -> None:
	parser = argparse.ArgumentParser(
		description="Train PAMHA-Core tokenizers from a verified approved corpus train split")
	parser.add_argument("--dataset-dir", type=Path, required=True,
						help="Verified version directory produced by prepare_corpus.py")
	parser.add_argument("--output", type=Path, required=True,
						help="New independent tokenizer experiment output directory")
	parser.add_argument("--config", type=Path, default=Path("configs/tokenizer-training.json"))
	parser.add_argument(
		"--algorithms",
		nargs="+",
		choices=("bytelevel_bpe", "bpe", "unigram", "wordpiece"),
	)
	parser.add_argument("--vocab-sizes", nargs="+", type=int)
	parser.add_argument(
		"--selected-algorithm",
		choices=("bytelevel_bpe", "bpe", "unigram", "wordpiece"),
	)
	parser.add_argument("--selected-vocab-size", type=int)
	parser.add_argument("--character-coverage", type=float)
	parser.add_argument(
		"--specialist-benchmark",
		type=Path,
		help="Approved JSON benchmark containing at least 5,000 verified unique terms",
	)
	args = parser.parse_args()
	config = _read_config(args.config)
	selected = train_tokenizer_experiments(
		args.dataset_dir,
		args.output,
		algorithms=args.algorithms or config["algorithms"],
		vocab_sizes=args.vocab_sizes or config["vocabulary_sizes"],
		selected_algorithm=args.selected_algorithm or config["selected_algorithm"],
		selected_vocab_size=(
			args.selected_vocab_size if args.selected_vocab_size is not None
			else config["selected_vocabulary_size"]),
		character_coverage=(
			args.character_coverage if args.character_coverage is not None
			else config["character_coverage"]),
		composition=config.get("composition"),
		specialist_benchmark=args.specialist_benchmark,
	)
	print(f"Selected tokenizer: {selected.resolve()}")
	print(f"Evaluation report: {(args.output / 'evaluation_report.json').resolve()}")


if __name__ == "__main__":
	main()
