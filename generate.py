from __future__ import annotations

import argparse
from pathlib import Path

from pamha_core.inference import generate


def main() -> None:
	parser = argparse.ArgumentParser(description="Generate text from a PAMHA-Core checkpoint")
	parser.add_argument("--model-dir", type=Path, required=True)
	parser.add_argument("--prompt", required=True)
	parser.add_argument("--max-new-tokens", type=int, default=100)
	parser.add_argument("--temperature", type=float, default=0.8)
	parser.add_argument("--top-k", type=int)
	parser.add_argument("--top-p", type=float, default=1.0)
	parser.add_argument("--repetition-penalty", type=float, default=1.0)
	args = parser.parse_args()
	print(generate(args.model_dir, args.prompt, args.max_new_tokens, args.temperature,
				args.top_k, args.top_p, args.repetition_penalty))


if __name__ == "__main__":
	main()