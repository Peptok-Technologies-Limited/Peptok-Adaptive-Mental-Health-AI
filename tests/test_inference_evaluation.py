import json
from dataclasses import replace

import pytest

from pamha_core.inference.engine import GenerationResult
from pamha_core.inference.evaluation import (
    EvaluationCase,
    EvaluationDataset,
    EvaluationRunner,
    RegressionGate,
    RegressionThresholds,
)


def _dataset(**overrides):
    values = {
        "dataset_id": "synthetic-smoke",
        "version": "1.0.0",
        "description": "Synthetic technical smoke cases",
        "provenance": "Generated locally for automated tests",
        "license": "Internal synthetic fixture",
        "created_at": "2026-11-09T00:00:00Z",
        "purpose": "Generation contract checks",
        "quality_status": "passed",
        "approval_status": "approved",
        "training_overlap_checked": True,
        "cases": (
            EvaluationCase(
                "short-deterministic",
                "synthetic prompt",
                max_new_tokens=2,
                required_substrings=("synthetic prompt",),
                repeat_count=2,
                require_deterministic=True,
            ),
        ),
    }
    return EvaluationDataset(**(values | overrides))


def test_evaluation_runner_records_versions_and_never_stores_prompt_or_output(tmp_path):
    dataset = _dataset()

    def generate(prompt, *, options):
        return GenerationResult(
            text=prompt + " generated",
            prompt=prompt,
            prompt_tokens=[1],
            generated_tokens=[2],
            stopped_early=False,
        )

    run = EvaluationRunner().run(
        dataset, generate, model_id="pamha-core", model_version="1.0.0",
        software_version="test-build",
    )
    assert run.passed
    assert run.success_rate == 1.0
    assert run.case_results[0]["output_tokens"] == 1
    path = tmp_path / "run.json"
    run.write(path)
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["dataset_sha256"] == dataset.digest()
    assert "synthetic prompt" not in path.read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        run.write(path)


def test_evaluation_rejects_unapproved_or_unchecked_data():
    with pytest.raises(ValueError, match="approval"):
        _dataset(approval_status="pending")
    with pytest.raises(ValueError, match="training overlap"):
        _dataset(training_overlap_checked=False)


def test_versioned_synthetic_smoke_dataset_loads():
    dataset = EvaluationDataset.load("configs/evaluation/smoke-v1.json")
    assert dataset.dataset_id == "pamha-inference-synthetic-smoke"
    assert dataset.version == "1.0.0"
    assert len(dataset.cases) == 2


def test_evaluation_records_generation_errors_without_leaking_error_message():
    dataset = _dataset(cases=(EvaluationCase("failure", "private synthetic prompt"),))

    def fail(prompt, *, options):
        raise RuntimeError("private synthetic prompt and completion")

    run = EvaluationRunner().run(
        dataset, fail, model_id="pamha-core", model_version="1.0.0",
        software_version="test-build",
    )
    assert not run.passed
    assert run.case_results[0]["error_category"] == "RuntimeError"
    assert "private synthetic prompt and completion" not in str(run.case_results)


def test_regression_gate_fails_low_success_rate_and_incompatible_dataset():
    dataset = _dataset()

    def generate(prompt, *, options):
        return GenerationResult(
            text=prompt, prompt=prompt, prompt_tokens=[1],
            generated_tokens=[2], stopped_early=False,
        )

    baseline = EvaluationRunner().run(
        dataset, generate, model_id="pamha-core", model_version="1",
        software_version="baseline",
    )
    candidate = EvaluationRunner().run(
        _dataset(version="2.0.0"),
        lambda prompt, *, options: (_ for _ in ()).throw(RuntimeError("failed")),
        model_id="pamha-core", model_version="2",
        software_version="candidate",
    )
    decision = RegressionGate(RegressionThresholds()).compare(candidate, baseline)
    assert not decision.passed
    assert any("success rate" in reason for reason in decision.reasons)
    assert any("different evaluation datasets" in reason for reason in decision.reasons)


def test_regression_gate_uses_configured_p95_latency_limit():
    dataset = _dataset()

    def generate(prompt, *, options):
        return GenerationResult(
            text=prompt, prompt=prompt, prompt_tokens=[1],
            generated_tokens=[2], stopped_early=False,
        )

    baseline = EvaluationRunner().run(
        dataset, generate, model_id="pamha-core", model_version="1",
        software_version="baseline",
    )
    candidate = replace(
        baseline,
        p95_latency_ms=baseline.p95_latency_ms * 1.3,
    )
    decision = RegressionGate(RegressionThresholds()).compare(candidate, baseline)
    assert not decision.passed
    assert any("p95 latency" in reason for reason in decision.reasons)
