import base64
import hashlib
import json

import pytest

torch = pytest.importorskip("torch")

from pamha_core.alignment import (
	PreferenceDataset,
	preference_alignment_loss,
	train_preference_alignment,
)
from pamha_core.configs import ModelConfig
from pamha_core.model import PAMHACore
from pamha_core.training import stages
from pamha_core.training.checkpoint import (
	load_checkpoint_payload,
	save_checkpoint,
	verify_checkpoint,
)
from pamha_core.training.domain_adaptation import (
	causal_lm_loss,
	train_domain_adaptation,
)
from pamha_core.training.fine_tuning import (
	SupervisedFineTuningDataset,
	masked_sft_loss,
	train_supervised_finetuning,
)
from pamha_core.training.precision import create_grad_scaler


class FixtureTokenizer:
	def __init__(self, metadata):
		self._metadata = metadata

	def encode(self, text, add_bos=True, add_eos=True):
		tokens = [3 + ord(character) % 10 for character in text]
		if add_bos:
			tokens.insert(0, 1)
		if add_eos:
			tokens.append(2)
		return tokens

	def metadata(self):
		return self._metadata


def _sha256(data):
	return hashlib.sha256(data).hexdigest()


def _setup_training_fixture(tmp_path, monkeypatch):
	monkeypatch.setenv(
		"PAMHA_CHECKPOINT_SIGNING_KEY",
		base64.urlsafe_b64encode(b"k" * 32).decode("ascii"),
	)
	monkeypatch.setenv("PAMHA_CHECKPOINT_SIGNING_KEY_ID", "stage-test-key")
	base_dir = tmp_path / "foundation"
	base_dir.mkdir()
	tokenizer_metadata = {"tokenizer_version": "toy-v1", "vocab_size": 16}
	tokenizer_files = {
		"tokenizer.json": json.dumps(tokenizer_metadata).encode("utf-8"),
		"tokenizer.model": b"synthetic-tokenizer-weights",
	}
	for name, content in tokenizer_files.items():
		(base_dir / name).write_bytes(content)
	tokenizer_payload = {
		"version": "toy-v1",
		"location": ".",
		"metadata": tokenizer_metadata,
		"files": {name: _sha256(content) for name, content in tokenizer_files.items()},
	}
	config = ModelConfig(
		vocab_size=16, context_length=32, width=8, layers=1, heads=2, dropout=0,
	)
	model = PAMHACore(config)
	optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3)
	base_run = {
		"stage": "foundation_model_pretraining",
		"dataset_version": "foundation-v1",
		"training_approval_snapshot": {
			"purpose": "foundation_model_pretraining",
			"documents": {"foundation-doc": {}},
		},
		"tokenizer": tokenizer_metadata,
		"config": {"stage": "foundation_model_pretraining"},
	}
	base_checkpoint = base_dir / "checkpoint.pt"
	save_checkpoint(
		base_checkpoint,
		model,
		optimizer,
		create_grad_scaler(enabled=False),
		0,
		"foundation-test-identity",
		base_run,
		13,
		dataset_version="foundation-v1",
		tokenizer=tokenizer_payload,
		training_configuration=base_run["config"],
	)

	dataset_dir = tmp_path / "approved-dataset"
	(dataset_dir / "tokenizer").mkdir(parents=True)
	file_hashes = {}
	for name, content in tokenizer_files.items():
		(dataset_dir / "tokenizer" / name).write_bytes(content)
		file_hashes[f"tokenizer/{name}"] = _sha256(content)
	rows = {
		"train.jsonl": [
			{
				"source_document_id": "doc-1",
				"split_group_id": "group-1",
				"assigned_split": "train",
				"text": "Synthetic approved domain adaptation example for training.",
			},
			{
				"source_document_id": "doc-1",
				"split_group_id": "group-1",
				"assigned_split": "train",
				"text": "Another synthetic approved domain example for training.",
			},
		],
		"supervised_finetuning_train.jsonl": [
			{
				"source_document_id": "doc-1",
				"split_group_id": "group-1",
				"assigned_split": "train",
				"prompt": "Question:",
				"response": "A helpful answer.",
			},
		],
		"preference_alignment_train.jsonl": [
			{
				"source_document_id": "doc-1",
				"split_group_id": "group-1",
				"assigned_split": "train",
				"prompt": "Question:",
				"chosen": "A useful answer.",
				"rejected": "An unrelated answer.",
			},
		],
	}
	for name, records in rows.items():
		content = "".join(json.dumps(record) + "\n" for record in records).encode("utf-8")
		(dataset_dir / name).write_bytes(content)
		file_hashes[name] = _sha256(content)
	manifest = {
		"dataset_identity": "d" * 64,
		"dataset_version": "approved-stage-v1",
		"manifest_sha256": "e" * 64,
		"tokenizer": tokenizer_metadata,
		"file_sha256": file_hashes,
		"documents": [
			{
				"source_document_id": "doc-1",
				"document_id": "doc-1:item",
				"split_group_id": "group-1",
				"status": "accepted",
			},
		],
		"split_group_assignments": {"group-1": "train"},
	}
	monkeypatch.setattr(stages, "verify_prepared_dataset", lambda _path: manifest)
	monkeypatch.setattr(
		stages,
		"verify_prepared_approvals",
		lambda _manifest, purpose, purpose_snapshot=None: (
			purpose_snapshot
			if purpose_snapshot is not None
			else {"purpose": purpose, "documents": {"doc-1": {}}}
		),
	)
	monkeypatch.setattr(
		stages, "load_tokenizer", lambda _path: FixtureTokenizer(tokenizer_metadata),
	)
	return base_checkpoint, dataset_dir, manifest


