from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Protocol

import torch
from torch import nn

from ..configs import ModelConfig
from ..model import PAMHACore
from ..tokenizer import load_tokenizer
from ..training.checkpoint import CHECKPOINT_FORMAT_VERSION, load_checkpoint_payload
from .manifest import CHECKPOINT_FORMAT
from .registry import ModelRegistry
from .storage import ArtifactStore, sha256_file


class ModelAdapter(Protocol):
	def create(self, model_config: dict[str, Any]) -> nn.Module: ...
	def validate_model(self, manifest: dict[str, Any], model: nn.Module) -> None: ...
	def readiness_check(
		self, manifest: dict[str, Any], model: nn.Module, device: torch.device,
	) -> torch.Tensor: ...


class Tokenizer(Protocol):
	def metadata(self) -> dict[str, Any]: ...
	def encode(
		self, text: str, add_bos: bool = True, add_eos: bool = True,
	) -> list[int]: ...
	def decode(self, ids: list[int]) -> str: ...


class PAMHACoreAdapter:
	"""Adapter for the repository's versioned decoder Transformer architecture."""

	architecture = "pamha_core.decoder_transformer"
	architecture_version = 1

	def create(self, model_config: dict[str, Any]) -> PAMHACore:
		try:
			return PAMHACore(ModelConfig(**model_config))
		except (TypeError, ValueError) as exc:
			raise ValueError(f"Invalid PAMHA-Core model_config: {exc}") from exc

	def validate_model(self, manifest: dict[str, Any], model: nn.Module) -> None:
		config = getattr(model, "config", None)
		if config is None:
			raise ValueError("PAMHA-Core model does not expose a validated config")
		if config.vocab_size != manifest["vocabulary_size"]:
			raise ValueError("Model configuration vocabulary size does not match the manifest")
		if config.context_length != manifest["context_length"]:
			raise ValueError("Model configuration context length does not match the manifest")
		embedding = getattr(model, "token_embedding", None)
		projection = getattr(model, "lm_head", None)
		if (
			embedding is None or projection is None
			or embedding.num_embeddings != manifest["vocabulary_size"]
			or projection.out_features != manifest["vocabulary_size"]
			or embedding.embedding_dim != projection.in_features
		):
			raise ValueError("Model embedding and output projection dimensions are incompatible")

	def readiness_check(
		self, manifest: dict[str, Any], model: nn.Module, device: torch.device,
	) -> torch.Tensor:
		length = min(2, manifest["context_length"])
		probe = torch.zeros((1, length), dtype=torch.long, device=device)
		logits, _ = model(probe)
		if logits.shape != (1, length, manifest["vocabulary_size"]):
			raise ValueError("Model readiness output shape does not match the manifest vocabulary")
		return logits


@dataclass
class LoadedModel:
	manifest: dict[str, Any]
	model: nn.Module
	tokenizer: Tokenizer
	device: torch.device
	precision: str


def export_training_checkpoint(
	source: Path,
	destination: Path,
	*,
	trusted_source: bool = False,
) -> dict[str, Any]:
	"""Export weights from a trusted training checkpoint to a weights-only artifact.

	The training checkpoint is a pickle-based resume file. The explicit trust
	acknowledgement is required to confirm the source is an approved training
	artifact. Version-2 integrity metadata is checked before conversion. Both
	conversion and registry loading use PyTorch's restricted weights-only
	unpickler.
	"""
	if not trusted_source:
		raise ValueError(
			"Training checkpoints use pickle; pass trusted_source=True only for a "
			"checkpoint from an access-controlled, trusted training run"
		)
	source = source.resolve(strict=True)
	destination = destination.resolve()
	if source == destination:
		raise ValueError("Inference export must not overwrite the training checkpoint")
	if destination.exists():
		raise FileExistsError(f"Refusing to overwrite inference artifact: {destination}")
	try:
		checkpoint = load_checkpoint_payload(source)
	except (OSError, RuntimeError, ValueError, EOFError, TypeError) as exc:
		raise ValueError(f"Could not read trusted training checkpoint: {exc}") from exc
	if checkpoint.get("format_version") not in (1, 2, CHECKPOINT_FORMAT_VERSION):
		raise ValueError(
			"Unsupported training checkpoint format; expected format_version 1, 2, or "
			f"{CHECKPOINT_FORMAT_VERSION}"
		)
	state_dict = checkpoint.get("model")
	if not isinstance(state_dict, dict) or not state_dict:
		raise ValueError("Training checkpoint has no model state dictionary")
	if any(not isinstance(key, str) or not isinstance(value, torch.Tensor)
		   for key, value in state_dict.items()):
		raise ValueError("Training checkpoint model state contains unsupported values")
	config = checkpoint.get("config")
	if not isinstance(config, dict):
		raise ValueError("Training checkpoint has no model configuration")
	destination.parent.mkdir(parents=True, exist_ok=True)
	fd, temporary_name = tempfile.mkstemp(
		prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent,
	)
	os.close(fd)
	try:
		torch.save(state_dict, temporary_name)
		os.link(temporary_name, destination)
	finally:
		if os.path.exists(temporary_name):
			os.unlink(temporary_name)
	return {
		"checkpoint_path": destination,
		"checkpoint_checksum": sha256_file(destination),
		"checkpoint_format": CHECKPOINT_FORMAT,
		"model_config": config,
	}


