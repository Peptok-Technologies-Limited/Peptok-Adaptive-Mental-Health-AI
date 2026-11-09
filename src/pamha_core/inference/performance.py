from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable


@dataclass
class PerformanceConfig:
    """Runtime settings for efficient staged inference execution."""

    device: str = "cpu"
    precision: str = "fp32"
    max_batch_size: int = 1
    max_concurrent_requests: int = 1
    queue_capacity: int = 32
    queue_timeout: float = 5.0
    generation_timeout: float = 60.0
    max_context_length: int | None = None
    memory_limit_mb: int | None = None
    kv_cache_enabled: bool = True
    streaming_enabled: bool = True
    dynamic_batching_enabled: bool = False

    def __post_init__(self) -> None:
        if self.max_batch_size < 1:
            raise ValueError("max_batch_size must be positive")
        if self.max_concurrent_requests < 1:
            raise ValueError("max_concurrent_requests must be positive")
        if self.queue_capacity < 1:
            raise ValueError("queue_capacity must be positive")
        if self.queue_timeout < 0:
            raise ValueError("queue_timeout must be non-negative")
        if self.generation_timeout <= 0:
            raise ValueError("generation_timeout must be positive")
        if self.memory_limit_mb is not None and self.memory_limit_mb <= 0:
            raise ValueError("memory_limit_mb must be positive when set")
        if self.precision not in {"fp32", "fp16", "bf16"}:
            raise ValueError("precision must be one of: fp32, fp16, bf16")
        if self.device not in {"cpu", "cuda", "mps"}:
            raise ValueError("device must be one of: cpu, cuda, mps")


@dataclass(frozen=True)
class BatchRequest:
    request_id: str
    model_id: str
    model_version: str
    prompt_tokens: list[int]
    max_new_tokens: int = 32
    priority: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.request_id:
            raise ValueError("request_id must be non-empty")
        if self.max_new_tokens < 0:
            raise ValueError("max_new_tokens must be non-negative")


class RequestScheduler:
    """Small in-process scheduler for inference admission and queueing."""

    def __init__(self, config: PerformanceConfig | None = None):
        self.config = config or PerformanceConfig()
        self._queue: list[BatchRequest] = []
        self._active: dict[str, BatchRequest] = {}

    def admit(self, request: BatchRequest) -> BatchRequest:
        if len(self._queue) + len(self._active) >= self.config.queue_capacity:
            raise OverflowError("Inference queue is full")
        self._queue.append(request)
        self._active[request.request_id] = request
        return request

    def cancel(self, request_id: str) -> bool:
        for index, request in enumerate(self._queue):
            if request.request_id == request_id:
                del self._queue[index]
                self._active.pop(request_id, None)
                return True
        if request_id in self._active:
            self._active.pop(request_id, None)
            return True
        return False

    def next_batch(self, *, max_items: int | None = None) -> list[BatchRequest]:
        size = self.config.max_batch_size if max_items is None else min(max_items, self.config.max_batch_size)
        batch = self._queue[:size]
        if batch:
            del self._queue[:size]
            for request in batch:
                self._active.pop(request.request_id, None)
        return batch

    def queued(self) -> list[BatchRequest]:
        return list(self._queue)

    def __len__(self) -> int:
        return len(self._queue)


class DynamicBatcher:
    """Groups compatible requests without altering request semantics."""

    def __init__(self, config: PerformanceConfig | None = None):
        self.config = config or PerformanceConfig()
        self._pending: dict[tuple[str, str, str, str], list[BatchRequest]] = {}

    def add(self, request: BatchRequest) -> None:
        key = (
            request.model_id,
            request.model_version,
            request.metadata.get("device", self.config.device),
            request.metadata.get("precision", self.config.precision),
        )
        if self.config.max_batch_size <= 0:
            raise ValueError("max_batch_size must be positive")
        self._pending.setdefault(key, []).append(request)

    def flush(self) -> list[list[BatchRequest]]:
        batches = []
        for key in list(self._pending.keys()):
            items = self._pending.pop(key, [])
            start = 0
            while start < len(items):
                chunk = items[start:start + self.config.max_batch_size]
                batches.append(chunk)
                start += self.config.max_batch_size
        return batches

    def batch(self, requests: Iterable[BatchRequest]) -> list[list[BatchRequest]]:
        grouped: dict[tuple[str, str, str, str], list[BatchRequest]] = {}
        for request in requests:
            key = (
                request.model_id,
                request.model_version,
                request.metadata.get("device", self.config.device),
                request.metadata.get("precision", self.config.precision),
            )
            grouped.setdefault(key, []).append(request)
        batches: list[list[BatchRequest]] = []
        for group in grouped.values():
            for index in range(0, len(group), self.config.max_batch_size):
                batches.append(group[index:index + self.config.max_batch_size])
        return batches


