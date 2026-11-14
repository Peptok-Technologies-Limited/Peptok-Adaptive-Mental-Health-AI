import base64
import hashlib
import json
import random

import pytest

torch = pytest.importorskip("torch")

from pamha_core.configs import ModelConfig
from pamha_core.inference import generate
from pamha_core.model import PAMHACore
from pamha_core.tokenizer import ByteTokenizer
from pamha_core.training.checkpoint import (
	CheckpointManager,
	load_checkpoint,
	load_checkpoint_payload,
	load_model_for_inference,
	save_checkpoint,
	verify_checkpoint,
)
from pamha_core.training.precision import create_grad_scaler


def _sha256(path):
	return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_optimizer(model):
	return torch.optim.AdamW(model.parameters(), lr=1e-3)


def test_checkpoint_restores_state_and_rejects_identity_mismatch(tmp_path):
	config = ModelConfig(vocab_size=32, context_length=4, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	optimizer = _make_optimizer(model)
	scaler = create_grad_scaler(enabled=False)
	inputs = torch.randint(0, config.vocab_size, (1, config.context_length))
	_, loss = model(inputs, inputs)
	loss.backward()
	optimizer.step()
	path = tmp_path / "checkpoint.pt"
	save_checkpoint(
		path, model, optimizer, scaler, 5, "identity-a", {"sources": []}, 42,
		training_state={"tokens_processed": 64, "elapsed_seconds": 1.5})
	expected_python_random = random.random()
	expected_torch_random = torch.rand(3)
	with pytest.raises(ValueError, match="identity"):
		load_checkpoint(path, "identity-b", model, optimizer, scaler, torch.device("cpu"))
	assert load_checkpoint(path, "identity-a", model, optimizer, scaler, torch.device("cpu")) == 5
	step, state = load_checkpoint(
		path, "identity-a", model, optimizer, scaler, torch.device("cpu"),
		return_training_state=True)
	assert step == 5
	assert state == {"tokens_processed": 64, "elapsed_seconds": 1.5}
	assert random.random() == expected_python_random
	assert torch.equal(torch.rand(3), expected_torch_random)
	assert optimizer.state
	assert verify_checkpoint(path) == _sha256(path)
	checkpoint = load_checkpoint_payload(path)
	assert checkpoint["format_version"] == 3
	assert checkpoint["tokens_processed"] == 64
	assert checkpoint["training_state"]["tokens_processed"] == 64


def test_checkpoint_rejects_corruption_and_incompatible_architecture(tmp_path):
	config = ModelConfig(vocab_size=32, context_length=4, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	optimizer = _make_optimizer(model)
	scaler = create_grad_scaler(enabled=False)
	path = tmp_path / "checkpoint.pt"
	save_checkpoint(path, model, optimizer, scaler, 1, "identity", {}, 7)
	incompatible = PAMHACore(
		ModelConfig(vocab_size=32, context_length=5, width=8, layers=1, heads=2)
	)
	with pytest.raises(ValueError, match="architecture"):
		load_checkpoint(
			path, "identity", incompatible, _make_optimizer(incompatible), scaler, torch.device("cpu")
		)
	path.write_bytes(path.read_bytes() + b"corruption")
	with pytest.raises(ValueError, match="SHA-256 mismatch"):
		load_checkpoint(path, "identity", model, optimizer, scaler, torch.device("cpu"))


def test_checkpoint_signature_detects_rewritten_checksum_sidecar(tmp_path):
	config = ModelConfig(vocab_size=32, context_length=4, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	path = tmp_path / "signed-checkpoint.pt"
	save_checkpoint(path, model, _make_optimizer(model), create_grad_scaler(enabled=False), 1, "id", {}, 7)
	path.write_bytes(path.read_bytes() + b"attacker-rewrite")
	path.with_name(path.name + ".sha256").write_text(
		f"{_sha256(path)}  {path.name}\n", encoding="ascii",
	)
	with pytest.raises(ValueError, match="authentication signature mismatch"):
		load_checkpoint_payload(path)


def test_checkpoint_save_requires_external_signing_key(tmp_path, monkeypatch):
	config = ModelConfig(vocab_size=32, context_length=4, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	path = tmp_path / "unsigned-checkpoint.pt"
	monkeypatch.delenv("PAMHA_CHECKPOINT_SIGNING_KEY")
	with pytest.raises(ValueError, match="external secret store"):
		save_checkpoint(path, model, _make_optimizer(model), create_grad_scaler(enabled=False), 1, "id", {}, 7)
	assert not path.exists()


@pytest.mark.parametrize(
	("key_id", "encoded_key", "message"),
	[
		("invalid key id", base64.urlsafe_b64encode(b"k" * 32).decode("ascii"), "identifier"),
		(
			"synthetic-tests-v1",
			base64.urlsafe_b64encode(b"k" * 31).decode("ascii"),
			"exactly 32 bytes",
		),
	],
)
def test_checkpoint_save_rejects_invalid_signing_configuration(
	tmp_path, monkeypatch, key_id, encoded_key, message,
):
	config = ModelConfig(vocab_size=32, context_length=4, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	path = tmp_path / "invalid-signing-config.pt"
	monkeypatch.setenv("PAMHA_CHECKPOINT_SIGNING_KEY_ID", key_id)
	monkeypatch.setenv("PAMHA_CHECKPOINT_SIGNING_KEY", encoded_key)

	with pytest.raises(ValueError, match=message):
		save_checkpoint(path, model, _make_optimizer(model), create_grad_scaler(enabled=False), 1, "id", {}, 7)
	assert not path.exists()


def test_checkpoint_verification_requires_the_configured_signing_key_id(tmp_path, monkeypatch):
	config = ModelConfig(vocab_size=32, context_length=4, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	path = tmp_path / "checkpoint.pt"
	save_checkpoint(path, model, _make_optimizer(model), create_grad_scaler(enabled=False), 1, "id", {}, 7)

	monkeypatch.setenv("PAMHA_CHECKPOINT_SIGNING_KEY_ID", "rotated-key")
	with pytest.raises(ValueError, match="key ID does not match"):
		load_checkpoint_payload(path)


def test_v3_checkpoint_requires_signature_and_v2_requires_checksum(tmp_path):
	config = ModelConfig(vocab_size=32, context_length=4, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	path = tmp_path / "checkpoint.pt"
	save_checkpoint(path, model, _make_optimizer(model), create_grad_scaler(enabled=False), 1, "id", {}, 7)
	path.with_name(path.name + ".sig").unlink()
	with pytest.raises(ValueError, match="authentication signature"):
		load_checkpoint_payload(path)

	legacy_path = tmp_path / "legacy-v2.pt"
	torch.save({
		"format_version": 2,
		"software_versions": {"pytorch": str(torch.__version__)},
	}, legacy_path)
	with pytest.raises(ValueError, match="integrity sidecar"):
		load_checkpoint_payload(legacy_path)


def test_checkpoint_manager_tracks_roles_without_duplicate_final_file(tmp_path):
	config = ModelConfig(vocab_size=32, context_length=4, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	optimizer = _make_optimizer(model)
	scaler = create_grad_scaler(enabled=False)
	latest = tmp_path / "checkpoint.pt"
	save_checkpoint(latest, model, optimizer, scaler, 3, "identity", {}, 7)
	manager = CheckpointManager(tmp_path)
	manager.save(latest, step=3, validation_loss=1.5, periodic=True, final=True)

	assert manager.resolve("latest") == latest.resolve()
	best_path = manager.resolve("best")
	assert best_path.name == "checkpoint-best.pt"
	assert manager.resolve("final") == latest.resolve()
	periodic_path = manager.resolve("periodic", step=3)
	assert periodic_path.samefile(latest)
	assert best_path.samefile(latest)
	index = json.loads((tmp_path / "checkpoint_index.json").read_text(encoding="utf-8"))
	assert [entry["step"] for entry in index["periodic"]] == [3]
	assert index["final"]["path"] == "checkpoint.pt"
	original_periodic_hash = verify_checkpoint(periodic_path)

	save_checkpoint(latest, model, optimizer, scaler, 4, "identity", {}, 7)
	manager.save(latest, step=4, validation_loss=2.0, periodic=True, final=True)
	assert not periodic_path.samefile(latest)
	assert verify_checkpoint(periodic_path) == original_periodic_hash
	assert manager.resolve("best") == best_path


def test_checkpoint_manager_retains_only_configured_periodic_snapshots(tmp_path):
	config = ModelConfig(vocab_size=16, context_length=4, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	optimizer = _make_optimizer(model)
	scaler = create_grad_scaler(enabled=False)
	path = tmp_path / "checkpoint.pt"
	manager = CheckpointManager(tmp_path)
	for step in range(1, 5):
		save_checkpoint(path, model, optimizer, scaler, step, "identity", {}, 7)
		manager.save(path, step=step, periodic=True, max_periodic_checkpoints=2)

	assert [entry["step"] for entry in manager.index["periodic"]] == [3, 4]
	assert manager.resolve("periodic", step=3).is_file()
	with pytest.raises(FileNotFoundError):
		manager.resolve("periodic", step=2)
	assert not (tmp_path / "periodic" / "checkpoint-step-00000002.pt").exists()


@pytest.mark.parametrize(
	("damage", "expected_step"),
	[("missing", 2), ("corrupt", 1)],
)
def test_checkpoint_manager_recovers_latest_from_signed_periodic_snapshot(
	tmp_path, damage, expected_step,
):
	config = ModelConfig(vocab_size=16, context_length=4, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	optimizer = _make_optimizer(model)
	scaler = create_grad_scaler(enabled=False)
	latest = tmp_path / "checkpoint.pt"
	manager = CheckpointManager(tmp_path)
	for step in (1, 2):
		save_checkpoint(latest, model, optimizer, scaler, step, "identity", {}, 7)
		manager.save(latest, step=step, periodic=True)

	if damage == "missing":
		latest.unlink()
		latest.with_name(latest.name + ".sha256").unlink()
		latest.with_name(latest.name + ".sig").unlink()
	else:
		latest.write_bytes(latest.read_bytes() + b"corruption")

	recovered_path, recovered_from = manager.recover_latest("identity")

	assert recovered_path == latest.resolve()
	assert recovered_from == (
		tmp_path / "periodic" / f"checkpoint-step-{expected_step:08d}.pt"
	).resolve()
	assert load_checkpoint_payload(recovered_path)["step"] == expected_step
	assert verify_checkpoint(recovered_path) == manager.index["latest"]["sha256"]
	assert manager.resolve("latest") == latest.resolve()


def test_checkpoint_manager_indexes_signed_latest_when_index_is_missing(tmp_path):
	config = ModelConfig(vocab_size=16, context_length=4, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	latest = tmp_path / "checkpoint.pt"
	save_checkpoint(latest, model, _make_optimizer(model), create_grad_scaler(enabled=False), 3, "id", {}, 7)
	manager = CheckpointManager(tmp_path)

	recovered_path, recovered_from = manager.recover_latest("id")

	assert recovered_path == latest.resolve()
	assert recovered_from is None
	assert manager.resolve("latest") == latest.resolve()


def test_inference_reconstructs_fresh_model_and_checks_tokenizer_files(tmp_path):
	config = ModelConfig(vocab_size=259, context_length=8, width=16, layers=1, heads=2)
	original_model = PAMHACore(config)
	expected_state = {
		name: tensor.detach().clone() for name, tensor in original_model.state_dict().items()
	}
	optimizer = _make_optimizer(original_model)
	scaler = create_grad_scaler(enabled=False)
	tokenizer = ByteTokenizer()
	tokenizer.save(tmp_path)
	tokenizer_files = {"tokenizer.json": _sha256(tmp_path / "tokenizer.json")}
	tokenizer_info = {
		"version": hashlib.sha256(
			json.dumps(tokenizer_files, sort_keys=True, separators=(",", ":")).encode("utf-8")
		).hexdigest(),
		"location": ".",
		"metadata": tokenizer.metadata(),
		"files": tokenizer_files,
	}
	save_checkpoint(
		tmp_path / "checkpoint.pt",
		original_model,
		optimizer,
		scaler,
		4,
		"identity",
		{
			"dataset_version": "synthetic-v1",
			"tokenizer": tokenizer.metadata(),
		},
		7,
		dataset_version="synthetic-v1",
		tokenizer=tokenizer_info,
	)
	CheckpointManager(tmp_path).save(
		tmp_path / "checkpoint.pt", step=4, validation_loss=1.0, periodic=True, final=True
	)
	del original_model

	reconstructed_model, loaded_tokenizer = load_model_for_inference(
		tmp_path, "cpu", checkpoint_role="best"
	)

	assert reconstructed_model.config == config
	assert loaded_tokenizer.metadata() == tokenizer.metadata()
	for name, tensor in reconstructed_model.state_dict().items():
		assert torch.equal(tensor, expected_state[name])
	assert generate(
		tmp_path,
		"hello",
		max_new_tokens=1,
		temperature=1.0,
		device=torch.device("cpu"),
	).startswith("hello")
	(tmp_path / "tokenizer.json").write_text("{}", encoding="utf-8")
	with pytest.raises(ValueError, match="tokenizer asset checksum mismatch"):
		load_model_for_inference(tmp_path, "cpu")