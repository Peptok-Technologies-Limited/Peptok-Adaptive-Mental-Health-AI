from __future__ import annotations

import argparse
from pathlib import Path

import torch

from pamha_core.configs import ModelConfig
from pamha_core.data import load_prepared_split, verify_prepared_dataset
from pamha_core.evaluation import evaluate
from pamha_core.model import PAMHACore
from pamha_core.tokenizer import load_tokenizer


def main() -> None:
	parser = argparse.ArgumentParser(description="Evaluate a PAMHA-Core checkpoint")
	parser.add_argument("--dataset-dir", type=Path, required=True)
	parser.add_argument("--model-dir", type=Path, required=True)
	parser.add_argument("--batch-size", type=int, default=16)
	parser.add_argument("--batches", type=int, default=20)
	parser.add_argument("--cpu", action="store_true")
	args = parser.parse_args()
	if args.batch_size < 1 or args.batches < 1:
		parser.error("batch-size and batches must be positive")
	directory = args.model_dir.resolve()
	checkpoint = torch.load(directory / "checkpoint.pt", map_location="cpu", weights_only=False)
	config = ModelConfig(**checkpoint["config"])
	run_manifest = checkpoint["run_manifest"]
	dataset_dir = args.dataset_dir.resolve()
	try:
		dataset_manifest = verify_prepared_dataset(dataset_dir)
	except (OSError, ValueError) as exc:
		parser.error(f"Prepared dataset verification failed: {exc}")
	if (dataset_manifest["dataset_version"] != run_manifest["dataset_version"]
			or dataset_manifest["dataset_identity"] != run_manifest["dataset_identity"]
			or dataset_manifest["manifest_sha256"] != run_manifest["dataset_manifest_sha256"]):
		parser.error("Dataset version/identity does not match the checkpoint run")
	tokenizer = load_tokenizer(dataset_dir / "tokenizer")
	validation_docs = load_prepared_split(dataset_dir, "validation")
	tokens = torch.tensor([token for doc in validation_docs for token in tokenizer.encode(doc)], dtype=torch.long)
	device = torch.device("cuda" if torch.cuda.is_available() and not args.cpu else "cpu")
	model = PAMHACore(config).to(device)
	model.load_state_dict(checkpoint["model"])
	print(f"validation_loss={evaluate(model, tokens, args.batch_size, device, args.batches):.4f}")


if __name__ == "__main__":
	main()