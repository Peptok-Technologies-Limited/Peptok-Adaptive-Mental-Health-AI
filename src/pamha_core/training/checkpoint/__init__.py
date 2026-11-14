from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import pickle
import platform
import random
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

import torch

CHECKPOINT_FORMAT_VERSION = 3
CHECKPOINT_INDEX_VERSION = 1
_CHECKPOINT_SIGNATURE_VERSION = "hmac-sha256-v1"


def _sha256_file(path: Path) -> str:
	digest = hashlib.sha256()
	with path.open("rb") as stream:
		for chunk in iter(lambda: stream.read(1024 * 1024), b""):
			digest.update(chunk)
	return digest.hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
	fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
	os.close(fd)
	try:
		Path(temporary_name).write_text(text, encoding="utf-8")
		os.replace(temporary_name, path)
	finally:
		if os.path.exists(temporary_name):
			os.unlink(temporary_name)


def _write_checksum(path: Path) -> str:
	checksum = _sha256_file(path)
	_atomic_write_text(path.with_name(path.name + ".sha256"), f"{checksum}  {path.name}\n")
	return checksum


def _checkpoint_signing_key() -> tuple[str, bytes]:
	key_id = os.environ.get("PAMHA_CHECKPOINT_SIGNING_KEY_ID", "")
	encoded = os.environ.get("PAMHA_CHECKPOINT_SIGNING_KEY", "")
	if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", key_id):
		raise ValueError("PAMHA_CHECKPOINT_SIGNING_KEY_ID must be a non-empty identifier")
	if not encoded:
		raise ValueError("PAMHA_CHECKPOINT_SIGNING_KEY must be supplied by an external secret store")
	try:
		key = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
	except (ValueError, binascii.Error) as exc:
		raise ValueError("PAMHA_CHECKPOINT_SIGNING_KEY must be URL-safe base64") from exc
	if len(key) != 32:
		raise ValueError("PAMHA_CHECKPOINT_SIGNING_KEY must decode to exactly 32 bytes")
	return key_id, key


def _checkpoint_hmac(path: Path, key: bytes) -> str:
	digest = hmac.new(key, b"pamha-checkpoint:v1:", hashlib.sha256)
	with path.open("rb") as stream:
		for chunk in iter(lambda: stream.read(1024 * 1024), b""):
			digest.update(chunk)
	return digest.hexdigest()


def _write_signature(path: Path, key_id: str, key: bytes) -> None:
	signature = {
		"algorithm": _CHECKPOINT_SIGNATURE_VERSION,
		"key_id": key_id,
		"signature": _checkpoint_hmac(path, key),
	}
	_atomic_write_text(
		path.with_name(path.name + ".sig"),
		json.dumps(signature, sort_keys=True, separators=(",", ":")) + "\n",
	)


def _verify_signature(path: Path) -> None:
	sidecar = path.with_name(path.name + ".sig")
	if not sidecar.is_file():
		raise ValueError(f"Checkpoint authentication signature is missing: {sidecar}")
	try:
		signature = json.loads(sidecar.read_text(encoding="utf-8"))
	except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
		raise ValueError("Checkpoint authentication signature is invalid") from exc
	if (
		not isinstance(signature, dict)
		or set(signature) != {"algorithm", "key_id", "signature"}
		or signature.get("algorithm") != _CHECKPOINT_SIGNATURE_VERSION
		or not isinstance(signature.get("key_id"), str)
		or not isinstance(signature.get("signature"), str)
		or not re.fullmatch(r"[0-9a-f]{64}", signature["signature"])
	):
		raise ValueError("Checkpoint authentication signature is malformed")
	key_id, key = _checkpoint_signing_key()
	if not hmac.compare_digest(signature["key_id"], key_id):
		raise ValueError("Checkpoint signing key ID does not match the configured key")
	if not hmac.compare_digest(signature["signature"], _checkpoint_hmac(path, key)):
		raise ValueError(f"Checkpoint authentication signature mismatch: {path}")


def _validate_torch_compatibility(checkpoint: dict[str, Any]) -> None:
	if checkpoint.get("format_version") not in (2, CHECKPOINT_FORMAT_VERSION):
		return
	versions = checkpoint.get("software_versions")
	if not isinstance(versions, dict) or not isinstance(versions.get("pytorch"), str):
		raise ValueError("Checkpoint is missing its PyTorch software version")
	saved_match = re.match(r"^(\d+)\.", versions["pytorch"])
	current_match = re.match(r"^(\d+)\.", str(torch.__version__))
	if saved_match is None or current_match is None:
		raise ValueError("Checkpoint or runtime PyTorch version is not a supported version string")
	if saved_match.group(1) != current_match.group(1):
		raise ValueError(
			f"Checkpoint PyTorch major version {saved_match.group(1)} is incompatible "
			f"with runtime major version {current_match.group(1)}"
		)


