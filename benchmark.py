from __future__ import annotations

import argparse
from pathlib import Path

import torch

from pamha_core.configs import TrainingConfig
from pamha_core.training.benchmark import benchmark_precisions


def main() -> None:
	parser = argparse.ArgumentParser(description="Benchmark CUDA training precision with synthetic data")
	parser.add_argument("--config", type=Path, default=Path("configs/default.json"))
	parser.add_argument("--batch-size", type=int, default=4)
	parser.add_argument("--warmup-steps", type=int, default=3)
	parser.add_argument("--steps", type=int, default=10)
	args = parser.parse_args()
	if not torch.cuda.is_available():
		parser.error("CUDA is required for fp32/fp16/bf16 comparison")
	config = TrainingConfig.from_json(args.config)
	try:
		results = benchmark_precisions(config.model, args.batch_size, args.warmup_steps, args.steps)
	except (ValueError, RuntimeError) as exc:
		parser.error(str(exc))
	for result in results:
		if result["status"] == "ok":
			print(f"{result['precision']}: {result['steps_per_second']:.3f} steps/s "
				  f"({result['seconds_per_step']:.4f} s/step)")
		else:
			print(f"{result['precision']}: {result['status']}")


if __name__ == "__main__":
	main()
