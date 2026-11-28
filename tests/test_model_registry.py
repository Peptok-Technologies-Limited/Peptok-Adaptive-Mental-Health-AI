import hashlib
import json
from pathlib import Path

import pytest
import torch

from pamha_core.configs import ModelConfig
from pamha_core.inference import (
	ModelLoader,
	ModelManager,
	ModelRegistry,
	export_training_checkpoint,
)
from pamha_core.inference.manifest import validate_manifest
from pamha_core.model import PAMHACore
from pamha_core.tokenizer import ByteTokenizer
from pamha_core.training.checkpoint import capture_rng_state, save_checkpoint
from pamha_core.training.precision import create_grad_scaler


def _sha256(path: Path) -> str:
	return hashlib.sha256(path.read_bytes()).hexdigest()


def _artifacts(root: Path, version: str = "1.0.0") -> tuple[ModelRegistry, dict]:
	registry = ModelRegistry(root)
	artifact_dir = root / "artifacts" / "pamha-core" / version
	tokenizer_dir = artifact_dir / "tokenizer"
	tokenizer_dir.mkdir(parents=True)
	tokenizer = ByteTokenizer()
	tokenizer.save(tokenizer_dir)
	config = ModelConfig(
		vocab_size=tokenizer.vocab_size, context_length=8, width=16,
		layers=1, heads=2, dropout=0,
	)
	model = PAMHACore(config)
	checkpoint_path = artifact_dir / "model-state.pt"
	torch.save(model.state_dict(), checkpoint_path)
	relative = artifact_dir.relative_to(root).as_posix()
	manifest = {
		"schema_version": 1,
		"model_id": "pamha-core",
		"model_name": "PAMHA-Core test fixture",
		"model_family": "language-model",
		"model_version": version,
		"architecture": "pamha_core.decoder_transformer",
		"architecture_version": 1,
		"model_config": config.__dict__,
		"tokenizer_id": "test-byte-tokenizer",
		"tokenizer_version": "1",
		"vocabulary_size": tokenizer.vocab_size,
		"context_length": config.context_length,
		"checkpoint_path": f"{relative}/model-state.pt",
		"checkpoint_format": "pytorch_state_dict_v1",
		"checkpoint_checksum": _sha256(checkpoint_path),
		"tokenizer": {
			"type": "byte",
			"path": f"{relative}/tokenizer",
			"files": {"tokenizer.json": _sha256(tokenizer_dir / "tokenizer.json")},
			"special_tokens": {
				"pad_id": tokenizer.pad_id,
				"bos_id": tokenizer.bos_id,
				"eos_id": tokenizer.eos_id,
				"unk_id": tokenizer.unk_id,
			},
		},
		"supported_devices": ["cpu"],
		"supported_precisions": ["fp32"],
		"validation_status": "pending",
		"deployment_status": "registered",
		"description": "Synthetic infrastructure test weights only.",
		"limitations": ["Not a trained or clinically validated model."],
	}
	return registry, manifest


def _manager(registry: ModelRegistry) -> ModelManager:
	return ModelManager(registry, ModelLoader(registry), _ApprovedTestReleaseVerifier())


class _ApprovedTestReleaseVerifier:
	def verify_release(self, manifest):
		return (
			manifest["model_id"] == "pamha-core"
			and bool(manifest["checkpoint_checksum"])
		)


def test_manifest_schema_and_registry_register_list_duplicate(tmp_path):
	registry, manifest = _artifacts(tmp_path)
	validate_manifest(manifest)
	schema_path = (
		Path(__file__).parents[1] / "src" / "pamha_core" / "inference"
		/ "schemas" / "model-manifest.schema.json"
	)
	schema = json.loads(schema_path.read_text(encoding="utf-8"))
	assert schema["properties"]["schema_version"]["const"] == 1

	registered = registry.register(manifest)
	assert registered["deployment_status"] == "registered"
	assert registered["validation_status"] == "pending"
	assert registry.get("pamha-core", "1.0.0")["model_name"] == "PAMHA-Core test fixture"
	assert [item["model_version"] for item in registry.versions("pamha-core")] == ["1.0.0"]
	with pytest.raises(ValueError, match="already registered"):
		registry.register(manifest)
	assert len(registry.discover_checkpoints()) == 1
	alias = {**manifest, "model_id": "another-model"}
	with pytest.raises(ValueError, match="already associated"):
		registry.register(alias)