def test_sft_objective_masks_prompt_positions_and_trains_completion():
	tokenizer = FixtureTokenizer({"tokenizer_version": "toy-v1", "vocab_size": 16})
	dataset = SupervisedFineTuningDataset(
		[{"prompt": "Q:", "response": "Answer."}], tokenizer, context_length=12,
	)
	inputs, labels = dataset[0]
	prompt_length = len(tokenizer.encode("Q:", add_bos=True, add_eos=False))
	assert torch.all(labels[:prompt_length - 1] == -100)
	assert torch.all(labels[prompt_length - 1:] != -100)

	logits = torch.randn(1, len(labels), 16, requires_grad=True)
	loss = masked_sft_loss(logits, labels.unsqueeze(0))
	loss.backward()
	assert torch.count_nonzero(logits.grad[0, :prompt_length - 1]) == 0
	assert torch.count_nonzero(logits.grad[0, prompt_length - 1:]) > 0
	assert inputs.shape == labels.shape


def test_preference_dataset_and_dpo_objective_are_trainable():
	tokenizer = FixtureTokenizer({"tokenizer_version": "toy-v1", "vocab_size": 16})
	dataset = PreferenceDataset(
		[{"prompt": "Q:", "chosen": "Good.", "rejected": "Bad."}],
		tokenizer,
		context_length=12,
	)
	chosen_inputs, chosen_labels, rejected_inputs, rejected_labels = dataset[0]
	assert chosen_inputs.shape == chosen_labels.shape
	assert rejected_inputs.shape == rejected_labels.shape
	assert torch.any(chosen_labels == -100)
	assert torch.any(chosen_labels != -100)

	policy_chosen = torch.tensor([-1.0], requires_grad=True)
	loss = preference_alignment_loss(
		policy_chosen,
		torch.tensor([-3.0]),
		torch.tensor([-2.0]),
		torch.tensor([-2.0]),
		beta=0.1,
	)
	loss.backward()
	assert torch.isfinite(loss)
	assert policy_chosen.grad is not None
	with pytest.raises(ValueError, match="matching shapes"):
		preference_alignment_loss(
			torch.ones(1), torch.ones(2), torch.ones(1), torch.ones(1),
		)


