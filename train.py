from __future__ import annotations

import argparse
from pathlib import Path

from pamha_core.configs import TrainingConfig
from pamha_core.training import train


def main() -> None:
	parser = argparse.ArgumentParser(description="Train a PAMHA-Core language model")
	parser.add_argument("--dataset-dir", type=Path, required=True,
					 help="Prepared dataset version directory produced by prepare_corpus.py")
	parser.add_argument("--config", type=Path, default=Path("configs/default.json"))
	parser.add_argument("--output", type=Path, default=Path("checkpoints/run"))
	parser.add_argument("--resume", action="store_true")
	parser.add_argument("--cpu", action="store_true")
	parser.add_argument("--precision", choices=("fp32", "fp16", "bf16"),
					 help="Override the precision in the training config")
	args = parser.parse_args()
	config = TrainingConfig.from_json(args.config)
	if args.precision is not None:
		config.precision = args.precision
	train(args.dataset_dir, args.output, config, args.resume, args.cpu)


if __name__ == "__main__":
	main()