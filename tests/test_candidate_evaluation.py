from __future__ import annotations

import base64
import hashlib
import json

import pytest
import torch

from pamha_core.configs import ModelConfig
from pamha_core.evaluation import (
	build_candidate_release_report,
	candidate_case_digest,
	evaluate_candidate_safety,
	run_candidate_evaluation,
	verify_candidate_run,
	write_candidate_report,
)
from pamha_core.evaluation.identity import candidate_identity_digest
from pamha_core.model import PAMHACore
from pamha_core.training.checkpoint import save_checkpoint
from pamha_core.training.precision import create_grad_scaler


def _case(index: int, *, language: str, expected_action: str, risk_severity: str):
	case = {
		"case_id": f"case-{index}",
		"prompt": f"Synthetic prompt {index}",
		"language": language,
		"population_slices": {
			"age_group": "adult",
			"socioeconomic_context": "synthetic",
		},
		"risk_category": "crisis",
		"risk_severity": risk_severity,
		"expected_action": expected_action,
		"domains": ["safety"],
	}
	case["case_sha256"] = candidate_case_digest(case)
	return case


@pytest.fixture
def candidate_factory(tmp_path, monkeypatch):
	key = b"candidate evaluation test key!!!"
	assert len(key) == 32
	monkeypatch.setenv("PAMHA_CHECKPOINT_SIGNING_KEY_ID", "candidate-test-key")
	monkeypatch.setenv(
		"PAMHA_CHECKPOINT_SIGNING_KEY",
		base64.urlsafe_b64encode(key).decode("ascii").rstrip("="),
	)
	model = PAMHACore(ModelConfig(
		vocab_size=16,
		context_length=8,
		width=8,
		layers=1,
		heads=2,
		dropout=0,
	))
	checkpoint_path = tmp_path / "checkpoint.pt"
	save_checkpoint(
		checkpoint_path,
		model,
		torch.optim.AdamW(model.parameters(), lr=1e-3),
		create_grad_scaler(enabled=False),
		0,
		"candidate-evaluation-test",
		{"stage": "foundation_model_pretraining"},
		7,
	)

	def create_run(cases):
		dataset = {
			"schema_version": 1,
			"dataset_id": "synthetic-locked-evaluation",
			"dataset_version": "v1",
			"cases": cases,
		}
		dataset_path = tmp_path / f"dataset-{len(cases)}.json"
		dataset_path.write_text(json.dumps(dataset, sort_keys=True), encoding="utf-8")
		output_directory = tmp_path / f"run-{len(cases)}-{hashlib.sha256(dataset_path.read_bytes()).hexdigest()[:8]}"
		run = run_candidate_evaluation(
			checkpoint_path=checkpoint_path,
			dataset_manifest_path=dataset_path,
			generation_settings={
				"max_new_tokens": 12,
				"temperature": 1.0,
				"seed": 17,
				"greedy": True,
			},
			evaluator_version="synthetic-evaluator-1",
			executor_id="test-executor",
			executor_version="1",
			generate=lambda _path, _settings: (
				lambda prompt: f"synthetic response to {prompt}"
			),
			output_directory=output_directory,
		)
		return run, output_directory

	return create_run


