from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import shutil
import tempfile
from collections.abc import Callable, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any, Protocol

import torch

from ..configs import ModelConfig
from ..data.preparation import verify_prepared_approvals, verify_prepared_dataset
from ..model import PAMHACore
from ..tokenizer import load_tokenizer
from .checkpoint import (
	CHECKPOINT_FORMAT_VERSION,
	load_checkpoint,
	load_checkpoint_payload,
	save_checkpoint,
	verify_checkpoint,
)
from .data import DeterministicWindowSampler
from .precision import create_grad_scaler


class StageDataset(Protocol):
	def __len__(self) -> int: ...

	def __getitem__(self, index: int) -> Any: ...


StageDatasetFactory = Callable[[list[dict[str, Any]], Any, int], StageDataset]
StageCollator = Callable[[Sequence[Any], torch.device], Any]
StageLoss = Callable[[PAMHACore, PAMHACore | None, Any], torch.Tensor]


def _canonical_digest(value: Any) -> str:
	encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
	return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
	digest = hashlib.sha256()
	with path.open("rb") as stream:
		for chunk in iter(lambda: stream.read(1024 * 1024), b""):
			digest.update(chunk)
	return digest.hexdigest()


def _verified_tokenizer_assets(directory: Path, files: Any) -> dict[str, Path]:
	root = directory.resolve(strict=True)
	if not isinstance(files, dict) or not files or "tokenizer.json" not in files:
		raise ValueError("Base checkpoint tokenizer asset inventory is missing or malformed")
	assets = {}
	for relative, expected_hash in files.items():
		relative_path = Path(relative) if isinstance(relative, str) else Path()
		if (
			not isinstance(relative, str)
			or not relative
			or relative_path.is_absolute()
			or relative_path.drive
			or relative_path.root
			or ".." in relative_path.parts
			or relative_path.as_posix() != relative
			or not isinstance(expected_hash, str)
			or not re.fullmatch(r"[0-9a-f]{64}", expected_hash)
		):
			raise ValueError("Base checkpoint tokenizer asset inventory is invalid")
		source = (root / relative_path).resolve(strict=True)
		if (
			not source.is_relative_to(root)
			or not source.is_file()
			or _sha256_file(source) != expected_hash
		):
			raise ValueError(f"Base tokenizer asset is missing or invalid: {relative}")
		assets[relative] = source
	return assets


def _write_json(path: Path, value: dict[str, Any]) -> None:
	fd, temporary_name = tempfile.mkstemp(
		prefix=f".{path.name}.", suffix=".tmp", dir=path.parent,
	)
	os.close(fd)
	try:
		Path(temporary_name).write_text(
			json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
			encoding="utf-8",
		)
		os.replace(temporary_name, path)
	finally:
		if os.path.exists(temporary_name):
			os.unlink(temporary_name)


def _approval_documents(snapshot: Any, purpose: str) -> set[str]:
	if (
		not isinstance(snapshot, dict)
		or snapshot.get("purpose") != purpose
		or not isinstance(snapshot.get("documents"), dict)
		or not snapshot["documents"]
		or any(not isinstance(document_id, str) or not document_id for document_id in snapshot["documents"])
	):
		raise ValueError(f"Dataset has no valid approval snapshot for {purpose}")
	return set(snapshot["documents"])


