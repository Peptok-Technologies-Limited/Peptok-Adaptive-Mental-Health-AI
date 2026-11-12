from __future__ import annotations

from typing import Any

import torch


def create_grad_scaler(*, enabled: bool) -> Any:
	amp = getattr(torch, "amp", None)
	if amp is not None and hasattr(amp, "GradScaler"):
		return amp.GradScaler("cuda", enabled=enabled)
	return torch.cuda.amp.GradScaler(enabled=enabled)


def precision_settings(precision: str, device: torch.device) -> tuple[torch.dtype, bool, bool]:
	if precision == "fp32":
		return torch.float32, False, False
	if precision not in ("fp16", "bf16"):
		raise ValueError("precision must be one of: fp32, fp16, bf16")
	if device.type != "cuda":
		raise ValueError(f"{precision} training requires a CUDA device; use fp32 on {device.type}")
	if precision == "bf16":
		if not hasattr(torch.cuda, "is_bf16_supported") or not torch.cuda.is_bf16_supported():
			raise ValueError("bf16 training requires a CUDA device with bfloat16 support")
		return torch.bfloat16, True, False
	return torch.float16, True, True


def resolve_precision_settings(
	precision: str, device: torch.device, fallback: str = "fp32",
) -> tuple[torch.dtype, bool, bool, str]:
	if fallback not in ("fp32", "error"):
		raise ValueError("precision fallback must be 'fp32' or 'error'")
	try:
		dtype, autocast_enabled, scaler_enabled = precision_settings(precision, device)
		return dtype, autocast_enabled, scaler_enabled, precision
	except ValueError:
		if precision not in ("fp16", "bf16") or fallback == "error":
			raise
		return torch.float32, False, False, "fp32"
