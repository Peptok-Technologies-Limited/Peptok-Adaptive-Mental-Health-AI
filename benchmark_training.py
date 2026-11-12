from __future__ import annotations

import argparse
import json
from pathlib import Path

from pamha_core.configs import TrainingConfig
from pamha_core.training import benchmark_training_paths


def main() -> None:
	parser = argparse.ArgumentParser(
		description="Compare synthetic baseline and resource-aware training paths",
	)
	parser.add_argument(
		"--config",
		type=Path,
		default=Path("configs/model-debug.json"),
		help="Training config; defaults to a small synthetic benchmark profile",
	)
	parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
	parser.add_argument("--batch-size", type=int)
	parser.add_argument("--accumulation", type=int)
	parser.add_argument("--warmup-steps", type=int, default=3)
	parser.add_argument("--steps", type=int, default=10)
	parser.add_argument("--repeats", type=int, default=3)
	parser.add_argument("--dataloader-workers", type=int)
	parser.add_argument("--activation-checkpointing", action="store_true")
	args = parser.parse_args()
	config = TrainingConfig.from_json(args.config)
	try:
		result = benchmark_training_paths(
			config.model,
			batch_size=(
				args.batch_size if args.batch_size is not None else config.batch_size
			),
			accumulation=(
				args.accumulation
				if args.accumulation is not None else config.accumulation
			),
			warmup_steps=args.warmup_steps,
			steps=args.steps,
			device=args.device,
			dataloader_workers=(
				args.dataloader_workers
				if args.dataloader_workers is not None
				else config.dataloader_workers
			),
			activation_checkpointing=(
				args.activation_checkpointing or config.activation_checkpointing
			),
			seed=config.seed,
			repeats=args.repeats,
		)
	except (RuntimeError, ValueError) as exc:
		parser.error(str(exc))
	print(json.dumps(result, indent=2))


if __name__ == "__main__":
	main()