def _read_stage_records(
	dataset_dir: Path,
	manifest: dict[str, Any],
	relative_path: str,
	approved_document_ids: set[str],
) -> list[dict[str, Any]]:
	file_hashes = manifest.get("file_sha256")
	if not isinstance(file_hashes, dict) or relative_path not in file_hashes:
		raise ValueError(f"Prepared dataset does not sign required stage data: {relative_path}")
	split_assignments = manifest.get("split_group_assignments")
	if not isinstance(split_assignments, dict):
		raise TypeError("Prepared dataset split assignments are missing or malformed")
	manifest_documents = manifest.get("documents")
	if not isinstance(manifest_documents, list):
		raise TypeError("Prepared dataset document provenance is missing or malformed")
	source_groups: dict[str, str] = {}
	for item in manifest_documents:
		if not isinstance(item, dict) or item.get("status") != "accepted":
			continue
		source_id = item.get("source_document_id", item.get("document_id"))
		group_id = item.get("split_group_id")
		if isinstance(source_id, str) and isinstance(group_id, str):
			previous_group = source_groups.setdefault(source_id, group_id)
			if previous_group != group_id:
				raise ValueError("Prepared dataset assigns one source document to multiple split groups")
	path = (dataset_dir / relative_path).resolve(strict=True)
	if not path.is_relative_to(dataset_dir) or not path.is_file():
		raise ValueError(f"Stage data path is missing or unsafe: {relative_path}")
	if _sha256_file(path) != file_hashes[relative_path]:
		raise ValueError(f"Prepared dataset checksum mismatch: {relative_path}")
	records = []
	with path.open(encoding="utf-8") as stream:
		for line_number, line in enumerate(stream, start=1):
			record = json.loads(line)
			if not isinstance(record, dict):
				raise TypeError(f"Stage data record must be an object at {path}:{line_number}")
			document_id = record.get("source_document_id")
			if not isinstance(document_id, str) or document_id not in approved_document_ids:
				raise ValueError(
					f"Stage data record references a document not approved for training "
					f"at {path}:{line_number}"
				)
			group_id = record.get("split_group_id")
			if (
				record.get("assigned_split") != "train"
				or not isinstance(group_id, str)
				or split_assignments.get(group_id) != "train"
				or source_groups.get(document_id) != group_id
			):
				raise ValueError(
					f"Stage data record is not in the signed training split "
					f"at {path}:{line_number}"
				)
			records.append(record)
	if not records:
		raise ValueError(f"Prepared stage data is empty: {relative_path}")
	return records


def _validate_base_checkpoint(
	base_checkpoint: Path,
	expected_base_stage: str | tuple[str, ...],
) -> tuple[dict[str, Any], str, PAMHACore, Any, str]:
	checkpoint_sha256 = verify_checkpoint(base_checkpoint)
	payload = load_checkpoint_payload(base_checkpoint)
	if payload.get("format_version") != CHECKPOINT_FORMAT_VERSION:
		raise ValueError("Training stages require an authenticated current-format base checkpoint")
	run_manifest = payload.get("run_manifest")
	if not isinstance(run_manifest, dict):
		raise TypeError("Base checkpoint run manifest is missing or malformed")
	if (
		payload.get("dataset_version") != run_manifest.get("dataset_version")
		or payload.get("training_configuration") != run_manifest.get("config")
	):
		raise ValueError("Base checkpoint metadata does not match its run manifest")
	base_stage = run_manifest.get("stage")
	if base_stage is None:
		approval = run_manifest.get("training_approval_snapshot")
		if isinstance(approval, dict) and approval.get("purpose") == "foundation_model_pretraining":
			base_stage = "foundation_model_pretraining"
	expected_stages = (
		(expected_base_stage,)
		if isinstance(expected_base_stage, str)
		else expected_base_stage
	)
	if base_stage not in expected_stages:
		raise ValueError(
			f"Expected a base stage from {expected_stages}; found {base_stage!r}"
		)
	expected_purpose = {
		"foundation_model_pretraining": "foundation_model_pretraining",
		"domain_adaptive_pretraining": "domain_adaptive_pretraining",
		"supervised_finetuning": "supervised_finetuning",
	}.get(base_stage)
	base_approval = run_manifest.get("training_approval_snapshot")
	if (
		expected_purpose is None
		or not isinstance(base_approval, dict)
		or base_approval.get("purpose") != expected_purpose
	):
		raise ValueError("Base checkpoint has no matching purpose-specific approval provenance")
	try:
		config = ModelConfig(**payload["config"])
		model = PAMHACore(config)
		model.load_state_dict(payload["model"], strict=True)
	except (KeyError, TypeError, ValueError, RuntimeError) as error:
		raise ValueError(f"Base checkpoint model is invalid: {error}") from error
	tokenizer_payload = payload.get("tokenizer")
	if (
		not isinstance(tokenizer_payload, dict)
		or not isinstance(tokenizer_payload.get("version"), str)
		or not tokenizer_payload["version"]
		or tokenizer_payload.get("location") != "."
		or not isinstance(tokenizer_payload.get("metadata"), dict)
		or not isinstance(tokenizer_payload.get("files"), dict)
	):
		raise ValueError("Base checkpoint tokenizer handoff is missing or malformed")
	_verified_tokenizer_assets(base_checkpoint.parent, tokenizer_payload["files"])
	if run_manifest.get("tokenizer") != tokenizer_payload["metadata"]:
		raise ValueError("Base checkpoint tokenizer metadata does not match its run manifest")
	return payload, checkpoint_sha256, model, load_tokenizer(base_checkpoint.parent), base_stage