def verify_checkpoint(path: Path) -> str:
	"""Verify the SHA-256 sidecar and return the checkpoint file's digest."""
	path = path.resolve(strict=True)
	sidecar = path.with_name(path.name + ".sha256")
	if not sidecar.is_file():
		raise ValueError(f"Checkpoint integrity sidecar is missing: {sidecar}")
	contents = sidecar.read_text(encoding="ascii").strip().split()
	if len(contents) != 2 or contents[1] != path.name or len(contents[0]) != 64:
		raise ValueError(f"Checkpoint integrity sidecar is malformed: {sidecar}")
	actual = _sha256_file(path)
	if actual != contents[0].lower():
		raise ValueError(f"Checkpoint SHA-256 mismatch: {path}")
	if path.with_name(path.name + ".sig").is_file():
		_verify_signature(path)
	return actual


def capture_rng_state() -> dict[str, Any]:
	state: dict[str, Any] = {"python": random.getstate(), "torch": torch.get_rng_state()}
	if torch.cuda.is_available():
		state["cuda"] = torch.cuda.get_rng_state_all()
	return state


def restore_rng_state(state: dict[str, Any]) -> None:
	if not isinstance(state, dict) or "python" not in state or "torch" not in state:
		raise ValueError("Checkpoint is missing Python or PyTorch RNG state")
	random.setstate(state["python"])
	torch.set_rng_state(state["torch"])
	if "cuda" in state and torch.cuda.is_available():
		torch.cuda.set_rng_state_all(state["cuda"])


def save_checkpoint(
	path: Path,
	model: torch.nn.Module,
	optimizer: torch.optim.Optimizer,
	scaler: Any,
	step: int,
	identity: str,
	run_manifest: dict[str, Any],
	seed: int,
	training_state: dict[str, Any] | None = None,
	*,
	scheduler_state: dict[str, Any] | None = None,
	epoch: float = 0.0,
	dataset_version: str | None = None,
	tokenizer: dict[str, Any] | None = None,
	training_configuration: dict[str, Any] | None = None,
	software_versions: dict[str, str] | None = None,
) -> None:
	if step < 0:
		raise ValueError("Checkpoint step must be non-negative")
	key_id, signing_key = _checkpoint_signing_key()
	path.parent.mkdir(parents=True, exist_ok=True)
	checkpoint = {
		"format_version": CHECKPOINT_FORMAT_VERSION,
		"model": model.state_dict(),
		"config": model.config.__dict__,
		"optimizer": optimizer.state_dict(),
		"scheduler": scheduler_state or {},
		"scaler": scaler.state_dict(),
		"step": step,
		"epoch": epoch,
		"tokens_processed": int((training_state or {}).get("tokens_processed", 0)),
		"seed": seed,
		"identity": identity,
		"dataset_version": dataset_version,
		"tokenizer": tokenizer or {},
		"training_configuration": training_configuration or run_manifest.get("config", {}),
		"software_versions": software_versions or {
			"python": platform.python_version(),
			"pytorch": str(torch.__version__),
		},
		"run_manifest": run_manifest,
		"rng": capture_rng_state(),
		"training_state": training_state or {},
	}
	fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
	os.close(fd)
	try:
		torch.save(checkpoint, temp_name)
		os.replace(temp_name, path)
		_write_checksum(path)
		_write_signature(path, key_id, signing_key)
	finally:
		if os.path.exists(temp_name):
			os.unlink(temp_name)


