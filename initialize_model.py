from __future__ import annotations

import argparse
import json
from pathlib import Path

import torch

from pamha_core.configs import ModelConfig
from pamha_core.model import save_initialized_model


def main() -> None:
	parser = argparse.ArgumentParser(
		description="Initialize a PAMHA-Core decoder Transformer from random weights")
	parser.add_argument("--config", type=Path, default=Path("configs/model-small.json"))
	parser.add_argument("--output", type=Path, required=True)
	parser.add_argument("--seed", type=int, default=42)
	parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
	args = parser.parse_args()
	if args.device == "cuda" and not torch.cuda.is_available():
		parser.error("CUDA was requested but is not available")
	config_data = json.loads(args.config.read_text(encoding="utf-8"))
	if not isinstance(config_data, dict):
		raise TypeError("Model config must be a JSON object")
	config = ModelConfig(**config_data)
	report = save_initialized_model(args.output, config, args.seed, args.device)
	print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
	main()
