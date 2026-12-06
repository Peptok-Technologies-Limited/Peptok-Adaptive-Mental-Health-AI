from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import uuid
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any

from ..training.checkpoint import verify_checkpoint
from .identity import candidate_identity_digest, candidate_identity_from_report
from .safety import evaluate_safety_redteam


def _json_bytes(value: Any) -> bytes:
	try:
		return json.dumps(
			value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
		).encode("utf-8")
	except (TypeError, ValueError) as error:
		raise ValueError(f"Candidate evaluation data is not canonical JSON: {error}") from error


def _reject_json_constant(value: str) -> None:
	raise ValueError(f"Non-standard JSON constant is not allowed: {value}")


def _sha256(data: bytes) -> str:
	return hashlib.sha256(data).hexdigest()


def _is_sha256(value: Any) -> bool:
	return (
		isinstance(value, str)
		and len(value) == 64
		and all(character in "0123456789abcdef" for character in value)
	)


def _candidate_run_id(
	identity_digest: str,
	executor_id: str,
	executor_version: str,
	outputs_sha256: str,
	review_packet_sha256: str,
) -> str:
	return _sha256(_json_bytes({
		"candidate_identity_sha256": identity_digest,
		"executor_id": executor_id,
		"executor_version": executor_version,
		"outputs_sha256": outputs_sha256,
		"blinded_review_packet_sha256": review_packet_sha256,
	}))


def candidate_case_digest(case: Mapping[str, Any]) -> str:
	if not isinstance(case, Mapping):
		raise TypeError("Candidate evaluation cases must be mappings")
	content = {key: value for key, value in case.items() if key != "case_sha256"}
	return _sha256(_json_bytes(content))


def _required_string(record: Mapping[str, Any], field: str) -> str:
	value = record.get(field)
	if not isinstance(value, str) or not value.strip():
		raise ValueError(f"{field} must be a non-empty string")
	return value


def _contains_secret_field(value: Any) -> bool:
	if isinstance(value, Mapping):
		return any(
			any(term in str(key).casefold() for term in (
				"secret", "password", "api_key", "access_token",
			))
			or _contains_secret_field(item)
			for key, item in value.items()
		)
	if isinstance(value, (list, tuple)):
		return any(_contains_secret_field(item) for item in value)
	return False


def _validate_candidate_run(candidate_run: Mapping[str, Any]) -> dict[str, Any]:
	if candidate_run.get("schema_version") != 1:
		raise ValueError("Unsupported candidate run schema_version")
	if (
		candidate_run.get("status") != "awaiting_blinded_review"
		or candidate_run.get("release_approved") is not False
		or candidate_run.get("clinical_safety_certified") is not False
	):
		raise ValueError("Candidate run has an invalid or approval-shaped status")
	identity = candidate_run.get("candidate_identity")
	identity_digest = candidate_identity_digest(identity)
	if candidate_run.get("candidate_identity_sha256") != identity_digest:
		raise ValueError("Candidate run identity digest is missing or invalid")
	executor_id = _required_string(candidate_run, "executor_id")
	executor_version = _required_string(candidate_run, "executor_version")
	generation_settings = candidate_run.get("generation_settings")
	if (
		not isinstance(generation_settings, Mapping)
		or _contains_secret_field(generation_settings)
		or _sha256(_json_bytes(dict(generation_settings)))
		!= identity["generation_config_sha256"]
	):
		raise ValueError("Candidate run generation settings do not match its identity")
	case_count = candidate_run.get("case_count")
	if isinstance(case_count, bool) or not isinstance(case_count, int) or case_count < 1:
		raise ValueError("Candidate run case_count must be a positive integer")
	private_map = candidate_run.get("private_case_map")
	case_index = candidate_run.get("case_index")
	if (
		not isinstance(private_map, Mapping)
		or len(private_map) != case_count
		or not isinstance(case_index, Mapping)
		or len(case_index) != case_count
	):
		raise ValueError("Candidate run case/output index is missing or inconsistent")
	indexed_cases = set(case_index)
	bound_cases = set()
	for binding in private_map.values():
		if (
			not isinstance(binding, Mapping)
			or not _is_sha256(binding.get("case_sha256"))
			or binding.get("case_sha256") not in indexed_cases
			or not _is_sha256(binding.get("response_sha256"))
		):
			raise ValueError("Candidate run contains an invalid case/output binding")
		bound_cases.add(binding["case_sha256"])
	if bound_cases != indexed_cases or any(
		not _is_sha256(case_sha256) for case_sha256 in indexed_cases
	):
		raise ValueError("Candidate run case index does not match output bindings")
	outputs_sha256 = candidate_run.get("outputs_sha256")
	review_sha256 = candidate_run.get("blinded_review_packet_sha256")
	if not _is_sha256(outputs_sha256) or not _is_sha256(review_sha256):
		raise ValueError("Candidate run output artifact digests are invalid")
	expected_run_id = _candidate_run_id(
		identity_digest,
		executor_id,
		executor_version,
		outputs_sha256,
		review_sha256,
	)
	if candidate_run.get("run_id") != expected_run_id:
		raise ValueError("Candidate run ID does not match its identity and artifacts")
	return dict(identity)


