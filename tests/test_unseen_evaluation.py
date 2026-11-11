import base64
import hashlib
import json

import pytest
import torch
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from pamha_core.configs import ModelConfig
from pamha_core.evaluation.unseen import (
    UnseenEvaluationConfig,
    _score_records,
    analyze_split_leakage,
    evaluate_unseen_corpus,
)
from pamha_core.model import PAMHACore
from pamha_core.tokenizer import ByteTokenizer


def _small_model():
    return PAMHACore(
        ModelConfig(
            vocab_size=259, context_length=16, width=8, layers=1, heads=2, dropout=0
        )
    )


def test_scoring_reports_category_length_novelty_and_token_metrics():
    tokenizer = ByteTokenizer()
    model = _small_model()
    train_text = "wellbeing support can help people"
    test_text = "wellbeing support includes unfamiliarization"
    training_ids = set(tokenizer.encode(train_text))
    training_words = {"wellbeing", "support", "people"}
    result = _score_records(
        model,
        [{"text": test_text, "category": "emotional_literacy"}],
        tokenizer,
        training_ids,
        training_words,
        UnseenEvaluationConfig(
            batch_size=8, top_k=300, sequence_length_boundaries=(8, 24)
        ),
        torch.device("cpu"),
    )

    assert result["document_count"] == 1
    assert result["overall"]["token_count"] == len(tokenizer.encode(test_text)) - 1
    assert result["overall"]["top_k"] == tokenizer.vocab_size
    category = result["by_category"]["emotional_literacy"]
    assert category["document_count"] == 1
    assert category["token_count"] == result["overall"]["token_count"]
    assert result["by_language"]["unknown"]["document_count"] == 1
    assert (
        result["by_training_unseen_term_documents"]["contains_training_unseen_terms"][
            "document_count"
        ]
        == 1
    )
    assert result["unique_training_unseen_lexical_terms"] >= 1


def test_scoring_rejects_empty_or_unscorable_test_records():
    with pytest.raises(
        ValueError, match="no documents with at least two encoded tokens"
    ):
        _score_records(
            _small_model(),
            [],
            ByteTokenizer(),
            set(),
            set(),
            UnseenEvaluationConfig(),
            torch.device("cpu"),
        )


def test_leakage_screening_reports_hashed_cross_split_candidates():
    result = analyze_split_leakage(
        {
            "train": [
                {
                    "document_id": "private-train-id",
                    "text": "This exact synthetic passage should be detected across partitions.",
                }
            ],
            "validation": [],
            "test": [
                {
                    "document_id": "private-test-id",
                    "text": "This exact synthetic passage should be detected across partitions.",
                }
            ],
        },
        near_duplicate_threshold=0.8,
        fragment_overlap_min_chars=20,
    )

    assert result["exact_pair_count"] == 1
    assert result["fragment_pair_count"] == 1
    assert not result["unseen_claim_eligible"]
    assert "private-train-id" not in json.dumps(result)
    assert "private-test-id" not in json.dumps(result)


def test_fragment_screen_detects_shared_text_at_different_character_offsets():
    shared = (
        "a distinctive phrase with enough words to exceed the configured overlap size"
    )
    result = analyze_split_leakage(
        {
            "train": [
                {
                    "document_id": "offset-train",
                    "text": f"prefix that changes the character offset {shared} trailing words",
                }
            ],
            "validation": [],
            "test": [
                {
                    "document_id": "offset-test",
                    "text": f"another prefix of a different size {shared} unrelated ending",
                }
            ],
        },
        near_duplicate_threshold=1.0,
        fragment_overlap_min_chars=40,
    )

    assert result["fragment_pair_count"] == 1