class ModelLoader:
	def __init__(
		self,
		registry: ModelRegistry,
		adapters: dict[tuple[str, int], ModelAdapter] | None = None,
		artifact_store: ArtifactStore | None = None,
		tokenizer_loaders: dict[str, Callable[[Path], Tokenizer]] | None = None,
	):
		self.registry = registry
		self.artifact_store = artifact_store or registry.artifact_store
		self.adapters = dict(adapters or {})
		self.tokenizer_loaders = dict(tokenizer_loaders or {})
		for tokenizer_type in ("byte", "sentencepiece", "wordpiece"):
			self.tokenizer_loaders.setdefault(tokenizer_type, load_tokenizer)
		self.adapters.setdefault(
			(PAMHACoreAdapter.architecture, PAMHACoreAdapter.architecture_version),
			PAMHACoreAdapter(),
		)

	def validate(self, manifest: dict[str, Any]) -> dict[str, Any]:
		loaded, parameter_count = self._construct(manifest, torch.device("cpu"), "fp32")
		del loaded
		return {
			"valid": True,
			"architecture": manifest["architecture"],
			"architecture_version": manifest["architecture_version"],
			"checkpoint_checksum": manifest["checkpoint_checksum"],
			"tokenizer_id": manifest["tokenizer_id"],
			"tokenizer_version": manifest["tokenizer_version"],
			"vocabulary_size": manifest["vocabulary_size"],
			"context_length": manifest["context_length"],
			"parameter_count": parameter_count,
			"readiness_check": "cpu_forward_pass",
		}

	def load(
		self,
		manifest: dict[str, Any],
		*,
		device: str = "cpu",
		precision: str = "fp32",
	) -> LoadedModel:
		if manifest.get("validation_status") != "passed":
			raise ValueError("Model must pass registry validation before it can be loaded")
		target = torch.device(device)
		if target.type not in manifest["supported_devices"]:
			raise ValueError(f"Model does not support execution device: {target.type}")
		if target.type == "cuda" and not torch.cuda.is_available():
			raise RuntimeError("CUDA was requested but is not available")
		if precision not in manifest["supported_precisions"]:
			raise ValueError(f"Model does not support precision: {precision}")
		if precision == "bf16" and target.type == "cuda":
			if not torch.cuda.is_bf16_supported():
				raise RuntimeError("The selected CUDA device does not support bfloat16")
		loaded, _ = self._construct(manifest, target, precision)
		return loaded

	def _construct(
		self, manifest: dict[str, Any], device: torch.device, precision: str,
	) -> tuple[LoadedModel, int]:
		from .manifest import validate_manifest

		validate_manifest(manifest)
		adapter = self.adapters.get((manifest["architecture"], manifest["architecture_version"]))
		if adapter is None:
			raise ValueError(
				"Unsupported model architecture: "
				f"{manifest['architecture']}@{manifest['architecture_version']}"
			)
		config = manifest["model_config"]
		model = adapter.create(config)
		adapter.validate_model(manifest, model)
		checkpoint_path = self.artifact_store.resolve(manifest["checkpoint_path"])
		checksum = sha256_file(checkpoint_path)
		if checksum != manifest["checkpoint_checksum"]:
			raise ValueError("Checkpoint SHA-256 does not match the registered manifest")
		try:
			state_dict = torch.load(
				checkpoint_path, map_location="cpu", weights_only=True,
			)
		except (OSError, RuntimeError, ValueError, EOFError) as exc:
			raise ValueError(f"Could not safely load inference state dictionary: {exc}") from exc
		if not isinstance(state_dict, dict) or not state_dict:
			raise ValueError("Inference checkpoint must contain a non-empty state dictionary")
		if any(not isinstance(key, str) or not isinstance(value, torch.Tensor)
			   for key, value in state_dict.items()):
			raise ValueError("Inference checkpoint contains unsupported non-tensor entries")
		expected = model.state_dict()
		if state_dict.keys() != expected.keys():
			missing = sorted(expected.keys() - state_dict.keys())
			unexpected = sorted(state_dict.keys() - expected.keys())
			raise ValueError(f"Checkpoint parameter keys mismatch; missing={missing}, unexpected={unexpected}")
		for key, expected_tensor in expected.items():
			actual = state_dict[key]
			if actual.shape != expected_tensor.shape:
				raise ValueError(
					f"Checkpoint tensor shape mismatch for {key}: "
					f"expected {tuple(expected_tensor.shape)}, got {tuple(actual.shape)}"
				)
			if actual.dtype != expected_tensor.dtype:
				raise ValueError(
					f"Checkpoint tensor dtype mismatch for {key}: "
					f"expected {expected_tensor.dtype}, got {actual.dtype}"
				)
		try:
			model.load_state_dict(state_dict, strict=True)
		except RuntimeError as exc:
			raise ValueError(f"Checkpoint is incompatible with the model architecture: {exc}") from exc
		tokenizer = self._validate_tokenizer(manifest)
		dtype = {
			"fp32": torch.float32,
			"fp16": torch.float16,
			"bf16": torch.bfloat16,
		}[precision]
		model.to(device=device, dtype=dtype).eval()
		try:
			with torch.inference_mode():
				logits = adapter.readiness_check(manifest, model, device)
		except (RuntimeError, ValueError, TypeError) as exc:
			raise ValueError(f"Model readiness forward pass failed: {exc}") from exc
		if not torch.isfinite(logits).all().item():
			raise ValueError("Model readiness forward pass produced non-finite logits")
		parameters = sum(parameter.numel() for parameter in model.parameters())
		declared_count = manifest.get("parameter_count")
		if declared_count is not None and declared_count != parameters:
			raise ValueError(
				f"parameter_count mismatch: manifest says {declared_count}, model has {parameters}"
			)
		return LoadedModel(manifest, model, tokenizer, device, precision), parameters

	def _validate_tokenizer(
		self, manifest: dict[str, Any],
	) -> Tokenizer:
		tokenizer_manifest = manifest["tokenizer"]
		tokenizer_dir = self.artifact_store.resolve(tokenizer_manifest["path"])
		for relative_name, expected_checksum in tokenizer_manifest["files"].items():
			if "\\" in relative_name or PurePosixPath(relative_name).is_absolute() or ".." in PurePosixPath(relative_name).parts:
				raise ValueError(f"Unsafe tokenizer file path: {relative_name}")
			asset = self.artifact_store.resolve(
				(PurePosixPath(tokenizer_manifest["path"]) / relative_name).as_posix()
			)
			try:
				asset.relative_to(tokenizer_dir)
			except ValueError as exc:
				raise ValueError(f"Tokenizer asset escapes its directory: {relative_name}") from exc
			if sha256_file(asset) != expected_checksum:
				raise ValueError(f"Tokenizer asset checksum mismatch: {relative_name}")
		if "tokenizer.json" not in tokenizer_manifest["files"]:
			raise ValueError("Tokenizer manifest must checksum tokenizer.json")
		if tokenizer_manifest["type"] == "sentencepiece" and "tokenizer.model" not in tokenizer_manifest["files"]:
			raise ValueError("SentencePiece tokenizer manifest must checksum tokenizer.model")
		if tokenizer_manifest["type"] == "wordpiece" and "tokenizer.model.json" not in tokenizer_manifest["files"]:
			raise ValueError("WordPiece tokenizer manifest must checksum tokenizer.model.json")
		tokenizer_loader = self.tokenizer_loaders.get(tokenizer_manifest["type"])
		if tokenizer_loader is None:
			raise ValueError(f"Unsupported tokenizer type: {tokenizer_manifest['type']}")
		tokenizer = tokenizer_loader(tokenizer_dir)
		metadata = tokenizer.metadata()
		if metadata["type"] != tokenizer_manifest["type"]:
			raise ValueError("Tokenizer implementation type does not match the manifest")
		if metadata["vocab_size"] != manifest["vocabulary_size"]:
			raise ValueError("Tokenizer vocabulary size does not match the model")
		expected_special = tokenizer_manifest["special_tokens"]
		actual_special = {key: metadata[key] for key in ("pad_id", "bos_id", "eos_id", "unk_id")}
		if actual_special != expected_special:
			raise ValueError("Tokenizer special-token IDs do not match the manifest")
		if any(
			token_id is not None and token_id >= manifest["vocabulary_size"]
			for token_id in actual_special.values()
		):
			raise ValueError("Tokenizer special-token ID exceeds the model vocabulary")
		trained_version = metadata.get("tokenizer_version", metadata.get("dataset_version"))
		if trained_version is not None and trained_version != manifest["tokenizer_version"]:
			raise ValueError("Trained tokenizer version does not match the manifest tokenizer_version")
		encoded = tokenizer.encode("PAMHA", add_bos=True, add_eos=True)
		if not encoded or any(token_id < 0 or token_id >= manifest["vocabulary_size"] for token_id in encoded):
			raise ValueError("Tokenizer produced an ID outside the model vocabulary")
		if not isinstance(tokenizer.decode(encoded), str):
			raise ValueError("Tokenizer decode must return text")
		return tokenizer
