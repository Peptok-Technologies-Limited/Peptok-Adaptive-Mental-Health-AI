from __future__ import annotations

from time import perf_counter

import torch

from ..configs import ModelConfig
from ..model import PAMHACore
from .precision import create_grad_scaler, precision_settings


def benchmark_precisions(model_config: ModelConfig, batch_size: int = 4,
						 warmup_steps: int = 3, steps: int = 10) -> list[dict[str, float | int | str]]:
	if not torch.cuda.is_available():
		raise RuntimeError("Precision benchmarking requires a CUDA device")
	if min(batch_size, steps) < 1 or warmup_steps < 0:
		raise ValueError("batch_size and steps must be positive; warmup_steps cannot be negative")
	device = torch.device("cuda")
	initial_model = PAMHACore(model_config)
	initial_state = {key: value.detach().clone() for key, value in initial_model.state_dict().items()}
	inputs = torch.randint(0, model_config.vocab_size,
						   (batch_size, model_config.context_length), device=device)
	targets = torch.randint(0, model_config.vocab_size, inputs.shape, device=device)
	results: list[dict[str, float | int | str]] = []

	for precision in ("fp32", "fp16", "bf16"):
		try:
			dtype, autocast_enabled, scaler_enabled = precision_settings(precision, device)
		except ValueError as exc:
			results.append({"precision": precision, "status": f"skipped: {exc}"})
			continue
		model = PAMHACore(model_config).to(device)
		model.load_state_dict(initial_state)
		optimizer = torch.optim.AdamW(model.parameters(), lr=1e-4)
		scaler = create_grad_scaler(enabled=scaler_enabled)

		def training_step() -> None:
			optimizer.zero_grad(set_to_none=True)
			with torch.autocast("cuda", dtype=dtype, enabled=autocast_enabled):
				_, loss = model(inputs, targets)
			scaler.scale(loss).backward()
			scaler.step(optimizer)
			scaler.update()

		model.train()
		for _ in range(warmup_steps):
			training_step()
		torch.cuda.synchronize(device)
		started = perf_counter()
		for _ in range(steps):
			training_step()
		torch.cuda.synchronize(device)
		elapsed = perf_counter() - started
		results.append({"precision": precision, "status": "ok", "steps": steps,
						"seconds_per_step": elapsed / steps,
						"steps_per_second": steps / elapsed})
		del optimizer, model, scaler
		torch.cuda.empty_cache()
	return results