def load_checkpoint_payload(
	path: Path,
	*,
	verify_integrity: bool = True,
	map_location: torch.device | str = "cpu",
) -> dict[str, Any]:
	"""Load a checkpoint using PyTorch's restricted unpickler."""
	path = path.resolve(strict=True)
	sidecar_exists = path.with_name(path.name + ".sha256").is_file()
	if verify_integrity:
		if sidecar_exists:
			verify_checkpoint(path)
		elif path.with_name(path.name + ".sig").is_file():
			_verify_signature(path)
	try:
		checkpoint = torch.load(path, map_location=map_location, weights_only=True)
	except (OSError, RuntimeError, ValueError, EOFError, TypeError, pickle.UnpicklingError) as exc:
		raise ValueError(f"Could not safely load checkpoint {path}: {exc}") from exc
	if not isinstance(checkpoint, dict):
		raise TypeError("Checkpoint root must be a mapping")
	version = checkpoint.get("format_version")
	if version not in (1, 2, CHECKPOINT_FORMAT_VERSION):
		raise ValueError(f"Unsupported checkpoint format version: {version}")
	if version in (2, CHECKPOINT_FORMAT_VERSION) and not sidecar_exists:
		raise ValueError(f"Version {version} checkpoint has no integrity sidecar")
	if version == CHECKPOINT_FORMAT_VERSION and not path.with_name(path.name + ".sig").is_file():
		raise ValueError(f"Version {CHECKPOINT_FORMAT_VERSION} checkpoint has no authentication signature")
	_validate_torch_compatibility(checkpoint)
	return checkpoint


def load_checkpoint(
	path: Path,
	expected_identity: str,
	model: torch.nn.Module,
	optimizer: torch.optim.Optimizer,
	scaler: Any,
	device: torch.device,
	*,
	scheduler: Any | None = None,
	return_training_state: bool = False,
) -> int | tuple[int, dict[str, Any]]:
	checkpoint = load_checkpoint_payload(path, map_location=device)
	if checkpoint.get("identity") != expected_identity:
		raise ValueError("Checkpoint data/config identity does not match this run")
	if checkpoint.get("config") != model.config.__dict__:
		raise ValueError("Checkpoint model architecture does not match the configured model")
	for field in ("model", "optimizer", "scaler", "rng", "step"):
		if field not in checkpoint:
			raise ValueError(f"Checkpoint is missing required training state: {field}")
	try:
		model.load_state_dict(checkpoint["model"], strict=True)
		optimizer.load_state_dict(checkpoint["optimizer"])
		scaler.load_state_dict(checkpoint["scaler"])
		if scheduler is not None:
			scheduler_state = checkpoint.get("scheduler")
			if not isinstance(scheduler_state, dict) or not scheduler_state:
				if checkpoint["format_version"] == CHECKPOINT_FORMAT_VERSION:
					raise ValueError("Checkpoint is missing learning-rate scheduler state")
				scheduler.step(int(checkpoint["step"]))
			else:
				scheduler.load_state_dict(scheduler_state)
		restore_rng_state(checkpoint["rng"])
	except (RuntimeError, KeyError, TypeError) as exc:
		raise ValueError(f"Checkpoint training state is incompatible: {exc}") from exc
	if return_training_state:
		return int(checkpoint["step"]), checkpoint.get("training_state", {})
	return int(checkpoint["step"])