@pytest.mark.parametrize(
	("mutation", "message"),
	[
		(lambda item: item.pop("checkpoint_checksum"), "checkpoint_checksum"),
		(lambda item: item.update(schema_version=2), "schema_version"),
		(lambda item: item.update(vocabulary_size="259"), "vocabulary_size"),
		(lambda item: item.update(model_id="../unsafe"), "model_id"),
		(lambda item: item.update(checkpoint_path="../outside.pt"), "storage root"),
	],
)
def test_manifest_rejects_invalid_fields_and_unsafe_paths(tmp_path, mutation, message):
	registry, manifest = _artifacts(tmp_path)
	mutation(manifest)
	if message == "storage root":
		with pytest.raises(ValueError, match=message):
			registry.register(manifest)
	else:
		with pytest.raises(ValueError, match=message):
			validate_manifest(manifest)


def test_registry_validation_safe_load_and_cpu_unload(tmp_path):
	registry, manifest = _artifacts(tmp_path)
	registry.register(manifest)
	manager = _manager(registry)

	with pytest.raises(ValueError, match="pass validation"):
		manager.activate("pamha-core", "1.0.0", cause="test activation")
	report = manager.validate("pamha-core", "1.0.0")
	assert report["valid"] is True
	assert registry.get("pamha-core", "1.0.0")["parameter_count"] == report["parameter_count"]
	loaded = manager.load("pamha-core", "1.0.0")
	assert loaded.device.type == "cpu"
	assert loaded.model.training is False
	with torch.inference_mode():
		logits, _ = loaded.model(torch.ones((1, 3), dtype=torch.long))
	assert logits.shape == (1, 3, 259)
	assert registry.get("pamha-core", "1.0.0")["deployment_status"] == "available"
	manager.unload("pamha-core", "1.0.0", cause="test cleanup")
	assert ("pamha-core", "1.0.0") not in manager._loaded
	assert registry.get("pamha-core", "1.0.0")["deployment_status"] == "available"


def test_activation_requires_independent_release_approval(tmp_path):
	registry, manifest = _artifacts(tmp_path)
	registry.register(manifest)
	manager = ModelManager(registry, ModelLoader(registry))
	manager.validate("pamha-core", "1.0.0")

	with pytest.raises(RuntimeError, match="release verifier"):
		manager.activate("pamha-core", "1.0.0", cause="test activation")
	assert registry.active_version("pamha-core") is None

	class DeniedReleaseVerifier:
		def verify_release(self, release_manifest):
			assert release_manifest["checkpoint_checksum"] == manifest["checkpoint_checksum"]
			return False

	denied_manager = ModelManager(
		registry, ModelLoader(registry), DeniedReleaseVerifier(),
	)
	with pytest.raises(PermissionError, match="independent release approval"):
		denied_manager.activate("pamha-core", "1.0.0", cause="test activation")
	assert registry.active_version("pamha-core") is None

	class UnavailableReleaseVerifier:
		def verify_release(self, release_manifest):
			raise OSError("approval service unavailable")

	unavailable_manager = ModelManager(
		registry, ModelLoader(registry), UnavailableReleaseVerifier(),
	)
	with pytest.raises(RuntimeError, match="approval could not be verified"):
		unavailable_manager.activate("pamha-core", "1.0.0", cause="test activation")
	assert registry.active_version("pamha-core") is None


def test_active_model_requires_release_verification_after_restart(tmp_path):
	registry, manifest = _artifacts(tmp_path)
	registry.register(manifest)
	manager = _manager(registry)
	manager.validate("pamha-core", "1.0.0")
	manager.activate("pamha-core", "1.0.0", cause="synthetic test release")

	restarted_manager = ModelManager(registry, ModelLoader(registry))
	with pytest.raises(RuntimeError, match="release verifier"):
		restarted_manager.active("pamha-core")


def test_tokenizer_special_token_and_checksum_mismatch_are_rejected(tmp_path):
	registry, manifest = _artifacts(tmp_path)
	manifest["tokenizer"]["special_tokens"]["eos_id"] = 3
	registry.register(manifest)
	manager = _manager(registry)
	with pytest.raises(ValueError, match="special-token"):
		manager.validate("pamha-core", "1.0.0")
	assert registry.get("pamha-core", "1.0.0")["deployment_status"] == "failed_validation"


