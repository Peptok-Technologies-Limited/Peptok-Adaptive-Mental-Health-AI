"""Factories for token and positional embeddings."""

from torch import nn


def create_token_embedding(vocab_size: int, width: int) -> nn.Embedding:
	return nn.Embedding(vocab_size, width)


def create_position_embedding(context_length: int, width: int) -> nn.Embedding:
	return nn.Embedding(context_length, width)


__all__ = ["create_position_embedding", "create_token_embedding"]