def load_model_for_inference(
	checkpoint_dir: Path,
	device: torch.device | str = "cpu",
	*,
	checkpoint_role: str = "latest",
	checkpoint_step: int | None = None,
) -> tuple[torch.nn.Module, Any]:
	"""Reconstruct a model and its tokenizer from a verified checkpoint directory."""
	from ...configs import ModelConfig
	from ...model import PAMHACore
	from ...tokenizer import load_tokenizer

	checkpoint_dir = checkpoint_dir.resolve(strict=True)
	index_path = checkpoint_dir / "checkpoint_index.json"
	if index_path.is_file():
		checkpoint_path = CheckpointManager(checkpoint_dir).resolve(
			checkpoint_role, step=checkpoint_step
		)
	elif checkpoint_role == "latest" and checkpoint_step is None:
		checkpoint_path = checkpoint_dir / "checkpoint.pt"
	else:
		raise FileNotFoundError(f"No checkpoint index is available for role {checkpoint_role}")
	checkpoint = load_checkpoint_payload(checkpoint_path)
	if "config" not in checkpoint or "model" not in checkpoint:
		raise ValueError("Inference checkpoint lacks model configuration or weights")
	tokenizer_info = checkpoint.get("tokenizer", {})
	if not isinstance(tokenizer_info, dict):
		raise ValueError("Checkpoint tokenizer metadata is malformed")
	if checkpoint.get("format_version") == CHECKPOINT_FORMAT_VERSION:
		if not isinstance(tokenizer_info, dict) or not {
			"version", "location", "metadata", "files"
		}.issubset(tokenizer_info):
			raise ValueError("Checkpoint lacks required tokenizer identity and integrity metadata")
		if (
			tokenizer_info["location"] != "."
			or not isinstance(tokenizer_info["files"], dict)
			or not tokenizer_info["files"]
			or not isinstance(tokenizer_info["metadata"], dict)
		):
			raise ValueError("Checkpoint tokenizer location or file inventory is invalid")
		if "tokenizer.json" not in tokenizer_info["files"]:
			raise ValueError("Checkpoint tokenizer file inventory omits tokenizer.json")
		run_manifest = checkpoint.get("run_manifest")
		if not isinstance(run_manifest, dict):
			raise ValueError("Checkpoint is missing its run manifest")
		if checkpoint.get("dataset_version") != run_manifest.get("dataset_version"):
			raise ValueError("Checkpoint dataset version does not match its run manifest")
		if checkpoint.get("training_configuration") != run_manifest.get("config", {}):
			raise ValueError("Checkpoint training configuration does not match its run manifest")
		if tokenizer_info["metadata"] != run_manifest.get("tokenizer"):
			raise ValueError("Checkpoint tokenizer metadata does not match its run manifest")
	try:
		config = ModelConfig(**checkpoint["config"])
		model = PAMHACore(config)
		model.load_state_dict(checkpoint["model"], strict=True)
	except (TypeError, ValueError, RuntimeError) as exc:
		raise ValueError(f"Checkpoint architecture or weights are incompatible: {exc}") from exc
	tokenizer_files = tokenizer_info.get("files", {})
	for relative, expected_hash in tokenizer_files.items():
		if not isinstance(relative, str) or not re.fullmatch(r"[0-9a-f]{64}", str(expected_hash)):
			raise ValueError("Checkpoint tokenizer file inventory contains an invalid checksum")
		asset = (checkpoint_dir / relative).resolve()
		if not asset.is_relative_to(checkpoint_dir) or not asset.is_file():
			raise ValueError(f"Checkpoint tokenizer asset is missing or unsafe: {relative}")
		if _sha256_file(asset) != expected_hash:
			raise ValueError(f"Checkpoint tokenizer asset checksum mismatch: {relative}")
	tokenizer = load_tokenizer(checkpoint_dir)
	tokenizer_metadata = tokenizer.metadata()
	if tokenizer_metadata["vocab_size"] != config.vocab_size:
		raise ValueError("Tokenizer vocabulary does not match checkpoint model")
	metadata = tokenizer_info.get("metadata")
	if checkpoint.get("format_version") == CHECKPOINT_FORMAT_VERSION:
		saved_tokenizer_json = json.loads(
			(checkpoint_dir / "tokenizer.json").read_text(encoding="utf-8")
		)
		derived_version = saved_tokenizer_json.get("tokenizer_version")
		if derived_version is None:
			payload = json.dumps(
				tokenizer_files, sort_keys=True, separators=(",", ":")
			).encode("utf-8")
			derived_version = hashlib.sha256(payload).hexdigest()
		if tokenizer_info["version"] != derived_version:
			raise ValueError("Checkpoint tokenizer version does not match its saved files")
	if metadata:
		for field in ("type", "vocab_size", "pad_id", "bos_id", "eos_id", "unk_id"):
			if metadata.get(field) != tokenizer_metadata.get(field):
				raise ValueError(f"Checkpoint tokenizer {field} does not match saved tokenizer")
	model.to(device)
	return model, tokenizer