def test_model_config_vocabulary_mismatch_is_rejected(tmp_path):
	registry, manifest = _artifacts(tmp_path)
	manifest["vocabulary_size"] = 258
	registry.register(manifest)
	with pytest.raises(ValueError, match="configuration vocabulary size"):
		_manager(registry).validate("pamha-core", "1.0.0")


def test_checkpoint_checksum_and_tensor_shape_mismatch_are_rejected(tmp_path):
	registry, manifest = _artifacts(tmp_path)
	registry.register(manifest)
	checkpoint = registry.resolve_path(manifest["checkpoint_path"])
	state = torch.load(checkpoint, map_location="cpu", weights_only=True)
	state["token_embedding.weight"] = torch.zeros((2, 2))
	torch.save(state, checkpoint)
	manager = _manager(registry)
	with pytest.raises(ValueError, match="SHA-256"):
		manager.validate("pamha-core", "1.0.0")
	assert registry.get("pamha-core", "1.0.0")["deployment_status"] == "failed_validation"

	registry2, manifest2 = _artifacts(tmp_path / "second")
	checkpoint2 = registry2.resolve_path(manifest2["checkpoint_path"])
	state2 = torch.load(checkpoint2, map_location="cpu", weights_only=True)
	state2["token_embedding.weight"] = torch.zeros((2, 2))
	torch.save(state2, checkpoint2)
	manifest2["checkpoint_checksum"] = _sha256(checkpoint2)
	registry2.register(manifest2)
	with pytest.raises(ValueError, match="tensor shape mismatch"):
		_manager(registry2).validate("pamha-core", "1.0.0")


def test_activation_upgrade_rollback_and_failed_upgrade_preserve_active(tmp_path):
	registry, first = _artifacts(tmp_path, "1.0.0")
	registry.register(first)
	_, second = _artifacts(tmp_path, "2.0.0")
	registry.register(second)
	manager = _manager(registry)
	manager.validate("pamha-core", "1.0.0")
	manager.validate("pamha-core", "2.0.0")
	manager.activate("pamha-core", "1.0.0", cause="initial release")
	manager.activate("pamha-core", "2.0.0", cause="upgrade")
	assert registry.active_version("pamha-core") == "2.0.0"
	assert registry.get("pamha-core", "1.0.0")["deployment_status"] == "available"
	manager.rollback("pamha-core", "1.0.0", cause="regression")
	assert registry.active_version("pamha-core") == "1.0.0"

	failed_root = tmp_path / "failure-case"
	failed_registry, old = _artifacts(failed_root, "1.0.0")
	failed_registry.register(old)
	_, candidate = _artifacts(failed_root, "2.0.0")
	failed_registry.register(candidate)
	failed_manager = _manager(failed_registry)
	failed_manager.validate("pamha-core", "1.0.0")
	failed_manager.validate("pamha-core", "2.0.0")
	failed_manager.activate("pamha-core", "1.0.0", cause="stable")
	candidate_checkpoint = failed_registry.resolve_path(candidate["checkpoint_path"])
	candidate_checkpoint.write_bytes(b"corrupted after validation")
	with pytest.raises(ValueError, match="SHA-256"):
		failed_manager.activate("pamha-core", "2.0.0", cause="bad upgrade")
	assert failed_registry.active_version("pamha-core") == "1.0.0"
	assert failed_registry.get("pamha-core", "2.0.0")["deployment_status"] == "loading_failed"


def test_inflight_lease_blocks_unload_and_lifecycle_records_causes(tmp_path):
	registry, manifest = _artifacts(tmp_path)
	registry.register(manifest)
	manager = _manager(registry)
	manager.validate("pamha-core", "1.0.0")
	manager.activate("pamha-core", "1.0.0", cause="test activate")
	with manager.lease("pamha-core", "1.0.0"):
		with pytest.raises(RuntimeError, match="leases are in flight"):
			manager.deactivate("pamha-core", "1.0.0", cause="test deactivate")
	manager.deactivate("pamha-core", "1.0.0", cause="test deactivate")
	assert registry.active_version("pamha-core") is None
	assert registry.get("pamha-core", "1.0.0")["deployment_status"] == "available"
	assert any(event["cause"] == "test activate" for event in registry.events("pamha-core", "1.0.0"))


