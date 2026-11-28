from __future__ import annotations

import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import torch

from .manager import ModelManager


class GenerationError(ValueError):
    """Raised when a generation request cannot be satisfied by the runtime."""


@dataclass
class GenerationOptions:
    max_new_tokens: int = 32
    temperature: float = 1.0
    top_k: int | None = None
    top_p: float = 1.0
    repetition_penalty: float = 1.0
    stop_ids: tuple[int, ...] = ()
    eos_id: int | None = None
    seed: int | None = None
    deterministic: bool = False
    greedy: bool = False

    def __post_init__(self) -> None:
        if self.max_new_tokens < 0:
            raise GenerationError("max_new_tokens must be non-negative")
        if self.temperature <= 0:
            raise GenerationError("temperature must be positive")
        if self.top_k is not None and self.top_k < 1:
            raise GenerationError("top_k must be positive when specified")
        if not 0.0 < self.top_p <= 1.0:
            raise GenerationError("top_p must be in the range (0, 1]")
        if self.repetition_penalty <= 0:
            raise GenerationError("repetition_penalty must be positive")
        self.stop_ids = tuple(int(token_id) for token_id in self.stop_ids)


@dataclass
class GenerationResult:
    text: str
    prompt: str
    prompt_tokens: list[int]
    generated_tokens: list[int]
    model_id: str | None = None
    model_version: str | None = None
    stopped_early: bool = False
    completion_text: str | None = None

    @property
    def total_tokens(self) -> int:
        return len(self.prompt_tokens) + len(self.generated_tokens)

    @property
    def generated_text(self) -> str:
        return self.text

    @property
    def all_tokens(self) -> list[int]:
        return self.prompt_tokens + self.generated_tokens

    @property
    def input_tokens(self) -> list[int]:
        return list(self.prompt_tokens)


@dataclass
class GenerationRequest:
    prompt: str
    model_id: str | None = None
    model_version: str | None = None
    options: GenerationOptions = field(default_factory=GenerationOptions)

    def __post_init__(self) -> None:
        if not isinstance(self.prompt, str):
            raise TypeError("prompt must be a string")


class ModelResolver:
    def __init__(self, manager: ModelManager):
        if manager is None:
            raise ValueError("manager is required for registry-backed generation")
        self.manager = manager

    def resolve(self, model_id: str, model_version: str):
        if not model_id or not model_version:
            raise ValueError("model_id and model_version are required")
        return self.manager.load(model_id, model_version)


class InputProcessor:
    @staticmethod
    def validate_prompt(prompt: str) -> str:
        if not isinstance(prompt, str):
            raise TypeError("prompt must be a string")
        return prompt

    @staticmethod
    def prepare_tokens(tokenizer: Any, prompt: str, *, context_length: int | None = None) -> list[int]:
        token_ids = tokenizer.encode(prompt, add_bos=True, add_eos=False)
        if context_length is not None and len(token_ids) > context_length:
            raise GenerationError(
                f"Prompt uses {len(token_ids)} tokens; model context limit is {context_length}"
            )
        return token_ids


class TokenizerAdapter:
    def __init__(self, tokenizer: Any):
        self.tokenizer = tokenizer

    def encode(self, prompt: str, *, add_bos: bool = True, add_eos: bool = False) -> list[int]:
        return self.tokenizer.encode(prompt, add_bos=add_bos, add_eos=add_eos)

    def decode(self, token_ids: Iterable[int]) -> str:
        return self.tokenizer.decode(list(token_ids))

    @property
    def eos_id(self) -> int | None:
        metadata = self.tokenizer.metadata()
        return metadata.get("eos_id")


class ContextWindowManager:
    @staticmethod
    def prepare_sequence(token_ids: list[int], context_length: int) -> list[int]:
        if not token_ids:
            raise GenerationError("Prompt token sequence is empty")
        if len(token_ids) > context_length:
            raise GenerationError(
                f"Prompt uses {len(token_ids)} tokens; model context limit is {context_length}"
            )
        return token_ids[-context_length:]