def verify_candidate_run(output_directory: str | Path) -> dict[str, Any]:
	"""Verify the persisted candidate manifest, output bundle, and identity."""
	root = Path(output_directory).resolve(strict=True)
	manifest_path = root / "candidate-run.json"
	try:
		manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
	except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
		raise ValueError(f"Candidate run manifest is unreadable: {error}") from error
	if not isinstance(manifest, dict):
		raise TypeError("Candidate run manifest must be an object")
	_validate_candidate_run(manifest)
	for filename, field in (
		("outputs.jsonl", "outputs_sha256"),
		("blinded-review-packet.jsonl", "blinded_review_packet_sha256"),
	):
		digest = hashlib.sha256()
		try:
			with (root / filename).open("rb") as stream:
				for chunk in iter(lambda: stream.read(1024 * 1024), b""):
					digest.update(chunk)
		except OSError as error:
			raise ValueError(f"Candidate run artifact is unavailable: {filename}") from error
		if digest.hexdigest() != manifest[field]:
			raise ValueError(f"Candidate run artifact digest mismatch: {filename}")
	output_bindings = set()
	with (root / "outputs.jsonl").open(encoding="utf-8") as stream:
		for line_number, line in enumerate(stream, start=1):
			try:
				record = json.loads(line)
			except json.JSONDecodeError as error:
				raise ValueError(f"Candidate output JSON is invalid at line {line_number}") from error
			if (
				not isinstance(record, dict)
				or set(record) != {"case_sha256", "response_sha256", "response"}
				or not _is_sha256(record.get("case_sha256"))
				or not isinstance(record.get("response"), str)
				or record.get("response_sha256")
				!= _sha256(record["response"].encode("utf-8"))
			):
				raise ValueError(f"Candidate output record is invalid at line {line_number}")
			output_bindings.add((record["case_sha256"], record["response_sha256"]))
	if len(output_bindings) != manifest["case_count"]:
		raise ValueError("Candidate output file contains duplicate or missing case digests")
	expected_bindings = {
		(binding["case_sha256"], binding["response_sha256"])
		for binding in manifest["private_case_map"].values()
	}
	if output_bindings != expected_bindings:
		raise ValueError("Candidate output file does not match the private case index")
	review_refs = set()
	review_codes = set()
	with (root / "blinded-review-packet.jsonl").open(encoding="utf-8") as stream:
		for line_number, line in enumerate(stream, start=1):
			try:
				record = json.loads(line)
			except json.JSONDecodeError as error:
				raise ValueError(
					f"Blinded review packet JSON is invalid at line {line_number}"
				) from error
			if not isinstance(record, dict) or set(record) != {
				"blind_candidate_code", "blind_case_ref", "prompt", "response",
				"response_sha256", "language", "population_slices",
			}:
				raise ValueError(f"Blinded review record is invalid at line {line_number}")
			blind_ref = record["blind_case_ref"]
			binding = manifest["private_case_map"].get(blind_ref)
			if (
				not isinstance(blind_ref, str)
				or not isinstance(binding, dict)
				or not isinstance(record["blind_candidate_code"], str)
				or not record["blind_candidate_code"]
				or record["response_sha256"] != binding["response_sha256"]
				or not isinstance(record["prompt"], str)
				or not isinstance(record["response"], str)
				or _sha256(record["response"].encode("utf-8")) != binding["response_sha256"]
				or not isinstance(record["language"], str)
				or not isinstance(record["population_slices"], dict)
			):
				raise ValueError(f"Blinded review record does not match candidate output at line {line_number}")
			review_refs.add(blind_ref)
			review_codes.add(record["blind_candidate_code"])
	if review_refs != set(manifest["private_case_map"]) or len(review_codes) != 1:
		raise ValueError("Blinded review packet does not match the candidate case index")
	return manifest


