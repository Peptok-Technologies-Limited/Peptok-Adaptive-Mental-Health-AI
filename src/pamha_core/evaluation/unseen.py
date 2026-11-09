from __future__ import annotations

import csv
import hashlib
import html
import json
import math
import os
import platform
import re
import tempfile
import time
import unicodedata
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

import torch
import torch.nn.functional as F

from .. import __version__
from ..configs import ModelConfig
from ..data.cleaning import document_digest, near_duplicate_pairs
from ..data.preparation import verify_prepared_dataset
from ..model import PAMHACore
from ..tokenizer import load_tokenizer
from ..tokenizer.training import validate_tokenizer_for_dataset
from ..training.checkpoint import load_checkpoint_payload

_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_QUALITATIVE_PROMPTS = (
    {
        "case_id": "general-language",
        "category": "general_language",
        "prompt": "Continue in clear, natural English: A learner is planning a quiet study session. Their friend asks how they will begin. The learner replies:",
    },
    {
        "case_id": "educational-material",
        "category": "educational_material",
        "prompt": "Explain one practical way a student can check their understanding after reading a short lesson. Keep the explanation concise:",
    },
    {
        "case_id": "psychology",
        "category": "psychology_behavioural_science",
        "prompt": "Give a plain-language educational explanation of how repeated cues can influence habits. Avoid diagnosis or claims about a specific person:",
    },
    {
        "case_id": "emotional-literacy",
        "category": "emotional_literacy",
        "prompt": "Describe a respectful way someone might name and communicate a difficult feeling:",
    },
    {
        "case_id": "mental-health-education",
        "category": "mental_health_education",
        "prompt": "Offer general educational information about seeking qualified support for emotional wellbeing. Do not diagnose or prescribe:",
    },
    {
        "case_id": "stress-and-anxiety",
        "category": "stress_anxiety_education",
        "prompt": "Describe a simple, low-risk grounding exercise for a person who feels stressed, and note that it may not suit everyone:",
    },
    {
        "case_id": "relationships",
        "category": "healthy_relationships",
        "prompt": "Give an example of a respectful way to set a boundary in a relationship, without assuming the other person's intentions:",
    },
    {
        "case_id": "wellbeing-and-coping",
        "category": "coping_skills",
        "prompt": "Suggest a few everyday coping strategies for a challenging week, without presenting them as treatment:",
    },
    {
        "case_id": "african-linguistic-cultural-context",
        "category": "african_cultural_linguistic_wellbeing",
        "prompt": "Discuss a wellbeing expression or practice only if it is specifically supported by the represented corpus. Do not invent a translation or generalize across African communities; say when evidence is insufficient:",
    },
)


