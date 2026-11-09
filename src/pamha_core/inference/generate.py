from __future__ import annotations

from pathlib import Path

import torch
import torch.nn.functional as F

from ..configs import ModelConfig
from ..model import PAMHACore
from ..tokenizer import load_tokenizer
from .engine import (
	GenerationEngine,
	GenerationError,
	GenerationOptions,
	GenerationResult,
)

__all__ = ["generate", "GenerationEngine", "GenerationOptions", "GenerationResult", "GenerationError"]


@torch.no_grad()
def generate(
	model_dir: Path | str | None = None,
	prompt: str = "",
	max_new_tokens: int = 100,
	temperature: float = 0.8,
	top_k: int | None = None,
	top_p: float = 1.0,
	repetition_penalty: float = 1.0,
	device: torch.device | None = None,
	*,
	manager=None,
	model_id: str | None = None,
	model_version: str | None = None,
	options: GenerationOptions | None = None,
	return_result: bool = False,
) -> str | GenerationResult:
	if manager is not None or model_id is not None or model_version is not None:
		if model_id is None or model_version is None:
			raise ValueError("model_id and model_version are required when using registry generation")
		if options is None:
			options = GenerationOptions(
				max_new_tokens=max_new_tokens,
				temperature=temperature,
				top_k=top_k,
				top_p=top_p,
				repetition_penalty=repetition_penalty,
			)
		result = GenerationEngine(manager).generate(
			prompt,
			model_id=model_id,
			model_version=model_version,
			manager=manager,
			options=options,
		)
		return result if return_result else result.text

	if model_dir is None:
		raise ValueError("model_dir is required for local generation")
	if max_new_tokens < 0 or temperature <= 0 or not 0 < top_p <= 1:
		raise ValueError("max_new_tokens must be non-negative, temperature positive, and top_p in (0, 1]")
	if top_k is not None and top_k < 1:
		raise ValueError("top_k must be positive")
	if repetition_penalty <= 0:
		raise ValueError("repetition_penalty must be positive")
	model_dir = Path(model_dir).resolve()
	checkpoint = torch.load(model_dir / "checkpoint.pt", map_location="cpu", weights_only=True)
	config = ModelConfig(**checkpoint["config"])
	model = PAMHACore(config)
	model.load_state_dict(checkpoint["model"])
	tokenizer = load_tokenizer(model_dir)
	metadata = tokenizer.metadata()
	if metadata["vocab_size"] != config.vocab_size:
		raise ValueError("Tokenizer vocabulary does not match checkpoint model")
	encoded = tokenizer.encode(prompt, add_bos=True, add_eos=False)
	if len(encoded) > config.context_length:
		raise ValueError(f"Prompt is {len(encoded)} tokens; model context limit is {config.context_length}")
	if not encoded:
		encoded = [metadata["bos_id"]]
	device = device or torch.device("cuda" if torch.cuda.is_available() else "cpu")
	model.to(device).eval()
	tokens = torch.tensor([encoded], dtype=torch.long, device=device)
	for _ in range(max_new_tokens):
		logits, _ = model(tokens[:, -config.context_length:])
		next_logits = logits[:, -1, :] / temperature
		if repetition_penalty != 1.0:
			for token_id in set(tokens[0].tolist()):
				value = next_logits[0, token_id]
				next_logits[0, token_id] = value * repetition_penalty if value < 0 else value / repetition_penalty
		if top_k is not None and top_k < next_logits.shape[-1]:
			threshold = torch.topk(next_logits, top_k).values[:, -1, None]
			next_logits = next_logits.masked_fill(next_logits < threshold, float("-inf"))
		if top_p < 1.0:
			sorted_logits, sorted_indices = torch.sort(next_logits, descending=True)
			cumulative = torch.cumsum(F.softmax(sorted_logits, dim=-1), dim=-1)
			remove = cumulative - F.softmax(sorted_logits, dim=-1) >= top_p
			sorted_logits[remove] = float("-inf")
			next_logits = torch.full_like(next_logits, float("-inf")).scatter(1, sorted_indices, sorted_logits)
		next_token = torch.multinomial(F.softmax(next_logits, dim=-1), num_samples=1)
		tokens = torch.cat((tokens, next_token), dim=1)
		if metadata["eos_id"] is not None and next_token.item() == metadata["eos_id"]:
			break
	return tokenizer.decode(tokens[0].tolist())