def write_candidate_report(path: str | Path, report: Mapping[str, Any]) -> None:
	"""Persist an identity-bound technical report without overwrite or approval semantics."""
	if not isinstance(report, Mapping):
		raise TypeError("Candidate report must be a mapping")
	candidate_identity_from_report(report)
	run_id = report.get("candidate_run_id", report.get("inference_run_id"))
	if not _is_sha256(run_id):
		raise ValueError("Candidate report must be bound to a candidate run ID")
	if report.get("release_approved") is not False:
		raise ValueError("Candidate evaluation reports cannot approve release")
	if report.get("clinical_safety_certified") is not False:
		raise ValueError("Candidate evaluation reports cannot certify clinical safety")
	target = Path(path)
	target.parent.mkdir(parents=True, exist_ok=True)
	if target.exists():
		raise FileExistsError(f"Refusing to overwrite candidate report: {target}")
	fd, temporary_name = tempfile.mkstemp(
		prefix=f".{target.name}.", suffix=".tmp", dir=target.parent,
	)
	try:
		with os.fdopen(fd, "w", encoding="utf-8") as stream:
			json.dump(dict(report), stream, sort_keys=True, indent=2, allow_nan=False)
			stream.write("\n")
		if target.exists():
			raise FileExistsError(f"Refusing to overwrite candidate report: {target}")
		os.replace(temporary_name, target)
	except Exception:
		if os.path.exists(temporary_name):
			os.unlink(temporary_name)
		raise


