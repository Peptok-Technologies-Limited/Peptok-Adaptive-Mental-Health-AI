from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F

from ..configs import ModelConfig


class CausalAttention(nn.Module):
	def __init__(self, config: ModelConfig):
		super().__init__()
		self.heads = config.heads
		self.head_dim = config.width // config.heads
		self.qkv = nn.Linear(config.width, 3 * config.width, bias=False)
		self.proj = nn.Linear(config.width, config.width, bias=False)
		self.dropout = config.dropout

	def forward(self, x: torch.Tensor) -> torch.Tensor:
		batch_size, length, width = x.shape
		q, k, v = self.qkv(x).chunk(3, dim=-1)
		shape = (batch_size, length, self.heads, self.head_dim)
		q, k, v = (part.view(shape).transpose(1, 2) for part in (q, k, v))
		output = F.scaled_dot_product_attention(
			q, k, v, is_causal=True, dropout_p=self.dropout if self.training else 0.0)
		return self.proj(output.transpose(1, 2).contiguous().view(batch_size, length, width))


class Block(nn.Module):
	def __init__(self, config: ModelConfig):
		super().__init__()
		self.ln1 = nn.LayerNorm(config.width)
		self.ln2 = nn.LayerNorm(config.width)
		self.attn = CausalAttention(config)
		self.ff = nn.Sequential(
			nn.Linear(config.width, 4 * config.width), nn.GELU(),
			nn.Linear(4 * config.width, config.width), nn.Dropout(config.dropout))

	def forward(self, x: torch.Tensor) -> torch.Tensor:
		x = x + self.attn(self.ln1(x))
		return x + self.ff(self.ln2(x))


class PAMHACore(nn.Module):
	"""Decoder-only Transformer with learned position embeddings."""
	def __init__(self, config: ModelConfig):
		super().__init__()
		self.config = config
		self.token_embedding = nn.Embedding(config.vocab_size, config.width)
		self.position_embedding = nn.Embedding(config.context_length, config.width)
		self.dropout = nn.Dropout(config.dropout)
		self.blocks = nn.ModuleList(Block(config) for _ in range(config.layers))
		self.norm = nn.LayerNorm(config.width)
		self.lm_head = nn.Linear(config.width, config.vocab_size, bias=False)
		self.lm_head.weight = self.token_embedding.weight
		self.apply(self._init_weights)

	@staticmethod
	def _init_weights(module: nn.Module) -> None:
		if isinstance(module, nn.Linear):
			nn.init.normal_(module.weight, mean=0.0, std=0.02)
			if module.bias is not None:
				nn.init.zeros_(module.bias)
		elif isinstance(module, nn.Embedding):
			nn.init.normal_(module.weight, mean=0.0, std=0.02)

	def forward(self, tokens: torch.Tensor, targets: torch.Tensor | None = None):
		_, length = tokens.shape
		if length > self.config.context_length:
			raise ValueError("sequence exceeds configured context_length")
		positions = torch.arange(length, device=tokens.device)
		x = self.dropout(self.token_embedding(tokens) + self.position_embedding(positions))
		for block in self.blocks:
			x = block(x)
		logits = self.lm_head(self.norm(x))
		loss = None
		if targets is not None:
			loss = F.cross_entropy(logits.reshape(-1, logits.size(-1)), targets.reshape(-1))
		return logits, loss