def test_deprecated_version_requires_explicit_activation_authorization(tmp_path):
	registry, manifest = _artifacts(tmp_path)
	registry.register(manifest)
	manager = _manager(registry)
	manager.validate("pamha-core", "1.0.0")
	manager.deprecate("pamha-core", "1.0.0", cause="retirement planned")
	with pytest.raises(ValueError, match="explicit authorization"):
		manager.activate("pamha-core", "1.0.0", cause="test")
	manager.activate("pamha-core", "1.0.0", cause="authorized exception", allow_deprecated=True)
	assert registry.active_version("pamha-core") == "1.0.0"


def test_disable_unloads_and_blocks_future_loads(tmp_path):
	registry, manifest = _artifacts(tmp_path)
	registry.register(manifest)
	manager = _manager(registry)
	manager.validate("pamha-core", "1.0.0")
	manager.load("pamha-core", "1.0.0")
	manager.disable("pamha-core", "1.0.0", cause="operator disable")
	assert registry.get("pamha-core", "1.0.0")["deployment_status"] == "disabled"
	with pytest.raises(ValueError, match="disabled"):
		manager.load("pamha-core", "1.0.0")


def test_registry_recovers_interrupted_operations_without_activating_candidates(tmp_path):
	registry, manifest = _artifacts(tmp_path)
	registry.register(manifest)
	registry._transition("pamha-core", "1.0.0", "validating", "simulate interrupted validation")

	restarted = ModelRegistry(tmp_path)

	recovered = restarted.get("pamha-core", "1.0.0")
	assert recovered["deployment_status"] == "failed_validation"
	assert recovered["validation_status"] == "failed"
	assert restarted.active_version("pamha-core") is None


def test_cuda_unavailable_is_reported_without_breaking_cpu_load(tmp_path):
	if torch.cuda.is_available():
		pytest.skip("CUDA is available; CPU-only unavailable-device assertion does not apply")
	registry, manifest = _artifacts(tmp_path)
	manifest["supported_devices"] = ["cpu", "cuda"]
	registry.register(manifest)
	manager = _manager(registry)
	manager.validate("pamha-core", "1.0.0")
	with pytest.raises(RuntimeError, match="CUDA was requested"):
		manager.load("pamha-core", "1.0.0", device="cuda")
	assert registry.get("pamha-core", "1.0.0")["deployment_status"] == "loading_failed"


def test_training_checkpoint_export_requires_explicit_trust(tmp_path):
	config = ModelConfig(vocab_size=259, context_length=4, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	training_path = tmp_path / "checkpoint.pt"
	torch.save(
		{
			"format_version": 1,
			"model": model.state_dict(),
			"config": config.__dict__,
			"optimizer": {},
			"scaler": {},
			"step": 1,
			"seed": 42,
			"identity": "synthetic",
			"run_manifest": {},
			"rng": capture_rng_state(),
		},
		training_path,
	)
	with pytest.raises(ValueError, match="trusted_source=True"):
		export_training_checkpoint(training_path, tmp_path / "safe.pt")
	exported = export_training_checkpoint(
		training_path, tmp_path / "safe.pt", trusted_source=True,
	)
	state = torch.load(exported["checkpoint_path"], map_location="cpu", weights_only=True)
	assert set(state) == set(model.state_dict())
	assert exported["checkpoint_checksum"] == _sha256(exported["checkpoint_path"])
	with pytest.raises(FileExistsError):
		export_training_checkpoint(training_path, tmp_path / "safe.pt", trusted_source=True)

	version_two_path = tmp_path / "checkpoint-v2.pt"
	save_checkpoint(
		version_two_path,
		model,
		torch.optim.AdamW(model.parameters(), lr=1e-3),
		create_grad_scaler(enabled=False),
		2,
		"synthetic",
		{},
		42,
	)
	exported_v2 = export_training_checkpoint(
		version_two_path, tmp_path / "safe-v2.pt", trusted_source=True,
	)
	state_v2 = torch.load(exported_v2["checkpoint_path"], map_location="cpu", weights_only=True)
	assert set(state_v2) == set(model.state_dict())