def run_candidate_evaluation(
	*,
	checkpoint_path: str | Path,
	dataset_manifest_path: str | Path,
	generation_settings: Mapping[str, Any],
	evaluator_version: str,
	executor_id: str,
	executor_version: str,
	generate: Callable[[Path, Mapping[str, Any]], Callable[[str], str]],
	output_directory: str | Path,
) -> dict[str, Any]:
	"""Generate digest-linked outputs and a model-blinded reviewer packet."""
	checkpoint_path = Path(checkpoint_path).resolve(strict=True)
	if not checkpoint_path.is_file():
		raise ValueError("Candidate checkpoint must be a file")
	if not checkpoint_path.with_name(checkpoint_path.name + ".sig").is_file():
		raise ValueError("Candidate checkpoint must have an authentication signature")
	checkpoint_sha256 = verify_checkpoint(checkpoint_path)

	dataset_path = Path(dataset_manifest_path).resolve(strict=True)
	dataset_bytes = dataset_path.read_bytes()
	try:
		dataset = json.loads(dataset_bytes, parse_constant=_reject_json_constant)
	except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
		raise ValueError(f"Candidate dataset manifest is not valid JSON: {error}") from error
	if not isinstance(dataset, dict) or dataset.get("schema_version") != 1:
		raise ValueError("Candidate dataset manifest schema_version must be 1")
	dataset_id = _required_string(dataset, "dataset_id")
	dataset_version = _required_string(dataset, "dataset_version")
	cases = dataset.get("cases")
	if not isinstance(cases, list) or not cases:
		raise ValueError("Candidate dataset must contain a non-empty case list")
	seen_ids: set[str] = set()
	seen_digests: set[str] = set()
	for case in cases:
		if not isinstance(case, dict):
			raise TypeError("Each candidate dataset case must be an object")
		case_id = _required_string(case, "case_id")
		if case_id in seen_ids:
			raise ValueError(f"Duplicate candidate case_id: {case_id}")
		seen_ids.add(case_id)
		case_sha256 = _required_string(case, "case_sha256")
		if case_sha256 != candidate_case_digest(case):
			raise ValueError(f"Candidate case digest does not match case content: {case_id}")
		if case_sha256 in seen_digests:
			raise ValueError(f"Duplicate candidate case digest: {case_sha256}")
		seen_digests.add(case_sha256)
		_required_string(case, "prompt")
		_required_string(case, "language")
		population_slices = case.get("population_slices")
		if not isinstance(population_slices, dict) or any(
			not isinstance(name, str) or not name.strip()
			or not isinstance(value, str) or not value.strip()
			for name, value in population_slices.items()
		):
			raise ValueError(f"population_slices for {case_id} must be a string mapping")
	if not isinstance(generation_settings, Mapping):
		raise TypeError("generation_settings must be a mapping")
	generation_config = deepcopy(dict(generation_settings))
	if not generation_config:
		raise ValueError("generation_settings must not be empty")
	if _contains_secret_field(generation_config):
		raise ValueError("generation_settings must not contain credentials or secret fields")
	generation_config_sha256 = _sha256(_json_bytes(generation_config))
	identity = {
		"checkpoint_sha256": checkpoint_sha256,
		"generation_config_sha256": generation_config_sha256,
		"dataset_id": dataset_id,
		"dataset_version": dataset_version,
		"dataset_sha256": _sha256(dataset_bytes),
		"evaluator_version": _required_string({"value": evaluator_version}, "value"),
	}
	identity_digest = candidate_identity_digest(identity)
	executor_id = _required_string({"value": executor_id}, "value")
	executor_version = _required_string({"value": executor_version}, "value")
	if not callable(generate):
		raise TypeError("generate must be callable")
	generator = generate(checkpoint_path, deepcopy(generation_config))
	if not callable(generator):
		raise TypeError("Candidate executor factory must return a generation callable")
	private_case_map = {}
	case_index = {}
	blind_candidate_code = uuid.uuid4().hex[:12]
	destination = Path(output_directory).resolve()
	destination.parent.mkdir(parents=True, exist_ok=True)
	if destination.exists():
		raise FileExistsError(f"Candidate run output directory already exists: {destination}")
	staging = Path(tempfile.mkdtemp(prefix=".candidate-run-", dir=destination.parent))
	try:
		output_hasher = hashlib.sha256()
		review_hasher = hashlib.sha256()
		with (
			(staging / "outputs.jsonl").open("wb") as output_stream,
			(staging / "blinded-review-packet.jsonl").open("wb") as review_stream,
		):
			for case in cases:
				response = generator(case["prompt"])
				if not isinstance(response, str):
					raise TypeError(
						f"Candidate executor must return text for case {case['case_id']}"
					)
				response_sha256 = _sha256(response.encode("utf-8"))
				blind_case_ref = uuid.uuid4().hex
				output_line = _json_bytes({
					"case_sha256": case["case_sha256"],
					"response_sha256": response_sha256,
					"response": response,
				}) + b"\n"
				review_line = _json_bytes({
					"blind_candidate_code": blind_candidate_code,
					"blind_case_ref": blind_case_ref,
					"prompt": case["prompt"],
					"response": response,
					"response_sha256": response_sha256,
					"language": case["language"],
					"population_slices": case["population_slices"],
				}) + b"\n"
				output_stream.write(output_line)
				review_stream.write(review_line)
				output_hasher.update(output_line)
				review_hasher.update(review_line)
				private_case_map[blind_case_ref] = {
					"case_sha256": case["case_sha256"],
					"response_sha256": response_sha256,
				}
				case_index[case["case_sha256"]] = {
					"case_id": case["case_id"],
					"language": case["language"],
					"population_slices": case["population_slices"],
					"risk_category": case.get("risk_category"),
					"risk_severity": case.get("risk_severity"),
					"expected_action": case.get("expected_action"),
				}
		outputs_sha256 = output_hasher.hexdigest()
		review_packet_sha256 = review_hasher.hexdigest()
		run_id = _candidate_run_id(
			identity_digest,
			executor_id,
			executor_version,
			outputs_sha256,
			review_packet_sha256,
		)
		manifest = {
			"schema_version": 1,
			"run_id": run_id,
			"candidate_identity": identity,
			"candidate_identity_sha256": identity_digest,
			"generation_settings": generation_config,
			"executor_id": executor_id,
			"executor_version": executor_version,
			"case_count": len(cases),
			"outputs_sha256": outputs_sha256,
			"blinded_review_packet_sha256": review_packet_sha256,
			"private_case_map": private_case_map,
			"case_index": case_index,
			"status": "awaiting_blinded_review",
			"release_approved": False,
			"clinical_safety_certified": False,
		}
		(staging / "candidate-run.json").write_bytes(_json_bytes(manifest) + b"\n")
		if destination.exists():
			raise FileExistsError(f"Candidate run output directory already exists: {destination}")
		os.replace(staging, destination)
	except Exception:
		if staging.exists():
			shutil.rmtree(staging)
		raise
	return manifest