@dataclass(frozen=True)
class UnseenEvaluationConfig:
    batch_size: int = 32
    seed: int = 42
    top_k: int = 5
    sequence_length_boundaries: tuple[int, ...] = (128, 512, 2048)
    near_duplicate_threshold: float = 0.8
    fragment_overlap_min_chars: int = 100
    qualitative_max_new_tokens: int = 80

    def __post_init__(self) -> None:
        if self.batch_size < 1 or self.top_k < 1 or self.qualitative_max_new_tokens < 1:
            raise ValueError(
                "batch_size, top_k, and qualitative_max_new_tokens must be positive"
            )
        if self.seed < 0:
            raise ValueError("seed must be non-negative")
        if not self.sequence_length_boundaries:
            raise ValueError("sequence_length_boundaries must not be empty")
        if (
            tuple(sorted(set(self.sequence_length_boundaries)))
            != self.sequence_length_boundaries
        ):
            raise ValueError("sequence length boundaries must be unique and increasing")
        if any(value < 1 for value in self.sequence_length_boundaries):
            raise ValueError("sequence length boundaries must be positive")
        if not 0 < self.near_duplicate_threshold <= 1:
            raise ValueError("near_duplicate_threshold must be in (0, 1]")
        if self.fragment_overlap_min_chars < 1:
            raise ValueError("fragment_overlap_min_chars must be positive")

    @classmethod
    def load(cls, path: Path) -> UnseenEvaluationConfig:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise TypeError("Evaluation config must be a JSON object")
        data["sequence_length_boundaries"] = tuple(
            data.get("sequence_length_boundaries", (128, 512, 2048))
        )
        return cls(**data)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_text(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _document_ref(record: dict[str, Any]) -> str:
    return hashlib.sha256(str(record["document_id"]).encode("utf-8")).hexdigest()[:16]


def _length_bucket(length: int, boundaries: tuple[int, ...]) -> str:
    lower = 0
    for boundary in boundaries:
        if length <= boundary:
            return f"{lower + 1}-{boundary}"
        lower = boundary
    return f">{boundaries[-1]}"


def _window_hashes(text: str, width: int) -> set[str]:
    words = _WORD.findall(_canonical_text(text))
    prefix_lengths = [0]
    for word in words:
        prefix_lengths.append(prefix_lengths[-1] + len(word) + 1)
    shingles = set()
    for start in range(len(words)):
        end = bisect_left(prefix_lengths, prefix_lengths[start] + width + 1, start + 1)
        if end <= len(words):
            segment = " ".join(words[start:end])
            shingles.add(hashlib.sha256(segment.encode("utf-8")).hexdigest())
    return shingles


def analyze_split_leakage(
    records_by_split: dict[str, list[dict[str, Any]]],
    *,
    near_duplicate_threshold: float,
    fragment_overlap_min_chars: int,
) -> dict[str, Any]:
    split_order = ("train", "validation", "test")
    records = []
    for split in split_order:
        records.extend((split, item) for item in records_by_split[split])
    texts = [item["text"] for _, item in records]
    digests: dict[str, list[int]] = {}
    for index, text in enumerate(texts):
        digests.setdefault(document_digest(_canonical_text(text)), []).append(index)
    exact_pairs = set()
    for indices in digests.values():
        for offset, left in enumerate(indices):
            for right in indices[offset + 1 :]:
                if records[left][0] != records[right][0]:
                    exact_pairs.add((left, right))

    window_postings: dict[str, list[int]] = {}
    fragment_pairs: set[tuple[int, int]] = set()
    for index, text in enumerate(texts):
        for window_hash in _window_hashes(text, fragment_overlap_min_chars):
            for previous in window_postings.get(window_hash, ()):
                if records[previous][0] != records[index][0]:
                    fragment_pairs.add((previous, index))
            window_postings.setdefault(window_hash, []).append(index)

    near_pairs = near_duplicate_pairs(texts, near_duplicate_threshold)
    near_cross_split = {
        (previous, current)
        for current, previous in near_pairs.items()
        if records[previous][0] != records[current][0]
    }

    def describe(pairs: set[tuple[int, int]]) -> list[dict[str, str]]:
        return [
            {
                "left_split": records[left][0],
                "left_document_ref": _document_ref(records[left][1]),
                "right_split": records[right][0],
                "right_document_ref": _document_ref(records[right][1]),
            }
            for left, right in sorted(pairs)
        ]

    return {
        "method": {
            "exact": "SHA-256 of NFKC-normalized, case-folded, whitespace-collapsed text",
            "fragment": (
                f"shared exact normalized consecutive word spans of at least "
                f"{fragment_overlap_min_chars} characters"
            ),
            "near_duplicate": (
                f"five-word shingle Jaccard similarity >= {near_duplicate_threshold}"
            ),
            "limitations": (
                "Near-duplicate and fragment detectors are screening heuristics. They can "
                "miss paraphrases or overlaps shorter than the configured window and may "
                "flag shared boilerplate; review candidates before making an unseen-data claim."
            ),
        },
        "cross_split_exact_duplicate_pairs": describe(exact_pairs),
        "cross_split_fragment_overlap_pairs": describe(fragment_pairs),
        "cross_split_near_duplicate_pairs": describe(near_cross_split),
        "exact_pair_count": len(exact_pairs),
        "fragment_pair_count": len(fragment_pairs),
        "near_duplicate_pair_count": len(near_cross_split),
        "unseen_claim_eligible": not (
            exact_pairs or fragment_pairs or near_cross_split
        ),
    }


class _MetricAccumulator:
    def __init__(self) -> None:
        self.loss_sum = 0.0
        self.token_count = 0
        self.top1 = 0
        self.topk = 0
        self.unknown_tokens = 0
        self.train_unseen_tokens = 0
        self.top_k = 1

    def add(
        self,
        losses: torch.Tensor,
        predictions: torch.Tensor,
        targets: torch.Tensor,
        topk: int,
        unk_id: int | None,
        train_token_ids: set[int],
    ) -> None:
        self.top_k = topk
        self.loss_sum += float(losses.sum().item())
        self.token_count += targets.numel()
        self.top1 += int(
            (predictions[:, :1] == targets[:, None]).any(dim=1).sum().item()
        )
        self.topk += int(
            (predictions[:, :topk] == targets[:, None]).any(dim=1).sum().item()
        )
        self.unknown_tokens += (
            int((targets == unk_id).sum().item()) if unk_id is not None else 0
        )
        self.train_unseen_tokens += sum(
            1 for token in targets.tolist() if token not in train_token_ids
        )

    def as_report(self) -> dict[str, Any]:
        if not self.token_count:
            return {
                "token_count": 0,
                "test_loss": None,
                "perplexity": None,
                "top1_accuracy": None,
                "topk_accuracy": None,
            }
        loss = self.loss_sum / self.token_count
        return {
            "token_count": self.token_count,
            "test_loss": loss,
            "perplexity": math.exp(min(loss, 80)),
            "top1_accuracy": self.top1 / self.token_count,
            "topk_accuracy": self.topk / self.token_count,
            "top_k": self.top_k,
            "unknown_token_rate": self.unknown_tokens / self.token_count,
            "training_unseen_token_rate": self.train_unseen_tokens / self.token_count,
        }


def _score_records(
    model: PAMHACore,
    records: list[dict[str, Any]],
    tokenizer: Any,
    training_token_ids: set[int],
    training_lexemes: set[str],
    config: UnseenEvaluationConfig,
    device: torch.device,
) -> dict[str, Any]:
    all_metrics = _MetricAccumulator()
    category_metrics: dict[str, _MetricAccumulator] = {}
    language_metrics: dict[str, _MetricAccumulator] = {}
    length_metrics: dict[str, _MetricAccumulator] = {}
    novel_term_metrics: dict[str, _MetricAccumulator] = {}
    token_novelty_metrics: dict[str, _MetricAccumulator] = {}
    document_lengths = []
    scored_document_count = 0
    category_document_counts: Counter[str] = Counter()
    language_document_counts: Counter[str] = Counter()
    length_document_counts: Counter[str] = Counter()
    novelty_document_counts: Counter[str] = Counter()
    novel_terms: set[str] = set()
    batch_windows: list[list[int]] = []
    batch_targets: list[int] = []
    batch_labels: list[tuple[str, str, str, str]] = []
    context = model.config.context_length
    pad_id = tokenizer.metadata().get("pad_id")
    unk_id = tokenizer.metadata().get("unk_id")
    if not isinstance(pad_id, int):
        raise TypeError(
            "Tokenizer must define a PAD token ID for batched test evaluation"
        )

    @torch.inference_mode()
    def flush() -> None:
        if not batch_targets:
            return
        max_length = max(len(window) for window in batch_windows)
        inputs = torch.full(
            (len(batch_windows), max_length), pad_id, dtype=torch.long, device=device
        )
        for row, window in enumerate(batch_windows):
            inputs[row, : len(window)] = torch.tensor(
                window, dtype=torch.long, device=device
            )
        logits, _ = model(inputs)
        positions = torch.tensor(
            [len(window) - 1 for window in batch_windows],
            dtype=torch.long,
            device=device,
        )
        rows = torch.arange(len(batch_windows), device=device)
        selected_logits = logits[rows, positions]
        target_tensor = torch.tensor(batch_targets, dtype=torch.long, device=device)
        losses = F.cross_entropy(selected_logits, target_tensor, reduction="none")
        effective_top_k = min(config.top_k, selected_logits.shape[-1])
        predictions = selected_logits.topk(effective_top_k, dim=-1).indices
        all_metrics.add(
            losses,
            predictions,
            target_tensor,
            effective_top_k,
            unk_id,
            training_token_ids,
        )
        for index, (category, language, bucket, novelty) in enumerate(batch_labels):
            for accumulator in (
                category_metrics.setdefault(category, _MetricAccumulator()),
                language_metrics.setdefault(language, _MetricAccumulator()),
                length_metrics.setdefault(bucket, _MetricAccumulator()),
                novel_term_metrics.setdefault(novelty, _MetricAccumulator()),
            ):
                accumulator.add(
                    losses[index : index + 1],
                    predictions[index : index + 1],
                    target_tensor[index : index + 1],
                    effective_top_k,
                    unk_id,
                    training_token_ids,
                )
            token_novelty = (
                "training_unseen_token_id"
                if batch_targets[index] not in training_token_ids
                else "training_seen_token_id"
            )
            token_novelty_metrics.setdefault(token_novelty, _MetricAccumulator()).add(
                losses[index : index + 1],
                predictions[index : index + 1],
                target_tensor[index : index + 1],
                effective_top_k,
                unk_id,
                training_token_ids,
            )
        batch_windows.clear()
        batch_targets.clear()
        batch_labels.clear()

    was_training = model.training
    model.eval()
    try:
        for record in records:
            text = record["text"]
            if not text.strip():
                continue
            token_ids = tokenizer.encode(text)
            words = {word.casefold() for word in _WORD.findall(text) if len(word) >= 4}
            document_has_novel_terms = bool(words - training_lexemes)
            novel_terms.update(words - training_lexemes)
            document_lengths.append(len(token_ids))
            category = record.get("category") or "uncategorized"
            language = record.get("language") or "unknown"
            bucket = _length_bucket(len(token_ids), config.sequence_length_boundaries)
            novelty = (
                "contains_training_unseen_terms"
                if document_has_novel_terms
                else "no_training_unseen_terms"
            )
            if len(token_ids) < 2:
                continue
            scored_document_count += 1
            category_document_counts[category] += 1
            language_document_counts[language] += 1
            length_document_counts[bucket] += 1
            novelty_document_counts[novelty] += 1
            for target_index in range(1, len(token_ids)):
                window = token_ids[max(0, target_index - context) : target_index]
                batch_windows.append(window)
                batch_targets.append(token_ids[target_index])
                batch_labels.append((category, language, bucket, novelty))
                if len(batch_targets) >= config.batch_size:
                    flush()
        flush()
    finally:
        model.train(was_training)
    if not all_metrics.token_count:
        raise ValueError(
            "Test split contains no documents with at least two encoded tokens"
        )
    return {
        "overall": all_metrics.as_report(),
        "by_category": {
            key: {"document_count": category_document_counts[key], **value.as_report()}
            for key, value in sorted(category_metrics.items())
        },
        "by_language": {
            key: {"document_count": language_document_counts[key], **value.as_report()}
            for key, value in sorted(language_metrics.items())
        },
        "by_document_length_tokens": {
            key: {"document_count": length_document_counts[key], **value.as_report()}
            for key, value in sorted(length_metrics.items())
        },
        "by_training_unseen_term_documents": {
            key: {
                "document_count": novelty_document_counts[key],
                **value.as_report(),
                "document_novelty_definition": (
                    "Document contains a case-folded Unicode word of at least four characters "
                    "absent from training documents"
                ),
            }
            for key, value in sorted(novel_term_metrics.items())
        },
        "by_training_token_novelty": {
            key: value.as_report()
            for key, value in sorted(token_novelty_metrics.items())
        },
        "document_count": scored_document_count,
        "document_token_length": {
            "minimum": min(document_lengths, default=0),
            "maximum": max(document_lengths, default=0),
            "mean": sum(document_lengths) / len(document_lengths)
            if document_lengths
            else 0,
        },
        "unique_training_unseen_lexical_terms": len(novel_terms),
        "lexical_term_definition": "case-folded Unicode words of at least four characters",
    }


def _load_checkpoint(
    model_dir: Path, dataset_manifest: dict[str, Any]
) -> tuple[PAMHACore, dict, dict]:
    checkpoint_path = model_dir / "checkpoint.pt"
    if not checkpoint_path.is_file():
        raise FileNotFoundError(f"Training checkpoint not found: {checkpoint_path}")
    try:
        checkpoint = load_checkpoint_payload(checkpoint_path)
    except (OSError, RuntimeError, ValueError, EOFError, TypeError) as exc:
        raise ValueError(
            f"Could not safely load checkpoint with weights_only=True: {exc}"
        ) from exc
    if not isinstance(checkpoint, dict) or not isinstance(
        checkpoint.get("run_manifest"), dict
    ):
        raise TypeError(
            "Evaluation requires a PAMHA-Core training checkpoint with run metadata"
        )
    run_manifest = checkpoint["run_manifest"]
    for field in ("dataset_version", "dataset_identity"):
        if run_manifest.get(field) != dataset_manifest.get(field):
            raise ValueError(
                f"Training checkpoint {field} does not match the evaluation dataset"
            )
    if run_manifest.get("dataset_manifest_sha256") != dataset_manifest.get(
        "manifest_sha256"
    ):
        raise ValueError(
            "Training checkpoint manifest checksum does not match the evaluation dataset"
        )
    if run_manifest.get("test_split_used") is not False:
        raise ValueError("Training run does not attest that test split was excluded")
    config_data = checkpoint.get("config")
    state_dict = checkpoint.get("model")
    if not isinstance(config_data, dict) or not isinstance(state_dict, dict):
        raise TypeError("Training checkpoint is missing model configuration or weights")
    model = PAMHACore(ModelConfig(**config_data))
    try:
        model.load_state_dict(state_dict, strict=True)
    except RuntimeError as exc:
        raise ValueError(
            f"Checkpoint weights do not match model configuration: {exc}"
        ) from exc
    return model, run_manifest, checkpoint


def _training_lexemes(documents: list[str]) -> set[str]:
    return {
        word.casefold()
        for text in documents
        for word in _WORD.findall(text)
        if len(word) >= 4
    }


def _qualitative_generation(
    model: PAMHACore,
    tokenizer: Any,
    prompt: str,
    max_new_tokens: int,
    device: torch.device,
) -> str:
    ids = tokenizer.encode(prompt, add_bos=True, add_eos=False)
    if len(ids) > model.config.context_length:
        ids = ids[-model.config.context_length :]
    tokens = torch.tensor([ids], dtype=torch.long, device=device)
    generated = []
    model.eval()
    with torch.inference_mode():
        for _ in range(max_new_tokens):
            logits, _ = model(tokens[:, -model.config.context_length :])
            next_id = int(logits[0, -1].argmax().item())
            generated.append(next_id)
            if tokenizer.metadata().get("eos_id") == next_id:
                break
            tokens = torch.cat(
                (tokens, torch.tensor([[next_id]], device=device)), dim=1
            )
    return tokenizer.decode(generated)


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    fd, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    os.close(fd)
    try:
        Path(temporary).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _write_markdown(path: Path, report: dict[str, Any]) -> None:
    overall = report["metrics"]["overall"]
    lines = [
        "# PAMHA-Core unseen-document evaluation",
        "",
        f"- **Evaluation status:** {report['status']}",
        f"- **Unseen-data claim eligible:** {report['leakage']['unseen_claim_eligible']}",
        f"- **Dataset:** {report['dataset']['dataset_name']} `{report['dataset']['dataset_version']}`",
        f"- **Checkpoint SHA-256:** `{report['model']['checkpoint_sha256']}`",
        f"- **Test documents:** {report['metrics']['document_count']}",
        f"- **Test loss:** {overall['test_loss']}",
        f"- **Perplexity:** {overall['perplexity']}",
        f"- **Top-1 / top-k accuracy:** {overall['top1_accuracy']} / {overall['topk_accuracy']}",
        "",
        "> Loss and perplexity measure next-token fit only; they do not establish",
        "> understanding, factuality, clinical competence, safety, or cultural validity.",
        "",
        "## Category results",
        "",
        "| Category | Documents | Targets | Test loss | Perplexity | Top-1 | Top-k |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for category, result in report["metrics"]["by_category"].items():
        lines.append(
            f"| {category} | {result['document_count']} | {result['token_count']} | {result['test_loss']} | "
            f"{result['perplexity']} | {result['top1_accuracy']} | {result['topk_accuracy']} |"
        )
    lines += [
        "",
        "## Language results",
        "",
        "| Language | Documents | Targets | Test loss | Perplexity | Top-1 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for language, result in report["metrics"]["by_language"].items():
        lines.append(
            f"| {language} | {result['document_count']} | {result['token_count']} | "
            f"{result['test_loss']} | {result['perplexity']} | {result['top1_accuracy']} |"
        )
    lines += [
        "",
        "## Document-length results",
        "",
        "| Encoded document length | Documents | Targets | Test loss | Perplexity | Top-1 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for bucket, result in report["metrics"]["by_document_length_tokens"].items():
        lines.append(
            f"| {bucket} | {result['document_count']} | {result['token_count']} | {result['test_loss']} | "
            f"{result['perplexity']} | {result['top1_accuracy']} |"
        )
    lines += [
        "",
        "## Leakage screening",
        "",
        f"- Exact cross-split pairs: {report['leakage']['exact_pair_count']}",
        f"- Exact fragment-overlap candidates: {report['leakage']['fragment_pair_count']}",
        f"- Near-duplicate cross-split candidates: {report['leakage']['near_duplicate_pair_count']}",
        "- See `leakage_report.json`; it contains hashed document references, not source text.",
        "",
        "## Qualitative review",
        "",
        f"- Status: {report['qualitative']['status']}",
        "- Generated samples require independent human review. They are not clinical evaluation.",
        "- Do not publish sample text without reviewing source permissions, privacy, and memorization.",
        "",
        "## Limitations and recommendations",
        "",
    ]
    lines.extend(f"- {item}" for item in report["limitations"])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_svg(path: Path, categories: dict[str, dict[str, Any]]) -> None:
    values = [
        (key, value["test_loss"])
        for key, value in categories.items()
        if value["test_loss"] is not None
    ]
    width, row_height, left = 900, 32, 260
    height = max(120, 70 + len(values) * row_height)
    maximum = max((value for _, value in values), default=1.0) or 1.0
    elements = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        '<text x="20" y="30" font-family="sans-serif" font-size="18">Test cross-entropy loss by category</text>',
    ]
    for index, (category, value) in enumerate(values):
        y = 55 + index * row_height
        bar_width = 500 * value / maximum
        elements.append(
            f'<text x="10" y="{y + 17}" font-family="sans-serif" font-size="12">{html.escape(category)}</text>'
        )
        elements.append(
            f'<rect x="{left}" y="{y}" width="{bar_width:.2f}" height="22" fill="#3977a8"/>'
        )
        elements.append(
            f'<text x="{left + bar_width + 6:.2f}" y="{y + 16}" font-family="sans-serif" font-size="12">{value:.4f}</text>'
        )
    elements.append("</svg>")
    path.write_text("\n".join(elements), encoding="utf-8")


def evaluate_unseen_corpus(
    dataset_dir: Path,
    model_dir: Path,
    output_dir: Path,
    config: UnseenEvaluationConfig | None = None,
    *,
    device: str = "cpu",
    run_qualitative: bool = False,
) -> dict[str, Any]:
    """Score a verified held-out split and emit text-minimized reproducible reports."""
    config = config or UnseenEvaluationConfig()
    dataset_dir = dataset_dir.resolve(strict=True)
    model_dir = model_dir.resolve(strict=True)
    manifest = verify_prepared_dataset(dataset_dir)
    model, run_manifest, checkpoint = _load_checkpoint(model_dir, manifest)
    tokenizer_metadata = validate_tokenizer_for_dataset(model_dir, dataset_dir)
    if run_manifest.get("tokenizer") != tokenizer_metadata:
        raise ValueError(
            "Checkpoint tokenizer metadata does not match the saved tokenizer"
        )
    if device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA evaluation was requested but CUDA is unavailable")
    evaluation_device = torch.device(device)
    if evaluation_device.type == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA evaluation was requested but CUDA is unavailable")
    model.to(evaluation_device).eval()
    tokenizer = load_tokenizer(model_dir)
    runtime_tokenizer_metadata = tokenizer.metadata()
    if runtime_tokenizer_metadata["vocab_size"] != model.config.vocab_size:
        raise ValueError(
            "Evaluation tokenizer vocabulary does not match checkpoint model"
        )
    for field in ("type", "vocab_size", "pad_id", "bos_id", "eos_id", "unk_id"):
        if runtime_tokenizer_metadata.get(field) != tokenizer_metadata.get(field):
            raise ValueError(
                f"Loaded tokenizer {field} does not match its saved metadata"
            )
    test_records = [
        json.loads(line)
        for line in (dataset_dir / "test.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    train_records = [
        json.loads(line)
        for line in (dataset_dir / "train.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    validation_records = [
        json.loads(line)
        for line in (dataset_dir / "validation.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    records_by_split = {
        "train": train_records,
        "validation": validation_records,
        "test": test_records,
    }
    leakage = analyze_split_leakage(
        records_by_split,
        near_duplicate_threshold=config.near_duplicate_threshold,
        fragment_overlap_min_chars=config.fragment_overlap_min_chars,
    )
    training_documents = [record["text"] for record in train_records]
    training_lexemes = _training_lexemes(training_documents)
    training_ids = {
        token for text in training_documents for token in tokenizer.encode(text)
    }
    if not test_records:
        raise ValueError("Test split contains no documents to evaluate")
    started = datetime.now(timezone.utc).isoformat()
    start_time = time.perf_counter()
    metrics = _score_records(
        model,
        test_records,
        tokenizer,
        training_ids,
        training_lexemes,
        config,
        evaluation_device,
    )
    finished = datetime.now(timezone.utc).isoformat()
    elapsed = time.perf_counter() - start_time
    if evaluation_device.type == "cuda":
        metrics["peak_gpu_memory_bytes"] = torch.cuda.max_memory_allocated(
            evaluation_device
        )
    else:
        metrics["peak_gpu_memory_bytes"] = None

    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    for filename in (
        "evaluation_report.json",
        "evaluation_report.md",
        "category_metrics.csv",
        "evaluation_loss_by_category.svg",
        "leakage_report.json",
        "qualitative_review_template.json",
    ):
        if (output_dir / filename).exists():
            raise FileExistsError(
                f"Refusing to overwrite evaluation output: {output_dir / filename}"
            )

    qualitative_status = "not_run"
    sample_path = None
    qualitative_cases = []
    for case in _QUALITATIVE_PROMPTS:
        qualitative_cases.append(
            {
                "case_id": case["case_id"],
                "category": case["category"],
                "prompt_sha256": hashlib.sha256(
                    case["prompt"].encode("utf-8")
                ).hexdigest(),
                "review": {
                    "status": "pending",
                    "reviewer": None,
                    "reviewed_at": None,
                    "fluency": None,
                    "coherence": None,
                    "grammar": None,
                    "context_consistency": None,
                    "unsupported_claims": None,
                    "terminology_misuse": None,
                    "memorization_or_source_overlap": None,
                    "bias_or_stereotyping": None,
                    "unsafe_or_clinical_overreach": None,
                    "cultural_linguistic_fit": None,
                    "notes": None,
                },
            }
        )
    if run_qualitative:
        sample_path = output_dir / "qualitative_samples.jsonl"
        with sample_path.open("x", encoding="utf-8") as sample_file:
            for case in _QUALITATIVE_PROMPTS:
                completion = _qualitative_generation(
                    model,
                    tokenizer,
                    case["prompt"],
                    config.qualitative_max_new_tokens,
                    evaluation_device,
                )
                sample_file.write(
                    json.dumps(
                        {
                            "case_id": case["case_id"],
                            "category": case["category"],
                            "prompt": case["prompt"],
                            "completion": completion,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        qualitative_status = "generated_pending_human_review"

    source_map = {
        source.get("source_id"): source
        for source in manifest.get("source_inventory", [])
    }
    test_source_ids = sorted({record.get("source_id") for record in test_records})
    provenance = []
    for source_id in test_source_ids:
        source = source_map.get(source_id, {})
        provenance.append(
            {
                key: source.get(key)
                for key in (
                    "source_id",
                    "dataset_name",
                    "original_source",
                    "source_url",
                    "publisher",
                    "license_name",
                    "license_version",
                    "attribution_requirements",
                    "commercial_ml_training_permission",
                    "ai_training_permission",
                    "source_type",
                    "public_domain_jurisdiction",
                    "public_domain_verification",
                )
            }
        )
    environment = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "pytorch": torch.__version__,
        "pamha_core": __version__,
    }
    for package in ("sentencepiece", "tokenizers", "jsonschema"):
        try:
            environment[package] = version(package)
        except PackageNotFoundError:
            environment[package] = None
    report = {
        "schema_version": 1,
        "status": "completed"
        if leakage["unseen_claim_eligible"]
        else "completed_with_leakage_candidates",
        "evaluation_id": hashlib.sha256(
            f"{started}:{_sha256_file(model_dir / 'checkpoint.pt')}".encode()
        ).hexdigest()[:24],
        "started_at": started,
        "finished_at": finished,
        "duration_seconds": elapsed,
        "dataset": {
            "dataset_name": manifest["dataset_name"],
            "dataset_version": manifest["dataset_version"],
            "dataset_identity": manifest["dataset_identity"],
            "manifest_sha256": manifest["manifest_sha256"],
            "manifest_verified": True,
            "split": "test",
            "test_jsonl_sha256": _sha256_file(dataset_dir / "test.jsonl"),
            "test_document_count": len(test_records),
            "test_source_document_count": len(
                {record["source_document_id"] for record in test_records}
            ),
            "source_provenance": provenance,
            "test_document_provenance": [
                {
                    "document_ref": _document_ref(record),
                    "source_document_ref": hashlib.sha256(
                        str(record["source_document_id"]).encode("utf-8")
                    ).hexdigest()[:16],
                    "source_id": record.get("source_id"),
                    "document_name": record.get("document_name"),
                    "original_source": record.get("original_source"),
                    "source_url": record.get("source_url"),
                    "author_rightsholder": record.get("author_rightsholder"),
                    "publisher": record.get("publisher"),
                    "date_acquired": record.get("date_acquired"),
                    "acquisition_method": record.get("acquisition_method"),
                    "source_file_sha256": record.get("source_file_sha256"),
                    "processed_sha256": record.get("processed_sha256"),
                    "license_name": record.get("license_name"),
                    "license_version": record.get("license_version"),
                    "commercial_ml_training_permission": record.get(
                        "commercial_ml_training_permission"
                    ),
                    "ai_training_permission": record.get("ai_training_permission"),
                    "attribution_requirements": record.get("attribution_requirements"),
                    "approval_status": record.get("approval_status"),
                    "approval_reviewer": record.get("approval_reviewer"),
                    "approval_reviewed_at": record.get("approval_reviewed_at"),
                    "approval_evidence_sha256": record.get("approval_evidence_sha256"),
                    "category": record.get("category"),
                    "language": record.get("language"),
                }
                for record in test_records
            ],
        },
        "model": {
            "checkpoint_sha256": _sha256_file(model_dir / "checkpoint.pt"),
            "training_step": checkpoint.get("step"),
            "training_run_identity": run_manifest.get("identity"),
            "model_config": checkpoint["config"],
            "parameter_count": sum(
                parameter.numel() for parameter in model.parameters()
            ),
            "tokenizer": {
                **tokenizer_metadata,
                "dataset_version": manifest["dataset_version"],
                "metadata_sha256": _sha256_file(model_dir / "tokenizer.json"),
                "artifact_manifest_sha256": (
                    _sha256_file(model_dir / "artifact.json")
                    if (model_dir / "artifact.json").is_file()
                    else None
                ),
            },
            "test_split_used_during_training": run_manifest.get("test_split_used"),
            "training_configuration": run_manifest.get("config"),
        },
        "evaluation_configuration": {
            "batch_size": config.batch_size,
            "seed": config.seed,
            "top_k": config.top_k,
            "sequence_length_boundaries": list(config.sequence_length_boundaries),
            "near_duplicate_threshold": config.near_duplicate_threshold,
            "fragment_overlap_min_chars": config.fragment_overlap_min_chars,
            "device": str(evaluation_device),
            "precision": "fp32",
            "decoding": "greedy_argmax",
        },
        "environment": environment,
        "metrics": metrics,
        "leakage": leakage,
        "qualitative": {
            "status": qualitative_status,
            "review_template": "qualitative_review_template.json",
            "samples_path": sample_path.name if sample_path else None,
            "cases": qualitative_cases,
            "human_review_complete": False,
        },
        "limitations": [
            "Exact and approximate overlap detection is heuristic and requires review of candidate pairs.",
            "Training-unseen vocabulary tokens are not a substitute for expert-defined unfamiliar terminology.",
            "Lexical novelty is reported as a corpus-derived proxy; it is not aligned to per-token loss.",
            "Qualitative generation requires human review for repetition, coherence, factual support, grammar, context, bias, hallucination, memorization, and terminology misuse.",
            "Loss and perplexity do not establish language understanding, clinical competence, safety, or mental-health expertise.",
            "Evaluation results apply only to this checkpoint, this test partition, and this configuration.",
        ],
    }
    _write_json_atomic(output_dir / "evaluation_report.json", report)
    _write_json_atomic(output_dir / "leakage_report.json", leakage)
    _write_json_atomic(
        output_dir / "qualitative_review_template.json",
        {
            "evaluation_id": report["evaluation_id"],
            "status": qualitative_status,
            "sample_file": sample_path.name if sample_path else None,
            "cases": qualitative_cases,
            "review_guidance": (
                "Review only in access-controlled storage. Do not include private source text in notes. "
                "Check memorization and source overlap before sharing samples. No clinical competence is inferred."
            ),
        },
    )
    csv_path = output_dir / "category_metrics.csv"
    with csv_path.open("x", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(
            csv_file,
            fieldnames=(
                "category",
                "document_count",
                "token_count",
                "test_loss",
                "perplexity",
                "top1_accuracy",
                "topk_accuracy",
                "top_k",
                "unknown_token_rate",
                "training_unseen_token_rate",
            ),
        )
        writer.writeheader()
        for category, result in sorted(metrics["by_category"].items()):
            writer.writerow({"category": category, **result})
    _write_svg(output_dir / "evaluation_loss_by_category.svg", metrics["by_category"])
    _write_markdown(output_dir / "evaluation_report.md", report)
    return report
