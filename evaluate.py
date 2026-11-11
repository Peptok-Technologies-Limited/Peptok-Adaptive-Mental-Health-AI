from __future__ import annotations

import argparse
from pathlib import Path

from pamha_core.evaluation.unseen import (
    UnseenEvaluationConfig,
    evaluate_unseen_corpus,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Evaluate a PAMHA-Core checkpoint on the verified held-out test split"
    )
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--config", type=Path, default=Path("configs/evaluation/unseen-v1.json")
    )
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    parser.add_argument(
        "--qualitative",
        action="store_true",
        help="Generate controlled prompts for separate human review",
    )
    args = parser.parse_args()
    try:
        config = UnseenEvaluationConfig.load(args.config)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(f"Evaluation configuration is invalid: {exc}")
    device = args.device
    if device == "auto":
        import torch

        device = "cuda" if torch.cuda.is_available() else "cpu"
    try:
        report = evaluate_unseen_corpus(
            args.dataset_dir,
            args.model_dir,
            args.output_dir,
            config,
            device=device,
            run_qualitative=args.qualitative,
        )
    except (OSError, TypeError, ValueError, RuntimeError) as exc:
        parser.error(f"Unseen-document evaluation failed: {exc}")
    print(f"status={report['status']}")
    print(f"unseen_claim_eligible={report['leakage']['unseen_claim_eligible']}")
    print(f"test_documents={report['metrics']['document_count']}")
    print(f"test_loss={report['metrics']['overall']['test_loss']}")
    print(f"perplexity={report['metrics']['overall']['perplexity']}")
    print(f"report={args.output_dir.resolve() / 'evaluation_report.md'}")


if __name__ == "__main__":
    main()