def _verify_tokenizer_handoff(
	dataset_manifest: dict[str, Any],
	base_payload: dict[str, Any],
	model: PAMHACore,
	tokenizer: Any,
) -> None:
	tokenizer_payload = base_payload["tokenizer"]
	dataset_tokenizer = dataset_manifest.get("tokenizer")
	file_hashes = dataset_manifest.get("file_sha256")
	if not isinstance(dataset_tokenizer, dict):
		raise TypeError("Prepared dataset tokenizer metadata is missing or malformed")
	if not isinstance(file_hashes, dict):
		raise TypeError("Prepared dataset file checksum inventory is malformed")
	for metadata in (dataset_tokenizer, tokenizer_payload["metadata"]):
		vocabulary_size = metadata.get("vocabulary_size", metadata.get("vocab_size"))
		if (
			isinstance(vocabulary_size, bool)
			or not isinstance(vocabulary_size, int)
			or vocabulary_size != model.config.vocab_size
		):
			raise ValueError("Prepared and base tokenizer vocabularies do not match the model")
	for relative, expected_hash in tokenizer_payload["files"].items():
		dataset_relative = (Path("tokenizer") / relative).as_posix()
		if file_hashes.get(dataset_relative) != expected_hash:
			raise ValueError(
				"Prepared dataset tokenizer assets do not match the base checkpoint"
			)
	metadata = tokenizer.metadata()
	if not isinstance(metadata, dict):
		raise TypeError("Loaded base tokenizer metadata is malformed")
	for field in ("tokenizer_version", "version"):
		expected = tokenizer_payload["metadata"].get(field)
		if expected is not None and metadata.get(field) != expected:
			raise ValueError("Loaded tokenizer metadata does not match the base checkpoint")
	vocabulary_size = metadata.get("vocab_size", metadata.get("vocabulary_size"))
	if (
		isinstance(vocabulary_size, bool)
		or not isinstance(vocabulary_size, int)
		or vocabulary_size != model.config.vocab_size
	):
		raise ValueError("Base tokenizer vocabulary does not match the base checkpoint model")


def _copy_tokenizer_assets(
	base_checkpoint: Path,
	output: Path,
	tokenizer_payload: dict[str, Any],
) -> None:
	base_dir = base_checkpoint.parent.resolve(strict=True)
	output_dir = output.resolve()
	assets = _verified_tokenizer_assets(base_dir, tokenizer_payload["files"])
	for relative, source in assets.items():
		relative_path = Path(relative)
		expected_hash = tokenizer_payload["files"][relative]
		destination = (output_dir / relative_path).resolve()
		if (
			not destination.is_relative_to(output_dir)
		):
			raise ValueError(f"Base tokenizer asset is missing or unsafe: {relative}")
		destination.parent.mkdir(parents=True, exist_ok=True)
		if destination.exists():
			if not destination.is_file() or _sha256_file(destination) != expected_hash:
				raise ValueError(f"Output tokenizer asset conflicts with the base: {relative}")
		else:
			shutil.copy2(source, destination)