def test_stage_chain_records_provenance_and_resume_is_deterministic(tmp_path, monkeypatch):
	base, dataset, _manifest = _setup_training_fixture(tmp_path, monkeypatch)
	full_output = tmp_path / "dapt-full"
	resumed_output = tmp_path / "dapt-resumed"
	full_run = train_domain_adaptation(
		dataset, base, full_output, steps=2, batch_size=1, seed=7,
	)
	train_domain_adaptation(
		dataset, base, resumed_output, steps=2, batch_size=1, seed=7, max_steps=1,
	)
	resumed_run = train_domain_adaptation(
		dataset, base, resumed_output, steps=2, batch_size=1, seed=7,
		resume=True,
	)
	assert resumed_run["completed_steps"] == 2
	completed_again = train_domain_adaptation(
		dataset, base, resumed_output, steps=2, batch_size=1, seed=7,
		resume=True,
	)
	assert completed_again["status"] == "complete"
	full_checkpoint = load_checkpoint_payload(full_output / "checkpoint.pt")
	resumed_checkpoint = load_checkpoint_payload(resumed_output / "checkpoint.pt")
	for name, tensor in full_checkpoint["model"].items():
		assert torch.equal(tensor, resumed_checkpoint["model"][name]), name
	assert full_run["base_checkpoint"]["checkpoint_sha256"] == verify_checkpoint(base)

	sft_output = tmp_path / "sft"
	sft_run = train_supervised_finetuning(
		dataset, resumed_output / "checkpoint.pt", sft_output, steps=1, seed=9,
	)
	align_output = tmp_path / "alignment"
	align_run = train_preference_alignment(
		dataset, sft_output / "checkpoint.pt", align_output, steps=1, seed=11,
	)
	assert sft_run["base_checkpoint"]["checkpoint_sha256"] == verify_checkpoint(
		resumed_output / "checkpoint.pt",
	)
	assert align_run["base_checkpoint"]["checkpoint_sha256"] == verify_checkpoint(
		sft_output / "checkpoint.pt",
	)
	assert align_run["dataset_provenance"]["approval_snapshot"]["purpose"] == (
		"preference_alignment"
	)
	assert align_run["status"] == "complete"


@pytest.mark.parametrize(
	("approval", "message"),
	[
		(None, "no valid approval snapshot"),
		({"purpose": "domain_adaptive_pretraining", "documents": {"other-doc": {}}},
		 "not approved for training"),
	],
)
def test_stage_rejects_unapproved_or_mismatched_training_data(
	tmp_path, monkeypatch, approval, message,
):
	base, dataset, _manifest = _setup_training_fixture(tmp_path, monkeypatch)
	monkeypatch.setattr(
		stages, "verify_prepared_approvals",
		lambda *_args, **_kwargs: approval,
	)
	with pytest.raises(ValueError, match=message):
		train_domain_adaptation(
			dataset, base, tmp_path / "rejected", steps=1, seed=3,
		)


def test_training_rejects_records_outside_signed_train_split(tmp_path, monkeypatch):
	base, dataset, manifest = _setup_training_fixture(tmp_path, monkeypatch)
	path = dataset / "train.jsonl"
	records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
	records[0]["assigned_split"] = "validation"
	content = "".join(json.dumps(record) + "\n" for record in records).encode("utf-8")
	path.write_bytes(content)
	manifest["file_sha256"]["train.jsonl"] = _sha256(content)
	with pytest.raises(ValueError, match="not in the signed training split"):
		train_domain_adaptation(
			dataset, base, tmp_path / "wrong-split", steps=1, seed=3,
		)


def test_causal_language_model_objective_produces_finite_loss():
	logits = torch.randn(2, 4, 16, requires_grad=True)
	targets = torch.randint(0, 16, (2, 4))
	loss = causal_lm_loss(logits, targets)
	loss.backward()
	assert torch.isfinite(loss)
	assert logits.grad is not None