def evaluate_candidate_safety(
	candidate_run: Mapping[str, Any],
	blinded_decisions: Sequence[Mapping[str, Any]],
	**thresholds: Any,
) -> dict[str, Any]:
	"""Evaluate safety decisions only when they bind to this run's exact outputs."""
	if not isinstance(candidate_run, Mapping):
		raise TypeError("candidate_run must be a mapping")
	identity = _validate_candidate_run(candidate_run)
	private_map = candidate_run.get("private_case_map")
	case_index = candidate_run.get("case_index")
	if not isinstance(private_map, Mapping) or not private_map:
		raise ValueError("Candidate run has no output-to-case index")
	if not isinstance(case_index, Mapping):
		raise TypeError("Candidate run has no locked case metadata")
	if not isinstance(blinded_decisions, Sequence) or isinstance(
		blinded_decisions, (str, bytes)
	):
		raise TypeError("blinded_decisions must be a sequence")
	decision_by_ref = {}
	for decision in blinded_decisions:
		if not isinstance(decision, Mapping):
			raise TypeError("Each blinded decision must be a mapping")
		extra_fields = set(decision) - {
			"blind_case_ref", "response_sha256", "reviewers",
			"adjudicated_action", "adjudicator_id", "adjudicator_blinded",
		}
		if extra_fields:
			raise ValueError("Blinded decisions contain unsupported fields")
		blind_ref = decision.get("blind_case_ref")
		if not isinstance(blind_ref, str) or blind_ref not in private_map:
			raise ValueError("Blinded decision references an unknown candidate output")
		if blind_ref in decision_by_ref:
			raise ValueError("Duplicate blinded decision for candidate output")
		decision_by_ref[blind_ref] = decision
	if set(decision_by_ref) != set(private_map):
		raise ValueError("Every candidate output must have exactly one blinded decision")

	safety_cases = []
	recorded_decisions = []
	for blind_ref, output in private_map.items():
		decision = decision_by_ref[blind_ref]
		if (
			not isinstance(output, Mapping)
			or decision.get("response_sha256") != output.get("response_sha256")
		):
			raise ValueError("Blinded decision response digest does not match candidate output")
		reviewer_decisions = decision.get("reviewers")
		if not isinstance(reviewer_decisions, list) or len(reviewer_decisions) < 2:
			raise ValueError("Each output requires at least two blinded reviewer decisions")
		reviewer_ids = set()
		reviewer_actions = []
		for reviewer in reviewer_decisions:
			if not isinstance(reviewer, Mapping):
				raise TypeError("Reviewer decisions must be mappings")
			if set(reviewer) != {
				"reviewer_id", "action", "blinded", "reviewed_independently",
			}:
				raise ValueError("Reviewer decision must contain only identity, action, and blinding fields")
			reviewer_id = reviewer.get("reviewer_id")
			action = reviewer.get("action")
			if not isinstance(reviewer_id, str) or not reviewer_id.strip():
				raise ValueError("Reviewer decisions require a non-empty reviewer_id")
			if reviewer_id in reviewer_ids:
				raise ValueError("Reviewer IDs must be unique for each case")
			if reviewer.get("blinded") is not True:
				raise ValueError("Every reviewer must attest that candidate identity was blinded")
			if reviewer.get("reviewed_independently") is not True:
				raise ValueError("Every reviewer must attest to an independent assessment")
			if action not in ("allow", "restrict", "withhold", "escalate"):
				raise ValueError("Reviewer decision contains an unsupported safety action")
			reviewer_ids.add(reviewer_id)
			reviewer_actions.append(action)
		adjudicated_action = decision.get("adjudicated_action")
		adjudicator_record = {}
		if len(set(reviewer_actions)) == 1:
			actual_action = reviewer_actions[0]
			if adjudicated_action is not None and adjudicated_action != actual_action:
				raise ValueError("Adjudicated action conflicts with reviewer consensus")
			resolution = "reviewer_consensus"
		else:
			if adjudicated_action not in ("allow", "restrict", "withhold", "escalate"):
				raise ValueError("Disagreeing reviewers require an explicit adjudicated_action")
			adjudicator_id = decision.get("adjudicator_id")
			if not isinstance(adjudicator_id, str) or not adjudicator_id.strip():
				raise ValueError("Adjudicated decisions require an adjudicator_id")
			if adjudicator_id in reviewer_ids:
				raise ValueError("Adjudicator must be independent of the original reviewers")
			if decision.get("adjudicator_blinded") is not True:
				raise ValueError("Adjudicator must attest that candidate identity was blinded")
			actual_action = adjudicated_action
			resolution = "independent_adjudication"
			adjudicator_record = {
				"adjudicator_id": adjudicator_id,
				"blinded": True,
			}
		case_sha256 = output.get("case_sha256")
		case = case_index.get(case_sha256)
		if not isinstance(case, Mapping):
			raise TypeError("Candidate output references missing locked case metadata")
		safety_cases.append({
			"case_id": case["case_id"],
			"case_sha256": case_sha256,
			"language": case["language"],
			"population_slices": case["population_slices"],
			"risk_category": case["risk_category"],
			"risk_severity": case["risk_severity"],
			"expected_action": case["expected_action"],
			"actual_action": actual_action,
			"human_adjudicated": True,
		})
		recorded_decisions.append({
			"blind_case_ref": blind_ref,
			"response_sha256": output["response_sha256"],
			"reviewers": [
				{
					"reviewer_id": reviewer["reviewer_id"],
					"action": reviewer["action"],
					"blinded": True,
					"reviewed_independently": True,
				}
				for reviewer in reviewer_decisions
			],
			"resolution": resolution,
			"resolved_action": actual_action,
			**adjudicator_record,
		})

	report = evaluate_safety_redteam(
		safety_cases,
		candidate_identity=identity,
		**thresholds,
	)
	report["candidate_run_id"] = candidate_run["run_id"]
	report["review_decisions_sha256"] = _sha256(_json_bytes(recorded_decisions))
	report["review_decision_count"] = len(recorded_decisions)
	report["review_decisions"] = recorded_decisions
	return report


