from __future__ import annotations

import os
import random
import tempfile
from pathlib import Path
from typing import Any

import torch


def capture_rng_state() -> dict[str, Any]:
	state: dict[str, Any] = {"python": random.getstate(), "torch": torch.get_rng_state()}
	if torch.cuda.is_available():
		state["cuda"] = torch.cuda.get_rng_state_all()
	return state


def restore_rng_state(state: dict[str, Any]) -> None:
	random.setstate(state["python"])
	torch.set_rng_state(state["torch"])
	if "cuda" in state and torch.cuda.is_available():
		torch.cuda.set_rng_state_all(state["cuda"])


def save_checkpoint(path: Path, model: torch.nn.Module, optimizer: torch.optim.Optimizer,
					 scaler: Any, step: int, identity: str, run_manifest: dict[str, Any],
					 seed: int, training_state: dict[str, Any] | None = None) -> None:
	path.parent.mkdir(parents=True, exist_ok=True)
	checkpoint = {
		"format_version": 1, "model": model.state_dict(), "config": model.config.__dict__,
		"optimizer": optimizer.state_dict(), "scaler": scaler.state_dict(), "step": step,
		"seed": seed, "identity": identity, "run_manifest": run_manifest,
		"rng": capture_rng_state(), "training_state": training_state or {},
	}
	fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
	os.close(fd)
	try:
		torch.save(checkpoint, temp_name)
		os.replace(temp_name, path)
	finally:
		if os.path.exists(temp_name):
			os.unlink(temp_name)


def load_checkpoint(path: Path, expected_identity: str, model: torch.nn.Module,
					optimizer: torch.optim.Optimizer, scaler: Any,
					device: torch.device, *, return_training_state: bool = False,
					) -> int | tuple[int, dict[str, Any]]:
	checkpoint = torch.load(path, map_location=device, weights_only=False)
	if checkpoint.get("format_version") != 1:
		raise ValueError("Unsupported checkpoint format")
	if checkpoint.get("identity") != expected_identity:
		raise ValueError("Checkpoint data/config identity does not match this run")
	model.load_state_dict(checkpoint["model"])
	optimizer.load_state_dict(checkpoint["optimizer"])
	scaler.load_state_dict(checkpoint["scaler"])
	restore_rng_state(checkpoint["rng"])
	if return_training_state:
		return int(checkpoint["step"]), checkpoint.get("training_state", {})
	return int(checkpoint["step"])