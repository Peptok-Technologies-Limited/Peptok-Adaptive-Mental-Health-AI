from __future__ import annotations

import hashlib
from pathlib import Path

import torch

from pamha_core.configs import ModelConfig
from pamha_core.inference import ModelLoader, ModelManager, ModelRegistry
from pamha_core.model import PAMHACore
from pamha_core.tokenizer import ByteTokenizer


class SyntheticContainerVerifier:
	def verify_release(self, manifest: dict) -> bool:
		return (
			manifest.get("model_id") == "pamha-core"
			and manifest.get("model_version") == "0.0.0-ci"
			and manifest.get("description") == "CI-only synthetic container fixture."
			and manifest.get("limitations") == ["Not trained or clinically validated."]
		)


def create_verifier() -> SyntheticContainerVerifier:
	return SyntheticContainerVerifier()


def register_synthetic_model(registry_root: str) -> None:
	root = Path(registry_root)
	artifact_dir = root / "artifacts" / "pamha-core" / "0.0.0-ci"
	tokenizer_dir = artifact_dir / "tokenizer"
	tokenizer_dir.mkdir(parents=True, exist_ok=True)
	tokenizer = ByteTokenizer()
	tokenizer.save(tokenizer_dir)
	config = ModelConfig(
		vocab_size=tokenizer.vocab_size,
		context_length=32,
		width=16,
		layers=1,
		heads=2,
		dropout=0,
	)
	checkpoint = artifact_dir / "model-state.pt"
	torch.save(PAMHACore(config).state_dict(), checkpoint)

	def sha256(path: Path) -> str:
		return hashlib.sha256(path.read_bytes()).hexdigest()

	relative = artifact_dir.relative_to(root).as_posix()
	manifest = {
		"schema_version": 1,
		"model_id": "pamha-core",
		"model_name": "CI synthetic container model",
		"model_family": "language-model",
		"model_version": "0.0.0-ci",
		"architecture": "pamha_core.decoder_transformer",
		"architecture_version": 1,
		"model_config": config.__dict__,
		"tokenizer_id": "ci-synthetic-tokenizer",
		"tokenizer_version": "1",
		"vocabulary_size": tokenizer.vocab_size,
		"context_length": config.context_length,
		"checkpoint_path": f"{relative}/model-state.pt",
		"checkpoint_format": "pytorch_state_dict_v1",
		"checkpoint_checksum": sha256(checkpoint),
		"tokenizer": {
			"type": "byte",
			"path": f"{relative}/tokenizer",
			"files": {"tokenizer.json": sha256(tokenizer_dir / "tokenizer.json")},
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
		"description": "CI-only synthetic container fixture.",
		"limitations": ["Not trained or clinically validated."],
	}
	registry = ModelRegistry(root)
	registry.register(manifest)
	manager = ModelManager(registry, ModelLoader(registry), create_verifier())
	manager.validate("pamha-core", "0.0.0-ci")
	manager.activate("pamha-core", "0.0.0-ci", cause="CI synthetic container fixture")