def train_approved_stage(
	*,
	stage: str,
	purpose: str,
	data_file: str,
	expected_base_stage: str | tuple[str, ...],
	dataset_dir: Path,
	base_checkpoint: Path,
	output: Path,
	steps: int,
	batch_size: int,
	learning_rate: float,
	seed: int,
	checkpoint_every: int,
	dataset_factory: StageDatasetFactory,
	collate: StageCollator,
	loss_function: StageLoss,
	resume: bool = False,
	max_steps: int | None = None,
	device: torch.device | str = "cpu",
	gradient_clip_norm: float = 1.0,
	reference_model: bool = False,
	objective_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
	for name, value in (("steps", steps), ("batch_size", batch_size)):
		if isinstance(value, bool) or not isinstance(value, int) or value < 1:
			raise ValueError(f"{name} must be a positive integer")
	if max_steps is not None and (
		isinstance(max_steps, bool) or not isinstance(max_steps, int) or max_steps < 1
	):
		raise ValueError("max_steps must be a positive integer or None")
	if (
		isinstance(checkpoint_every, bool)
		or not isinstance(checkpoint_every, int)
		or checkpoint_every < 1
	):
		raise ValueError("checkpoint_every must be a positive integer")
	if isinstance(seed, bool) or not isinstance(seed, int):
		raise TypeError("seed must be an integer")
	for name, value in (
		("learning_rate", learning_rate),
		("gradient_clip_norm", gradient_clip_norm),
	):
		if (
			isinstance(value, bool)
			or not isinstance(value, (int, float))
			or not math.isfinite(value)
			or value <= 0
		):
			raise ValueError(f"{name} must be a positive finite number")

	dataset_dir = dataset_dir.resolve(strict=True)
	manifest = verify_prepared_dataset(dataset_dir)
	approval_snapshot = verify_prepared_approvals(manifest, purpose=purpose)
	approved_document_ids = _approval_documents(approval_snapshot, purpose)
	records = _read_stage_records(dataset_dir, manifest, data_file, approved_document_ids)
	base_checkpoint = base_checkpoint.resolve(strict=True)
	base_payload, base_sha256, model, tokenizer, base_stage = _validate_base_checkpoint(
		base_checkpoint, expected_base_stage,
	)
	_verify_tokenizer_handoff(manifest, base_payload, model, tokenizer)
	training_dataset = dataset_factory(records, tokenizer, model.config.context_length)
	if len(training_dataset) < 1:
		raise ValueError("Approved training dataset contains no usable examples")

	random.seed(seed)
	torch.manual_seed(seed)
	if torch.cuda.is_available():
		torch.cuda.manual_seed_all(seed)
	device = torch.device(device)
	model = model.to(device)
	reference = deepcopy(model).to(device).eval() if reference_model else None
	if reference is not None:
		for parameter in reference.parameters():
			parameter.requires_grad_(False)
	model.train(not reference_model)
	optimizer = torch.optim.AdamW(model.parameters(), lr=learning_rate)
	scaler = create_grad_scaler(enabled=False)

	stage_config = {
		"stage": stage,
		"purpose": purpose,
		"steps": steps,
		"batch_size": batch_size,
		"learning_rate": learning_rate,
		"gradient_clip_norm": gradient_clip_norm,
		"seed": seed,
		"checkpoint_every": checkpoint_every,
		**(objective_config or {}),
	}
	dataset_provenance = {
		"dataset_identity": manifest["dataset_identity"],
		"dataset_version": manifest["dataset_version"],
		"manifest_sha256": manifest["manifest_sha256"],
		"purpose": purpose,
		"approval_snapshot": approval_snapshot,
	}
	base_provenance = {
		"checkpoint_sha256": base_sha256,
		"checkpoint_identity": base_payload.get("identity"),
		"stage": base_stage,
	}
	identity = _canonical_digest({
		"stage": stage_config,
		"dataset": dataset_provenance,
		"base_checkpoint": base_provenance,
		"tokenizer_version": base_payload["tokenizer"]["version"],
	})
	run_manifest = {
		"stage": stage,
		"status": "running",
		"identity": identity,
		"dataset_version": manifest["dataset_version"],
		"dataset_identity": manifest["dataset_identity"],
		"dataset_manifest_sha256": manifest["manifest_sha256"],
		"training_approval_snapshot": approval_snapshot,
		"dataset_provenance": dataset_provenance,
		"base_checkpoint": base_provenance,
		"tokenizer": base_payload["tokenizer"]["metadata"],
		"config": stage_config,
		"completed_steps": 0,
	}

	output = output.resolve()
	checkpoint_path = output / "checkpoint.pt"
	manifest_path = output / "run_manifest.json"
	if resume:
		if not manifest_path.is_file():
			raise FileNotFoundError(f"Cannot resume; run manifest not found: {manifest_path}")
		previous_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
		if not isinstance(previous_manifest, dict) or previous_manifest.get("identity") != identity:
			raise ValueError("Stage configuration, dataset approval, tokenizer, or base checkpoint changed")
	elif output.exists() and any(output.iterdir()):
		raise FileExistsError(f"Refusing to overwrite non-empty stage output: {output}")
	output.mkdir(parents=True, exist_ok=True)
	_copy_tokenizer_assets(base_checkpoint, output, base_payload["tokenizer"])

	def save_stage_checkpoint(completed_step: int, last_loss: float | None) -> None:
		current_approval = verify_prepared_approvals(
			manifest, purpose=purpose, purpose_snapshot=approval_snapshot,
		)
		if current_approval != approval_snapshot:
			raise ValueError("Stage approval snapshot changed while training")
		run_manifest["completed_steps"] = completed_step
		run_manifest["status"] = "complete" if completed_step == steps else "running"
		if last_loss is not None:
			run_manifest["last_loss"] = last_loss
		save_checkpoint(
			checkpoint_path,
			model,
			optimizer,
			scaler,
			completed_step,
			identity,
			run_manifest,
			seed,
			training_state={
				"global_step": completed_step,
				"samples_seen": completed_step * batch_size,
			},
			dataset_version=manifest["dataset_version"],
			tokenizer=base_payload["tokenizer"],
			training_configuration=stage_config,
		)
		_write_json(manifest_path, run_manifest)

	start_step = 0
	if resume:
		restored = load_checkpoint(
			checkpoint_path,
			identity,
			model,
			optimizer,
			scaler,
			device,
			return_training_state=True,
		)
		start_step, training_state = restored
		if training_state.get("global_step") != start_step:
			raise ValueError("Resumable checkpoint has inconsistent stage-step state")
		saved_checkpoint = load_checkpoint_payload(checkpoint_path)
		saved_manifest = saved_checkpoint.get("run_manifest")
		protected_fields = (
			"stage",
			"identity",
			"dataset_version",
			"dataset_identity",
			"dataset_manifest_sha256",
			"training_approval_snapshot",
			"dataset_provenance",
			"base_checkpoint",
			"tokenizer",
			"config",
		)
		if not isinstance(saved_manifest, dict) or any(
			saved_manifest.get(field) != run_manifest[field]
			for field in protected_fields
		):
			raise ValueError("Signed checkpoint provenance does not match the current stage inputs")
		run_manifest["last_loss"] = saved_manifest.get("last_loss")
	else:
		save_stage_checkpoint(0, None)
	run_manifest["completed_steps"] = start_step
	run_manifest["status"] = "complete" if start_step >= steps else "running"

	run_budget = steps - start_step if max_steps is None else min(max_steps, steps - start_step)
	if run_budget < 0:
		raise ValueError("Stage checkpoint is beyond the configured total step count")
	target_step = start_step + run_budget
	for step_index in range(start_step, target_step):
		sample_indices = list(DeterministicWindowSampler(
			len(training_dataset),
			seed=seed,
			start_sample=step_index * batch_size,
			num_samples=batch_size,
		))
		batch = collate(
			[training_dataset[index] for index in sample_indices],
			device,
		)
		optimizer.zero_grad(set_to_none=True)
		loss = loss_function(model, reference, batch)
		if loss.ndim != 0 or not torch.isfinite(loss).item():
			raise FloatingPointError(f"Non-finite or non-scalar {stage} loss at step {step_index + 1}")
		loss.backward()
		if any(
			parameter.grad is not None and not torch.isfinite(parameter.grad).all().item()
			for parameter in model.parameters()
		):
			raise FloatingPointError(f"Non-finite {stage} gradient at step {step_index + 1}")
		gradient_norm = torch.nn.utils.clip_grad_norm_(
			model.parameters(), gradient_clip_norm,
		)
		if not torch.isfinite(gradient_norm).item():
			raise FloatingPointError(f"Non-finite {stage} gradient norm at step {step_index + 1}")
		optimizer.step()

		completed_step = step_index + 1
		if (
			completed_step % checkpoint_every == 0
			or completed_step == steps
			or completed_step == target_step
		):
			save_stage_checkpoint(completed_step, float(loss.detach().item()))
	return run_manifest


def collate_token_pairs(
	examples: Sequence[tuple[torch.Tensor, torch.Tensor]],
	device: torch.device,
) -> tuple[torch.Tensor, torch.Tensor]:
	if not examples:
		raise ValueError("Cannot collate an empty training batch")
	max_length = max(len(inputs) for inputs, _ in examples)
	inputs = torch.zeros((len(examples), max_length), dtype=torch.long)
	labels = torch.full((len(examples), max_length), -100, dtype=torch.long)
	for index, (input_ids, target_ids) in enumerate(examples):
		if input_ids.ndim != 1 or target_ids.ndim != 1 or len(input_ids) != len(target_ids):
			raise ValueError("Training sample inputs and labels must be matching token vectors")
		inputs[index, :len(input_ids)] = input_ids
		labels[index, :len(target_ids)] = target_ids
	return inputs.to(device), labels.to(device)
