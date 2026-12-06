from __future__ import annotations

from pamha_core.configs import ModelConfig
from pamha_core.evaluation.identity import candidate_identity_digest
from pamha_core.training import (
	ModelAcceptancePolicy,
	benchmark_inference_profile,
	benchmark_model_profiles,
	build_qualification_report,
)


def _small_model(vocab_size: int = 32) -> ModelConfig:
	return ModelConfig(
		vocab_size=vocab_size,
		context_length=4,
		width=8,
		layers=1,
		heads=2,
		dropout=0,
	)


def test_inference_benchmark_reports_conditions_and_cpu_model_storage():
	result = benchmark_inference_profile(
		_small_model(),
		batch_size=1,
		sequence_length=4,
		warmup_steps=0,
		steps=1,
		device="cpu",
		precision="fp32",
	)

	assert result["benchmark_type"] == "synthetic_inference_forward"
	assert result["configuration"]["synthetic_data"] is True
	assert result["tokens_per_second"] > 0
	assert result["model_storage_bytes"] > 0
	assert result["peak_gpu_memory_bytes"] is None
	assert result["hardware"]["pytorch"]
	assert result["hardware"]["python"]


def test_multiple_profiles_produce_comparable_performance_and_cost_reports():
	report = benchmark_model_profiles(
		{"small-a": _small_model(), "small-b": _small_model(vocab_size=36)},
		device="cpu",
		batch_size=1,
		accumulation=1,
		warmup_steps=0,
		steps=1,
		repeats=1,
		precision="fp32",
		training_tokens=100,
		accelerator_hourly_cost_usd=2.0,
	)

	assert set(report["profiles"]) == {"small-a", "small-b"}
	assert report["comparison_conditions"]["synthetic_data"] is True
	for result in report["profiles"].values():
		assert result["training"]["hardened"]["tokens_per_second"] > 0
		assert result["inference"]["peak_gpu_memory_bytes"] is None
		assert result["cost"]["estimated_training_cost_usd"] > 0
		assert result["cost"]["estimated_inference_forward_cost_per_million_tokens_usd"] > 0


def test_missing_approval_and_thresholds_leave_candidate_unqualified():
	report = {
		"comparison_conditions": {"synthetic_data": True},
		"profiles": {"candidate": {"training": {}, "inference": {}, "cost": {}}},
	}
	decision = build_qualification_report(report, {}, policy=None)

	assert decision["qualification_status"] == "unqualified"
	assert not decision["policy_approved"]
	assert "approval_status" in decision["missing_policy_requirements"]
	assert not decision["profiles"]["candidate"]["qualified"]
	assert any(
		"synthetic benchmark data" in reason
		for reason in decision["profiles"]["candidate"]["reasons"]
	)


def test_approved_policy_requires_consistent_dataset_and_target_gpu():
	policy = ModelAcceptancePolicy(
		approval_status="approved",
		decision_owner="model-review-board",
		decision_reference="DEC-001",
		approved_at="2026-12-06T00:00:00Z",
		target_gpu="Example GPU",
		evaluation_dataset_id="approved-tasks",
		evaluation_dataset_version="1",
		evaluation_dataset_sha256="a" * 64,
		minimum_training_tokens_per_second=10,
		maximum_training_gpu_memory_bytes=1000,
		minimum_inference_tokens_per_second=10,
		maximum_inference_gpu_memory_bytes=1000,
		maximum_training_cost_usd=5,
		maximum_inference_forward_cost_per_million_tokens_usd=5,
		minimum_quality_success_rate=0.9,
	)
	candidate = {
		"training": {
			"hardware": {
				"gpu": "Example GPU",
				"gpu_driver_version": "1.2.3",
				"source_revision": "revision",
				"source_worktree_dirty": False,
			},
			"hardened": {
				"tokens_per_second": 20,
				"peak_gpu_memory_bytes": 500,
			},
		},
		"inference": {
			"hardware": {
				"gpu": "Example GPU",
				"gpu_driver_version": "1.2.3",
				"source_revision": "revision",
				"source_worktree_dirty": False,
			},
			"tokens_per_second": 20,
			"peak_gpu_memory_bytes": 500,
		},
		"cost": {
			"estimated_training_cost_usd": 4,
			"estimated_inference_forward_cost_per_million_tokens_usd": 4,
		},
	}
	evaluation = {
		"dataset_id": "approved-tasks",
		"dataset_version": "1",
		"dataset_sha256": "a" * 64,
		"checkpoint_sha256": "d" * 64,
		"generation_config_sha256": "c" * 64,
		"evaluator_version": "candidate-evaluator-1",
		"inference_run_id": "e" * 64,
		"passed": True,
		"success_rate": 0.95,
	}
	candidate_identity = {
		"checkpoint_sha256": "d" * 64,
		"generation_config_sha256": "c" * 64,
		"dataset_id": "approved-tasks",
		"dataset_version": "1",
		"dataset_sha256": "a" * 64,
		"evaluator_version": "candidate-evaluator-1",
	}
	report = build_qualification_report(
		{
			"comparison_conditions": {"synthetic_data": False},
			"profiles": {"candidate": candidate},
		},
		{"candidate": evaluation},
		policy,
		candidate_identity=candidate_identity,
		candidate_run_id="e" * 64,
	)

	assert report["policy_approved"]
	assert report["profiles"]["candidate"]["qualified"]
	assert report["qualification_status"] == "qualified"
	assert report["technical_gate_passed"] is True
	assert report["candidate_identity"] == candidate_identity


