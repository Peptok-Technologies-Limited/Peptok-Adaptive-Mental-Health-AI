from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from .engine import GenerationRequest, GenerationResult
from .security import Principal

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_CALLER_ID = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


@dataclass(frozen=True)
class InferenceContext:
	"""Trusted caller context for an already-authenticated inference operation."""

	principal: Principal
	request_id: str
	caller: str
	purpose: str

	def __post_init__(self) -> None:
		if not isinstance(self.principal, Principal):
			raise TypeError("principal must be an authenticated Principal")
		if not isinstance(self.request_id, str) or not _REQUEST_ID.fullmatch(self.request_id):
			raise ValueError("request_id must be a valid opaque correlation reference")
		if not isinstance(self.caller, str) or not _CALLER_ID.fullmatch(self.caller):
			raise ValueError("caller must be a stable snake_case service identifier")
		if not isinstance(self.purpose, str) or not _CALLER_ID.fullmatch(self.purpose):
			raise ValueError("purpose must be a stable snake_case purpose identifier")


class InferenceService(Protocol):
	"""Internal contract shared by model-backed PAMHA capabilities."""

	def generate(
		self, context: InferenceContext, request: GenerationRequest,
	) -> GenerationResult:
		...


__all__ = ["InferenceContext", "InferenceService"]