class CheckpointManager:
	"""Maintain latest, best, periodic, and final checkpoint references."""

	def __init__(self, directory: Path):
		self.directory = directory.resolve()
		self.index_path = self.directory / "checkpoint_index.json"
		self.index: dict[str, Any] = {
			"schema_version": CHECKPOINT_INDEX_VERSION,
			"latest": None,
			"best": None,
			"periodic": [],
			"final": None,
		}
		if self.index_path.is_file():
			self.index = json.loads(self.index_path.read_text(encoding="utf-8"))
			if self.index.get("schema_version") != CHECKPOINT_INDEX_VERSION:
				raise ValueError("Unsupported checkpoint index version")

	def save(
		self,
		path: Path,
		*,
		step: int,
		validation_loss: float | None = None,
		periodic: bool = False,
		final: bool = False,
		max_periodic_checkpoints: int | None = None,
	) -> None:
		if max_periodic_checkpoints is not None and (
			isinstance(max_periodic_checkpoints, bool)
			or not isinstance(max_periodic_checkpoints, int)
			or max_periodic_checkpoints < 1
		):
			raise ValueError("max_periodic_checkpoints must be positive or None")
		self.directory.mkdir(parents=True, exist_ok=True)
		checksum = verify_checkpoint(path)
		latest = {"path": path.name, "step": step, "sha256": checksum}
		self.index["latest"] = latest
		if periodic:
			relative_path = Path("periodic") / f"checkpoint-step-{step:08d}.pt"
			target = self.directory / relative_path
			target.parent.mkdir(parents=True, exist_ok=True)
			self._copy_snapshot(path, target)
			self.index["periodic"] = [
				entry for entry in self.index["periodic"] if entry["step"] != step
			]
			self.index["periodic"].append({
				"path": relative_path.as_posix(),
				"step": step,
				"sha256": checksum,
			})
			self.index["periodic"].sort(key=lambda entry: entry["step"])
			if max_periodic_checkpoints is not None:
				removed = self.index["periodic"][:-max_periodic_checkpoints]
				self.index["periodic"] = self.index["periodic"][-max_periodic_checkpoints:]
				for entry in removed:
					self._remove_periodic_snapshot(entry)
		if validation_loss is not None:
			best = self.index.get("best")
			if best is None or validation_loss < best["validation_loss"]:
				best_path = self.directory / "checkpoint-best.pt"
				self._copy_snapshot(path, best_path)
				self.index["best"] = {
					"path": best_path.name,
					"step": step,
					"sha256": checksum,
					"validation_loss": validation_loss,
				}
		if final:
			self.index["final"] = latest
		_atomic_write_text(
			self.index_path,
			json.dumps(self.index, indent=2, sort_keys=True, allow_nan=False) + "\n",
		)

	def recover_latest(self, expected_identity: str) -> tuple[Path, Path | None]:
		"""Restore the latest role from the newest valid signed checkpoint available."""
		candidates: list[tuple[str, int | None, dict[str, Any]]] = []
		seen_paths: set[str] = set()
		failures = []
		latest_path = self.directory / "checkpoint.pt"

		def add_candidate(role: str, entry: Any) -> None:
			if entry is None:
				return
			if (
				not isinstance(entry, dict)
				or not isinstance(entry.get("path"), str)
				or isinstance(entry.get("step"), bool)
				or not isinstance(entry.get("step"), int)
				or entry["step"] < 0
				or not isinstance(entry.get("sha256"), str)
				or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
			):
				raise ValueError(f"Checkpoint index contains an invalid {role} reference")
			if entry["path"] in seen_paths:
				return
			seen_paths.add(entry["path"])
			candidates.append((
				role,
				entry["step"] if role == "periodic" else None,
				entry,
			))

		add_candidate("latest", self.index.get("latest"))
		if self.index.get("latest") is None and latest_path.is_file():
			try:
				payload = load_checkpoint_payload(latest_path)
			except (OSError, ValueError) as exc:
				failures.append(f"checkpoint.pt without an index: {exc}")
			else:
				checkpoint_step = payload.get("step")
				if (
					payload.get("format_version") == CHECKPOINT_FORMAT_VERSION
					and payload.get("identity") == expected_identity
					and isinstance(checkpoint_step, int)
					and not isinstance(checkpoint_step, bool)
					and checkpoint_step >= 0
				):
					self.save(latest_path, step=checkpoint_step)
					return latest_path, None
				failures.append(
					"checkpoint.pt without an index: signed format-v3 identity or step is invalid"
				)
		periodic = self.index.get("periodic")
		if not isinstance(periodic, list):
			raise ValueError("Checkpoint index periodic references are invalid")
		if any(
			not isinstance(entry, dict)
			or isinstance(entry.get("step"), bool)
			or not isinstance(entry.get("step"), int)
			or entry["step"] < 0
			for entry in periodic
		):
			raise ValueError("Checkpoint index periodic references are invalid")
		for entry in sorted(
			periodic,
			key=lambda item: item["step"],
			reverse=True,
		):
			add_candidate("periodic", entry)
		add_candidate("best", self.index.get("best"))
		add_candidate("final", self.index.get("final"))
		if not candidates:
			if failures:
				raise ValueError(
					"No valid signed checkpoint matches this training run; "
					f"resume was refused. {'; '.join(failures)}"
				)
			raise FileNotFoundError(
				f"No checkpoint recovery candidates are recorded in {self.index_path}"
			)

		for role, step, entry in candidates:
			try:
				candidate = self.resolve(role, step=step)
				payload = load_checkpoint_payload(candidate)
			except (OSError, ValueError) as exc:
				failures.append(f"{role} ({entry['path']}): {exc}")
				continue
			checkpoint_step = payload.get("step")
			if (
				isinstance(checkpoint_step, bool)
				or not isinstance(checkpoint_step, int)
				or checkpoint_step != entry["step"]
			):
				failures.append(f"{role} ({entry['path']}): indexed step does not match checkpoint")
				continue
			if payload.get("identity") != expected_identity:
				failures.append(f"{role} ({entry['path']}): training identity mismatch")
				continue
			if payload.get("format_version") != CHECKPOINT_FORMAT_VERSION:
				failures.append(
					f"{role} ({entry['path']}): only signed format-v3 checkpoints can be resumed"
				)
				continue
			if candidate == latest_path:
				return candidate, None

			fd, temporary_name = tempfile.mkstemp(
				prefix=f".{latest_path.name}.", suffix=".tmp", dir=self.directory
			)
			os.close(fd)
			try:
				shutil.copyfile(candidate, temporary_name)
				os.replace(temporary_name, latest_path)
				_atomic_write_text(
					latest_path.with_name(latest_path.name + ".sha256"),
					f"{entry['sha256']}  {latest_path.name}\n",
				)
				source_signature = candidate.with_name(candidate.name + ".sig")
				if not source_signature.is_file():
					raise ValueError("Recovery checkpoint is missing .sig sidecar")
				_atomic_write_text(
					latest_path.with_name(latest_path.name + ".sig"),
					source_signature.read_text(encoding="ascii"),
				)
				checksum = verify_checkpoint(latest_path)
				if checksum != entry["sha256"]:
					raise ValueError("Recovered checkpoint checksum does not match its index")
			finally:
				if os.path.exists(temporary_name):
					os.unlink(temporary_name)
			self.save(latest_path, step=checkpoint_step)
			return latest_path, candidate

		details = "; ".join(failures)
		raise ValueError(
			"No valid signed checkpoint matches this training run; "
			f"resume was refused. {details}"
		)

	def resolve(self, role: str = "latest", *, step: int | None = None) -> Path:
		if role == "periodic":
			if step is None:
				raise ValueError("A training step is required to resolve a periodic checkpoint")
			entry = next(
				(item for item in self.index["periodic"] if item.get("step") == step),
				None,
			)
		elif role in ("latest", "best", "final"):
			entry = self.index.get(role)
		else:
			raise ValueError("Checkpoint role must be latest, best, periodic, or final")
		if not entry:
			qualifier = f" at step {step}" if role == "periodic" else ""
			raise FileNotFoundError(
				f"No {role}{qualifier} checkpoint is recorded in {self.index_path}"
			)
		path = (self.directory / entry["path"]).resolve()
		if not path.is_relative_to(self.directory) or not path.is_file():
			raise ValueError(f"Checkpoint index contains an unsafe or missing path: {entry['path']}")
		if verify_checkpoint(path) != entry["sha256"]:
			raise ValueError(f"{role.capitalize()} checkpoint checksum does not match its index")
		return path

	@staticmethod
	def _copy_snapshot(source: Path, target: Path) -> None:
		fd, temporary_name = tempfile.mkstemp(
			prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
		)
		os.close(fd)
		try:
			os.unlink(temporary_name)
			try:
				os.link(source, temporary_name)
			except OSError:
				shutil.copyfile(source, temporary_name)
			os.replace(temporary_name, target)
			_write_checksum(target)
			signature_path = source.with_name(source.name + ".sig")
			if signature_path.is_file():
				_atomic_write_text(
					target.with_name(target.name + ".sig"),
					signature_path.read_text(encoding="utf-8"),
				)
		finally:
			if os.path.exists(temporary_name):
				os.unlink(temporary_name)

	def _remove_periodic_snapshot(self, entry: dict[str, Any]) -> None:
		relative_path = entry.get("path")
		if not isinstance(relative_path, str):
			raise ValueError("Periodic checkpoint index contains an invalid path")
		path = (self.directory / relative_path).resolve()
		if not path.is_relative_to(self.directory) or path.parent != self.directory / "periodic":
			raise ValueError("Periodic checkpoint index contains an unsafe path")
		for suffix in ("", ".sha256", ".sig"):
			sidecar = path if not suffix else path.with_name(path.name + suffix)
			if sidecar.is_file():
				sidecar.unlink()