def test_unseen_evaluator_writes_reports_and_scores_test_split_only(
    tmp_path, monkeypatch
):
    tokenizer = ByteTokenizer()
    model = _small_model()
    dataset_dir = tmp_path / "prepared"
    model_dir = tmp_path / "model"
    output_dir = tmp_path / "evaluation"
    dataset_dir.mkdir()
    model_dir.mkdir()
    splits = {
        "train": [
            {
                "document_id": "train-doc",
                "source_document_id": "train-source",
                "source_id": "approved-source",
                "category": "general_language",
                "text": "Training documents discuss ordinary language examples.",
            }
        ],
        "validation": [
            {
                "document_id": "validation-doc",
                "source_document_id": "validation-source",
                "source_id": "approved-source",
                "category": "educational_material",
                "text": "Validation documents describe educational examples.",
            }
        ],
        "test": [
            {
                "document_id": "test-doc",
                "source_document_id": "test-source",
                "split_group_id": "test-source",
                "assigned_split": "test",
                "source_id": "approved-source",
                "category": "emotional_literacy",
                "text": "Synthetic unseen text describes emotional literacy.",
                "source_file_sha256": "a" * 64,
                "processed_sha256": "b" * 64,
                "license_name": "Internal synthetic",
                "approval_status": "approved",
            }
        ],
    }
    for split, records in splits.items():
        content = "".join(json.dumps(record) + "\n" for record in records).encode("utf-8")
        if split == "test":
            nonce = b"u" * 12
            test_key = b"t" * 32
            ciphertext = AESGCM(test_key).encrypt(
                nonce, content, b"pamha-prepared-test:v1:dataset-identity"
            )
            (dataset_dir / "test.jsonl.enc").write_bytes(ciphertext)
            test_set_encryption = {
                "algorithm": "AES-256-GCM",
                "key_id": "synthetic-tests-v1",
                "nonce": base64.urlsafe_b64encode(nonce).decode("ascii").rstrip("="),
                "plaintext_sha256": hashlib.sha256(content).hexdigest(),
                "aad": "pamha-prepared-test:v1",
            }
        else:
            (dataset_dir / f"{split}.jsonl").write_bytes(content)
    tokenizer.save(model_dir)
    (model_dir / "artifact.json").write_text("{}", encoding="utf-8")
    manifest = {
        "dataset_name": "synthetic-governed-fixture",
        "dataset_version": "synthetic-v1",
        "dataset_identity": "dataset-identity",
        "manifest_sha256": "manifest-checksum",
        "test_set_encryption": test_set_encryption,
        "split_group_assignments": {"test-source": "test"},
        "source_inventory": [
            {
                "source_id": "approved-source",
                "dataset_name": "synthetic-owned-content",
                "original_source": "Synthetic fixture",
                "source_url": "local://synthetic",
                "publisher": "PAMHA test suite",
                "license_name": "Internal synthetic",
                "license_version": "1",
                "attribution_requirements": "None",
                "commercial_ml_training_permission": True,
                "ai_training_permission": True,
            }
        ],
    }
    run_manifest = {
        "dataset_version": manifest["dataset_version"],
        "dataset_identity": manifest["dataset_identity"],
        "dataset_manifest_sha256": manifest["manifest_sha256"],
        "test_split_used": False,
        "identity": "training-run-identity",
        "config": {"seed": 7},
        "tokenizer": tokenizer.metadata(),
    }
    torch.save(
        {
            "format_version": 1,
            "model": model.state_dict(),
            "config": model.config.__dict__,
            "run_manifest": run_manifest,
            "step": 3,
        },
        model_dir / "checkpoint.pt",
    )
    monkeypatch.setattr(
        "pamha_core.evaluation.unseen.verify_prepared_dataset", lambda path: manifest
    )
    monkeypatch.setenv("PAMHA_TEST_SET_KEY", base64.urlsafe_b64encode(b"t" * 32).decode("ascii"))
    monkeypatch.setenv("PAMHA_TEST_SET_KEY_ID", "synthetic-tests-v1")
    monkeypatch.setattr(
        "pamha_core.evaluation.unseen.validate_tokenizer_for_dataset",
        lambda tokenizer_dir, prepared_dir: tokenizer.metadata(),
    )
    monkeypatch.setattr(
        "pamha_core.evaluation.unseen.load_tokenizer", lambda path: ByteTokenizer()
    )

    report = evaluate_unseen_corpus(
        dataset_dir,
        model_dir,
        output_dir,
        UnseenEvaluationConfig(batch_size=16, sequence_length_boundaries=(16, 64)),
    )

    assert report["dataset"]["split"] == "test"
    assert report["dataset"]["test_document_count"] == 1
    assert report["metrics"]["document_count"] == 1
    assert report["metrics"]["by_category"]["emotional_literacy"]["document_count"] == 1
    assert report["model"]["test_split_used_during_training"] is False
    assert (
        report["dataset"]["source_provenance"][0]["license_name"]
        == "Internal synthetic"
    )
    assert (
        report["dataset"]["test_document_provenance"][0]["source_file_sha256"]
        == "a" * 64
    )
    assert report["leakage"]["unseen_claim_eligible"]
    for filename in (
        "evaluation_report.json",
        "evaluation_report.md",
        "category_metrics.csv",
        "evaluation_loss_by_category.svg",
        "leakage_report.json",
        "qualitative_review_template.json",
    ):
        assert (output_dir / filename).is_file()
    assert (
        "document_count"
        in (output_dir / "category_metrics.csv")
        .read_text(encoding="utf-8")
        .splitlines()[0]
    )
    assert "Synthetic unseen text" not in (
        output_dir / "evaluation_report.json"
    ).read_text(encoding="utf-8")


def test_evaluation_config_rejects_empty_length_boundaries():
    with pytest.raises(ValueError, match="must not be empty"):
        UnseenEvaluationConfig(sequence_length_boundaries=())