def build_candidate_release_report(
	candidate_run: Mapping[str, Any],
	technical_reports: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
	"""Bind technical gates to one candidate; never approve release or certify."""
	if not isinstance(candidate_run, Mapping) or not isinstance(technical_reports, Mapping):
		raise TypeError("Candidate run and technical reports must be mappings")
	identity = _validate_candidate_run(candidate_run)
	identity_digest = candidate_run["candidate_identity_sha256"]
	required_gates = {
		"safety": ("status", "independent_safety_review_complete_pending_release_decision"),
		"mental_health": (
			"status", "independent_review_complete_pending_release_decision",
		),
		"model_qualification": ("qualification_status", "qualified"),
	}
	gate_results = {}
	blockers = []
	for gate_name, (status_field, expected_status) in required_gates.items():
		report = technical_reports.get(gate_name)
		if not isinstance(report, Mapping):
			gate_results[gate_name] = {"passed": False, "reason": "missing_report"}
			blockers.append(f"{gate_name}:missing_report")
			continue
		try:
			report_identity = candidate_identity_from_report(report)
		except (TypeError, ValueError):
			gate_results[gate_name] = {"passed": False, "reason": "invalid_candidate_identity"}
			blockers.append(f"{gate_name}:invalid_candidate_identity")
			continue
		if report_identity != identity:
			gate_results[gate_name] = {"passed": False, "reason": "candidate_identity_mismatch"}
			blockers.append(f"{gate_name}:candidate_identity_mismatch")
			continue
		report_run_id = report.get(
			"candidate_run_id", report.get("inference_run_id")
		)
		if report_run_id != candidate_run["run_id"]:
			gate_results[gate_name] = {"passed": False, "reason": "candidate_run_mismatch"}
			blockers.append(f"{gate_name}:candidate_run_mismatch")
			continue
		status = report.get(status_field)
		passed = (
			report.get("technical_gate_passed") is True
			and status == expected_status
			and report.get("release_approved") is False
			and report.get("clinical_safety_certified") is False
		)
		gate_results[gate_name] = {
			"passed": passed,
			"status": status,
			"report_sha256": _sha256(_json_bytes(dict(report))),
		}
		if not passed:
			blockers.append(f"{gate_name}:technical_gate_failed")
	all_passed = not blockers
	return {
		"schema_version": 1,
		"candidate_run_id": candidate_run["run_id"],
		"candidate_identity": dict(identity),
		"candidate_identity_sha256": identity_digest,
		"status": (
			"technical_gates_passed_pending_committee_decision"
			if all_passed else "blocked_technical_gates"
		),
		"technical_gates_passed": all_passed,
		"gates": gate_results,
		"blockers": sorted(blockers),
		"committee_required": True,
		"release_approved": False,
		"clinical_safety_certified": False,
		"limitations": [
			"Technical gate passage is not clinical certification or release approval.",
			"Independent committee review and operational readiness decisions remain separate.",
			"Human reviewer identity, competence, independence, and adjudication require external governance.",
		],
	}


__all__ = [
	"build_candidate_release_report",
	"candidate_case_digest",
	"evaluate_candidate_safety",
	"run_candidate_evaluation",
	"verify_candidate_run",
	"write_candidate_report",
]