class ModelExecutor:
    @staticmethod
    def forward(model: torch.nn.Module, tokens: torch.Tensor, *, context_length: int) -> torch.Tensor:
        with torch.inference_mode():
            logits, _ = model(tokens[:, -context_length:])
        if logits.ndim != 3:
            raise GenerationError("Model forward pass did not produce 3D logits")
        if logits.shape[0] != tokens.shape[0]:
            raise GenerationError("Batch dimension mismatch in model output")
        if not torch.isfinite(logits).all().item():
            raise GenerationError("Model forward pass produced non-finite logits")
        return logits

    @staticmethod
    def next_logits(logits: torch.Tensor, sequence: torch.Tensor, options: GenerationOptions) -> torch.Tensor:
        next_logits = logits[:, -1, :] / options.temperature
        if not torch.isfinite(next_logits).all().item():
            raise GenerationError("Token logits are not finite after temperature scaling")

        if options.repetition_penalty != 1.0:
            seen = set(int(token_id) for token_id in sequence[0].tolist())
            for token_id in seen:
                if token_id < next_logits.shape[-1]:
                    value = next_logits[0, token_id]
                    next_logits[0, token_id] = value / options.repetition_penalty if value > 0 else value * options.repetition_penalty

        if options.top_k is not None:
            k = min(int(options.top_k), next_logits.shape[-1])
            threshold = torch.topk(next_logits, k=k).values[:, -1]
            next_logits = next_logits.masked_fill(next_logits < threshold.unsqueeze(-1), float("-inf"))

        if options.top_p < 1.0:
            sorted_logits, sorted_indices = torch.sort(next_logits, descending=True)
            probs = torch.softmax(sorted_logits, dim=-1)
            cumulative = torch.cumsum(probs, dim=-1)
            keep = cumulative <= options.top_p
            if not keep.any():
                keep[..., 0] = True
            filtered = torch.full_like(sorted_logits, float("-inf"))
            filtered[keep] = sorted_logits[keep]
            next_logits = torch.full_like(next_logits, float("-inf")).scatter_(1, sorted_indices, filtered)

        if not torch.isfinite(next_logits).any().item():
            raise GenerationError("All next-token candidates were filtered out during decoding")
        return next_logits

    @staticmethod
    def sample(
        next_logits: torch.Tensor,
        *,
        greedy: bool = False,
        generator: torch.Generator | None = None,
    ) -> torch.Tensor:
        if greedy:
            return torch.argmax(next_logits, dim=-1, keepdim=True)
        probs = torch.softmax(next_logits, dim=-1)
        if not torch.isfinite(probs).all().item():
            raise GenerationError("Probability distribution for next token is invalid")
        return torch.multinomial(probs, num_samples=1, generator=generator)


class GenerationController:
    def __init__(
        self,
        manager: ModelManager | None = None,
        *,
        device: str = "cpu",
        precision: str = "fp32",
    ):
        self.manager = manager
        self.device = device
        self.precision = precision

    def run(
        self,
        prompt: str,
        *,
        model_id: str | None = None,
        model_version: str | None = None,
        options: GenerationOptions | None = None,
        manager: ModelManager | None = None,
        device: str | None = None,
        precision: str | None = None,
    ) -> GenerationResult:
        if model_id is None or model_version is None:
            raise ValueError("Generation requires both model_id and model_version")
        effective_manager = manager or self.manager
        if effective_manager is None:
            raise ValueError("A model manager is required to generate from a registered model")
        effective_manager.load(
            model_id,
            model_version,
            device=device or self.device,
            precision=precision or self.precision,
        )
        with effective_manager.lease(model_id, model_version) as loaded:
            return self._generate_from_loaded(loaded, prompt, options or GenerationOptions())

    def _generate_from_loaded(
        self,
        loaded_model: Any,
        prompt: str,
        options: GenerationOptions,
    ) -> GenerationResult:
        InputProcessor.validate_prompt(prompt)
        tokenizer = TokenizerAdapter(loaded_model.tokenizer)
        metadata = loaded_model.tokenizer.metadata()

        token_ids = InputProcessor.prepare_tokens(
            loaded_model.tokenizer,
            prompt,
            context_length=loaded_model.manifest.get("context_length"),
        )
        eos_id = options.eos_id if options.eos_id is not None else metadata.get("eos_id")
        stop_ids = set(options.stop_ids)
        if eos_id is not None:
            stop_ids.add(int(eos_id))

        generator = torch.Generator(device=loaded_model.device)
        generator.manual_seed(
            options.seed if options.seed is not None else secrets.randbits(63),
        )

        model = loaded_model.model.to(loaded_model.device)
        model.eval()
        tokens = torch.tensor([token_ids], dtype=torch.long, device=loaded_model.device)
        generated = []

        for _ in range(max(0, options.max_new_tokens)):
            logits = ModelExecutor.forward(model, tokens, context_length=loaded_model.manifest["context_length"])
            next_logits = ModelExecutor.next_logits(logits, tokens, options)
            next_token = ModelExecutor.sample(
                next_logits,
                greedy=options.greedy or options.temperature == 0,
                generator=generator,
            )
            token_id = int(next_token[0, 0].item())
            tokens = torch.cat((tokens, next_token), dim=1)
            generated.append(token_id)
            if token_id in stop_ids:
                break

        final_text = tokenizer.decode(tokens[0].tolist())
        return GenerationResult(
            text=final_text,
            prompt=prompt,
            prompt_tokens=list(tokens[0].tolist()[:-len(generated)] if generated else list(tokens[0].tolist())),
            generated_tokens=generated,
            model_id=loaded_model.manifest.get("model_id"),
            model_version=loaded_model.manifest.get("model_version"),
            stopped_early=bool(generated and generated[-1] in stop_ids),
            completion_text=tokenizer.decode(generated),
        )


class GenerationEngine(GenerationController):
    """Compatible stage-3 generation layer for registry-backed models."""

    def generate(
        self,
        prompt: str,
        *,
        model_id: str | None = None,
        model_version: str | None = None,
        manager: ModelManager | None = None,
        options: GenerationOptions | None = None,
    ) -> GenerationResult:
        if model_id is None or model_version is None:
            raise ValueError("Generation requires both model_id and model_version")
        return self.run(
            prompt,
            model_id=model_id,
            model_version=model_version,
            options=options,
            manager=manager,
        )
