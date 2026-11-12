from __future__ import annotations

import torch

from ...model import PAMHACore


def get_batch(tokens: torch.Tensor, batch_size: int, model: PAMHACore,
			  device: torch.device) -> tuple[torch.Tensor, torch.Tensor]:
	context = model.config.context_length
	if batch_size < 1:
		raise ValueError("batch_size must be positive")
	if tokens.ndim != 1 or len(tokens) <= context:
		raise ValueError("token stream must contain more tokens than context_length")
	starts = torch.randint(0, len(tokens) - context, (batch_size,))
	x = torch.stack([tokens[start:start + context] for start in starts])
	y = torch.stack([tokens[start + 1:start + context + 1] for start in starts])
	return x.to(device), y.to(device)


@torch.no_grad()
def evaluate(model: PAMHACore, tokens: torch.Tensor, batch_size: int,
			 device: torch.device, batches: int = 20) -> float:
	if batches < 1:
		raise ValueError("batches must be positive")
	was_training = model.training
	model.eval()
	try:
		losses = []
		for _ in range(batches):
			x, y = get_batch(tokens, batch_size, model, device)
			_, loss = model(x, y)
			losses.append(loss.item())
		return sum(losses) / len(losses)
	finally:
		model.train(was_training)