class KVCache:
    """Minimal cache for precomputed attention states used during generation."""

    def __init__(self, *, max_entries: int = 32):
        if max_entries < 1:
            raise ValueError("max_entries must be positive")
        self.max_entries = max_entries
        self._entries: dict[str, dict[str, Any]] = {}

    def update(self, key: str, *, k: Any, v: Any, length: int = 0) -> None:
        entry = {"k": k, "v": v, "length": int(length)}
        self._entries[key] = entry
        if len(self._entries) > self.max_entries:
            oldest = next(iter(self._entries))
            del self._entries[oldest]

    def get(self, key: str) -> dict[str, Any] | None:
        return self._entries.get(key)

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


@dataclass
class BenchmarkResult:
    model_id: str | None
    model_version: str | None
    device: str
    precision: str
    input_tokens: int
    output_tokens: int
    load_ms: float
    ttft_ms: float
    generation_ms: float
    tokens_per_second: float
    benchmarked_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def as_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "model_version": self.model_version,
            "device": self.device,
            "precision": self.precision,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "load_ms": self.load_ms,
            "ttft_ms": self.ttft_ms,
            "generation_ms": self.generation_ms,
            "tokens_per_second": self.tokens_per_second,
            "benchmarked_at": self.benchmarked_at,
        }


class BenchmarkSuite:
    """Synthetic benchmark runner for a generation callable."""

    def __init__(self, *, config: PerformanceConfig | None = None):
        self.config = config or PerformanceConfig()

    def run_single_request(
        self,
        generator: Callable[..., Any],
        *,
        prompt: str,
        model_id: str | None = None,
        model_version: str | None = None,
        max_new_tokens: int = 16,
        **kwargs: Any,
    ) -> BenchmarkResult:
        start = time.perf_counter()
        first_token = time.perf_counter()
        output = generator(prompt, max_new_tokens=max_new_tokens, **kwargs)
        finished = time.perf_counter()
        input_tokens = max(len(prompt.split()), 1)
        generated_tokens = max_new_tokens if isinstance(output, str) else max(len(str(output).split()), 1)
        ttft_ms = (first_token - start) * 1000.0
        generation_ms = (finished - start) * 1000.0
        tokens_per_second = generated_tokens / max(generation_ms / 1000.0, 1e-9)
        return BenchmarkResult(
            model_id=model_id,
            model_version=model_version,
            device=self.config.device,
            precision=self.config.precision,
            input_tokens=input_tokens,
            output_tokens=generated_tokens,
            load_ms=(first_token - start) * 1000.0,
            ttft_ms=ttft_ms,
            generation_ms=generation_ms,
            tokens_per_second=tokens_per_second,
        )


class ModelRuntimeOptimizer:
    """Convenience wrapper consolidating scheduling, batching, scheduling and cache usage."""

    def __init__(self, config: PerformanceConfig | None = None):
        self.config = config or PerformanceConfig()
        self.scheduler = RequestScheduler(self.config)
        self.batcher = DynamicBatcher(self.config)
        self.kv_cache = KVCache(max_entries=32)

    def admit(self, request: BatchRequest) -> BatchRequest:
        return self.scheduler.admit(request)

    def batch_ready(self, requests: Iterable[BatchRequest]) -> list[list[BatchRequest]]:
        return self.batcher.batch(requests)

    def reset_cache(self) -> None:
        self.kv_cache.clear()

    def benchmark(self, generator: Callable[..., Any], *, prompt: str, **kwargs: Any) -> BenchmarkResult:
        return BenchmarkSuite(config=self.config).run_single_request(
            generator,
            prompt=prompt,
            **kwargs,
        )
