from __future__ import annotations

import math

import torch
import torch.nn.functional as F
from torch import nn
from torch.utils.checkpoint import checkpoint

from ...configs import ModelConfig
from ..embeddings import create_position_embedding, create_token_embedding


class RMSNorm(nn.Module):
	def __init__(self, width: int, eps: float = 1e-5):
		super().__init__()
		self.weight = nn.Parameter(torch.empty(width))
		self.eps = eps

	def forward(self, x: torch.Tensor) -> torch.Tensor:
		scale = torch.rsqrt(x.float().pow(2).mean(dim=-1, keepdim=True) + self.eps)
		return x * scale.to(dtype=x.dtype) * self.weight


def _normalization(config: ModelConfig) -> nn.Module:
	if config.normalization == "rmsnorm":
		return RMSNorm(config.width)
	return nn.LayerNorm(config.width)


def _activation(name: str) -> nn.Module:
	if name == "relu":
		return nn.ReLU()
	if name == "silu":
		return nn.SiLU()
	return nn.GELU()


class CausalAttention(nn.Module):
	def __init__(self, config: ModelConfig):
		super().__init__()
		self.heads = config.heads
		self.head_dim = config.width // config.heads
		self.rotary = config.positional_encoding == "rotary"
		self.qkv = nn.Linear(config.width, 3 * config.width, bias=False)
		self.proj = nn.Linear(config.width, config.width, bias=False)
		self.dropout = config.dropout

	@staticmethod
	def _apply_rotary(x: torch.Tensor) -> torch.Tensor:
		_, _, length, head_dim = x.shape
		frequencies = torch.arange(0, head_dim, 2, device=x.device, dtype=torch.float32)
		inverse_frequencies = 1.0 / (10000 ** (frequencies / head_dim))
		positions = torch.arange(length, device=x.device, dtype=torch.float32)
		angles = torch.outer(positions, inverse_frequencies)
		cosine = angles.cos().to(dtype=x.dtype)[None, None, :, :]
		sine = angles.sin().to(dtype=x.dtype)[None, None, :, :]
		pairs = x.reshape(*x.shape[:-1], head_dim // 2, 2)
		even, odd = pairs.unbind(dim=-1)
		rotated = torch.stack((even * cosine - odd * sine, even * sine + odd * cosine), dim=-1)
		return rotated.flatten(start_dim=-2)

	def forward(self, x: torch.Tensor) -> torch.Tensor:
		batch_size, length, width = x.shape
		q, k, v = self.qkv(x).chunk(3, dim=-1)
		shape = (batch_size, length, self.heads, self.head_dim)
		q, k, v = (part.view(shape).transpose(1, 2) for part in (q, k, v))
		if self.rotary:
			q, k = self._apply_rotary(q), self._apply_rotary(k)
		output = F.scaled_dot_product_attention(
			q, k, v, is_causal=True, dropout_p=self.dropout if self.training else 0.0)
		output = output.transpose(1, 2).contiguous().view(batch_size, length, width)
		return self.proj(output)


class Block(nn.Module):
	def __init__(self, config: ModelConfig):
		super().__init__()
		self.ln1 = _normalization(config)
		self.ln2 = _normalization(config)
		self.attn = CausalAttention(config)
		self.ff = nn.Sequential(
			nn.Linear(config.width, config.resolved_feed_forward_dim),
			_activation(config.activation),
			nn.Linear(config.resolved_feed_forward_dim, config.width),
			nn.Dropout(config.dropout),
		)

	def forward(self, x: torch.Tensor) -> torch.Tensor:
		x = x + self.attn(self.ln1(x))
		return x + self.ff(self.ln2(x))


class PAMHACore(nn.Module):
	"""Randomly initialized decoder-only Transformer for autoregressive language modeling."""

	def __init__(self, config: ModelConfig):
		super().__init__()
		self.config = config
		self.activation_checkpointing = False
		self.token_embedding = create_token_embedding(config.vocab_size, config.width)
		self.position_embedding = (
			create_position_embedding(config.context_length, config.width)
			if config.positional_encoding == "learned" else None
		)
		self.dropout = nn.Dropout(config.dropout)
		self.blocks = nn.ModuleList(Block(config) for _ in range(config.layers))
		self.norm = _normalization(config)
		self.lm_head = nn.Linear(config.width, config.vocab_size, bias=False)
		self.lm_head.weight = self.token_embedding.weight
		self.initialize_parameters()

	def initialize_parameters(self) -> None:
		"""Initialize every distinct trainable parameter without pretrained state."""
		with torch.no_grad():
			for name, parameter in self.named_parameters():
				if name.endswith(".bias"):
					nn.init.zeros_(parameter)
				elif name.endswith((".ln1.weight", ".ln2.weight")) or name == "norm.weight":
					nn.init.normal_(parameter, mean=1.0, std=0.02)
				else:
					std = 0.02
					if name.endswith((".attn.proj.weight", ".ff.2.weight")):
						std /= math.sqrt(2 * self.config.layers)
					nn.init.normal_(parameter, mean=0.0, std=std)

	def forward(self, tokens: torch.Tensor, targets: torch.Tensor | None = None):
		if tokens.ndim != 2:
			raise ValueError("tokens must have shape (batch, sequence)")
		_, length = tokens.shape
		if length > self.config.context_length:
			raise ValueError("sequence exceeds configured context_length")
		positions = torch.arange(length, device=tokens.device)
		x = self.token_embedding(tokens)
		if self.position_embedding is not None:
			x = x + self.position_embedding(positions)
		x = self.dropout(x)
		for block in self.blocks:
			if self.activation_checkpointing and self.training and x.requires_grad:
				x = checkpoint(block, x, use_reentrant=False)
			else:
				x = block(x)
		logits = self.lm_head(self.norm(x))
		loss = None
		if targets is not None:
			if targets.shape != tokens.shape:
				raise ValueError("targets must have the same shape as tokens")
			loss = F.cross_entropy(logits.reshape(-1, logits.size(-1)), targets.reshape(-1))
		return logits, loss