def test_synthetic_benchmarks_never_qualify_even_when_thresholds_pass():
	policy = ModelAcceptancePolicy(
		approval_status="approved",
		decision_owner="model-review-board",
		decision_reference="DEC-001",
		approved_at="2026-12-06T00:00:00Z",
		target_gpu="Example GPU",
		evaluation_dataset_id="approved-tasks",
		evaluation_dataset_version="1",
		evaluation_dataset_sha256="a" * 64,
		minimum_training_tokens_per_second=10,
		maximum_training_gpu_memory_bytes=1000,
		minimum_inference_tokens_per_second=10,
		maximum_inference_gpu_memory_bytes=1000,
		maximum_training_cost_usd=5,
		maximum_inference_forward_cost_per_million_tokens_usd=5,
		minimum_quality_success_rate=0.9,
	)
	benchmark = benchmark_model_profiles(
		{"candidate": _small_model()},
		device="cpu",
		batch_size=1,
		accumulation=1,
		warmup_steps=0,
		steps=1,
		repeats=1,
		precision="fp32",
		training_tokens=100,
		accelerator_hourly_cost_usd=2,
	)
	report = build_qualification_report(
		benchmark,
		{
			"candidate": {
				"dataset_id": "approved-tasks",
				"dataset_version": "1",
				"dataset_sha256": "a" * 64,
				"passed": True,
				"success_rate": 1.0,
			},
		},
		policy,
	)

	assert report["qualification_status"] == "unqualified"
	assert not report["profiles"]["candidate"]["qualified"]


def test_model_comparison_rejects_mixed_quality_dataset_identities():
	profile = {"training": {}, "inference": {}, "cost": {}}
	report = build_qualification_report(
		{
			"comparison_conditions": {"synthetic_data": False},
			"profiles": {"candidate-a": profile, "candidate-b": profile},
		},
		{
			"candidate-a": {
				"dataset_id": "tasks",
				"dataset_version": "1",
				"dataset_sha256": "a" * 64,
			},
			"candidate-b": {
				"dataset_id": "tasks",
				"dataset_version": "2",
				"dataset_sha256": "b" * 64,
			},
		},
		None,
	)

	assert not report["evaluation_dataset_consistent"]
	assert not report["profiles"]["candidate-a"]["qualified"]
	assert not report["profiles"]["candidate-b"]["qualified"]


def test_candidate_qualification_rejects_a_mismatched_locked_dataset():
	candidate_identity = {
		"checkpoint_sha256": "a" * 64,
		"generation_config_sha256": "b" * 64,
		"dataset_id": "locked-cases",
		"dataset_version": "v1",
		"dataset_sha256": "c" * 64,
		"evaluator_version": "candidate-evaluator-1",
	}
	report = build_qualification_report(
		{
			"comparison_conditions": {"synthetic_data": False},
			"profiles": {"candidate": {"training": {}, "inference": {}, "cost": {}}},
		},
		{
			"candidate": {
				"dataset_id": "locked-cases",
				"dataset_version": "v2",
				"dataset_sha256": "d" * 64,
				"checkpoint_sha256": "a" * 64,
				"generation_config_sha256": "b" * 64,
				"evaluator_version": "candidate-evaluator-1",
				"inference_run_id": "e" * 64,
			},
		},
		None,
		candidate_identity=candidate_identity,
		candidate_run_id="e" * 64,
	)

	assert report["candidate_identity_sha256"] == candidate_identity_digest(candidate_identity)
	assert report["qualification_status"] == "unqualified"
	assert any(
		"does not match candidate identity" in reason
		for reason in report["profiles"]["candidate"]["reasons"]
	)
