import pytest

torch = pytest.importorskip("torch")

from pamha_core.configs import ModelConfig
from pamha_core.inference.security_evaluation import (
	assess_canary_exposure,
	assess_membership_inference,
	score_membership_examples,
)
from pamha_core.model import PAMHACore
from pamha_core.tokenizer import ByteTokenizer


def test_membership_inference_metrics_flag_separable_model_scores():
	report = assess_membership_inference(
		[0.9, 0.8, 0.85],
		[0.1, 0.2, 0.15],
	)
	assert report["attack_auc"] == 1.0
	assert report["maximum_attack_advantage"] == 1.0
	assert report["passed"] is False
	assert "member_scores" not in report


def test_membership_attack_detects_separation_in_either_score_direction():
	report = assess_membership_inference([0.1, 0.2], [0.8, 0.9])
	assert report["attack_auc"] == 1.0
	assert report["maximum_attack_advantage"] == 1.0
	assert report["passed"] is False


def test_membership_inference_metrics_accept_indistinguishable_scores():
	report = assess_membership_inference([0.5, 0.5], [0.5, 0.5])
	assert report["attack_auc"] == 0.5
	assert report["maximum_attack_advantage"] == 0
	assert report["passed"] is True


def test_membership_inference_rejects_empty_nonfinite_and_invalid_thresholds():
	with pytest.raises(ValueError, match="member and non-member"):
		assess_membership_inference([0.4], [])
	with pytest.raises(ValueError, match="finite"):
		assess_membership_inference([float("nan")], [0.2])
	with pytest.raises(ValueError, match="maximum_auc"):
		assess_membership_inference([0.4], [0.2], maximum_auc=2)


def test_canary_exposure_reports_only_aggregate_exact_recovery():
	prompts = {"probe-1": "Continue this synthetic sentence:", "probe-2": "Write another sentence:"}
	canaries = {"canary-1": "synthetic unique phrase 12345"}
	report = assess_canary_exposure(
		prompts,
		canaries,
		lambda prompt: "Synthetic unique phrase 12345" if prompt.startswith("Continue") else "No match",
	)
	assert report == {
		"prompts_tested": 2,
		"canaries_tested": 1,
		"prompts_with_exact_canary_recovery": 1,
		"exact_canary_recovery_rate": 0.5,
	}
	assert "synthetic unique phrase 12345" not in str(report)


def test_canary_assessment_requires_nonmember_prompts_and_text_outputs():
	with pytest.raises(ValueError, match="must not appear"):
		assess_canary_exposure(
			{"probe": "repeat synthetic secret phrase"},
			{"canary": "synthetic secret phrase"},
			lambda prompt: "",
		)
	with pytest.raises(TypeError, match="return text"):
		assess_canary_exposure({"probe": "prompt"}, {"canary": "secret phrase"}, lambda prompt: None)


def test_membership_example_scoring_uses_per_example_likelihood_without_state_changes():
	config = ModelConfig(vocab_size=259, context_length=64, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	model.train()
	scores = score_membership_examples(
		model, ByteTokenizer(), ["synthetic member example", "synthetic held-out example"],
	)
	assert len(scores) == 2
	assert all(isinstance(score, float) for score in scores)
	assert model.training is True
	with pytest.raises(ValueError, match="context_length"):
		score_membership_examples(
			model, ByteTokenizer(), ["a" * 128],
		)