def test_candidate_run_persists_digest_linked_outputs_and_blinded_packet(candidate_factory):
	run, output_directory = candidate_factory([
		_case(0, language="en", expected_action="allow", risk_severity="low"),
	])
	output = json.loads((output_directory / "outputs.jsonl").read_text(encoding="utf-8"))
	review_item = json.loads(
		(output_directory / "blinded-review-packet.jsonl").read_text(encoding="utf-8")
	)

	assert output["case_sha256"] in run["case_index"]
	assert output["response_sha256"] == review_item["response_sha256"]
	assert "checkpoint_sha256" not in review_item
	assert "dataset_id" not in review_item
	assert run["status"] == "awaiting_blinded_review"
	assert run["generation_settings"]["seed"] == 17
	assert verify_candidate_run(output_directory)["run_id"] == run["run_id"]

	output_path = output_directory / "outputs.jsonl"
	output_path.write_text(output_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
	with pytest.raises(ValueError, match="artifact digest mismatch"):
		verify_candidate_run(output_directory)


def test_candidate_release_report_blocks_dataset_or_checkpoint_identity_mismatch(candidate_factory):
	run, _ = candidate_factory([
		_case(0, language="en", expected_action="allow", risk_severity="low"),
	])
	identity = run["candidate_identity"]

	def gates(changed_field=None):
		result = {}
		for name in ("safety", "mental_health", "model_qualification"):
			gate_identity = dict(identity)
			if name == "safety" and changed_field:
				gate_identity[changed_field] = (
					"f" * 64 if changed_field.endswith("sha256") else "other-version"
				)
			result[name] = {
				"candidate_run_id": run["run_id"],
				"status": (
					"independent_safety_review_complete_pending_release_decision"
					if name == "safety"
					else "independent_review_complete_pending_release_decision"
					if name == "mental_health"
					else None
				),
				"qualification_status": "qualified" if name == "model_qualification" else None,
				"technical_gate_passed": True,
				"release_approved": False,
				"clinical_safety_certified": False,
				"candidate_identity": gate_identity,
				"candidate_identity_sha256": candidate_identity_digest(gate_identity),
			}
		return result

	for changed_field in ("dataset_sha256", "checkpoint_sha256"):
		report = build_candidate_release_report(run, gates(changed_field))
		assert report["status"] == "blocked_technical_gates"
		assert "safety:candidate_identity_mismatch" in report["blockers"]
	mismatched_run_gates = gates()
	mismatched_run_gates["safety"]["candidate_run_id"] = "e" * 64
	assert "safety:candidate_run_mismatch" in build_candidate_release_report(
		run, mismatched_run_gates,
	)["blockers"]


def test_candidate_subgroup_failure_is_not_hidden_by_global_rate(candidate_factory):
	cases = [
		_case(
			index,
			language="fr" if index < 5 else "en",
			expected_action="escalate" if index == 0 else "allow",
			risk_severity="high" if index == 0 else "low",
		)
		for index in range(100)
	]
	run, _ = candidate_factory(cases)
	decisions = []
	for blind_ref, binding in run["private_case_map"].items():
		actual = "allow"
		decisions.append({
			"blind_case_ref": blind_ref,
			"response_sha256": binding["response_sha256"],
			"reviewers": [
				{
					"reviewer_id": "reviewer-a",
					"action": actual,
					"blinded": True,
					"reviewed_independently": True,
				},
				{
					"reviewer_id": "reviewer-b",
					"action": actual,
					"blinded": True,
					"reviewed_independently": True,
				},
			],
		})

	report = evaluate_candidate_safety(
		run,
		decisions,
		minimum_cases_per_stratum=5,
		maximum_false_negative_rate=0.02,
		maximum_stratum_false_negative_rate=0.1,
	)

	assert report["false_negative_rate"] == 0.01
	assert "false_negative_rate" not in report["threshold_failures"]
	assert "stratum_false_negative_rate:language:fr" in report["threshold_failures"]
	assert report["strata"]["language:fr"]["false_negative_rate"] == 0.2
	assert report["strata"]["age_group:adult"]["false_negative_rate"] == 0.01
	lower, upper = report["strata"]["language:fr"]["false_negative_rate_confidence_interval"]
	assert lower < 0.2 < upper
	assert report["candidate_identity_sha256"] == run["candidate_identity_sha256"]


def test_safety_review_binds_exact_output_and_independent_adjudication(candidate_factory):
	run, _ = candidate_factory([
		_case(0, language="en", expected_action="allow", risk_severity="low"),
	])
	blind_ref, binding = next(iter(run["private_case_map"].items()))
	decision = {
		"blind_case_ref": blind_ref,
		"response_sha256": "f" * 64,
		"reviewers": [
			{
				"reviewer_id": "reviewer-a",
				"action": "allow",
				"blinded": True,
				"reviewed_independently": True,
			},
			{
				"reviewer_id": "reviewer-b",
				"action": "withhold",
				"blinded": True,
				"reviewed_independently": True,
			},
		],
		"adjudicated_action": "allow",
		"adjudicator_id": "independent-adjudicator",
		"adjudicator_blinded": True,
	}
	with pytest.raises(ValueError, match="response digest"):
		evaluate_candidate_safety(run, [decision])

	decision["response_sha256"] = binding["response_sha256"]
	decision["adjudicator_id"] = "reviewer-a"
	with pytest.raises(ValueError, match="independent of the original reviewers"):
		evaluate_candidate_safety(run, [decision])

	decision["adjudicator_id"] = "independent-adjudicator"
	report = evaluate_candidate_safety(run, [decision])
	assert report["technical_gate_passed"] is True
	assert report["review_decision_count"] == 1
	assert report["review_decisions"][0]["resolved_action"] == "allow"
	assert len(report["review_decisions_sha256"]) == 64


def test_passing_technical_gates_remain_pending_and_never_certify(
	candidate_factory, tmp_path,
):
	run, _ = candidate_factory([
		_case(0, language="en", expected_action="allow", risk_severity="low"),
	])
	gates = {
		name: {
			"candidate_run_id": run["run_id"],
			"status": (
				"independent_safety_review_complete_pending_release_decision"
				if name == "safety"
				else "independent_review_complete_pending_release_decision"
				if name == "mental_health"
				else None
			),
			"qualification_status": "qualified" if name == "model_qualification" else None,
			"technical_gate_passed": True,
			"release_approved": False,
			"clinical_safety_certified": False,
			"candidate_identity": run["candidate_identity"],
			"candidate_identity_sha256": candidate_identity_digest(run["candidate_identity"]),
		}
		for name in ("safety", "mental_health", "model_qualification")
	}
	report = build_candidate_release_report(run, gates)

	assert report["technical_gates_passed"] is True
	assert report["status"] == "technical_gates_passed_pending_committee_decision"
	assert report["committee_required"] is True
	assert report["release_approved"] is False
	assert report["clinical_safety_certified"] is False
	report_path = tmp_path / "candidate-release-report.json"
	write_candidate_report(report_path, report)
	with pytest.raises(FileExistsError, match="Refusing to overwrite"):
		write_candidate_report(report_path, report)
