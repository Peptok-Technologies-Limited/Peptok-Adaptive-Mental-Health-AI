from __future__ import annotations

from pathlib import Path
from typing import Any


class SentenceTransformerProvider:
	"""Optional adapter for an operator-supplied, locally stored embedding model."""

	def __init__(self, model_path: str | Path, *, model_version: str, device: str = "cpu"):
		path = Path(model_path)
		if not path.is_dir():
			raise FileNotFoundError(f"Embedding model directory does not exist: {path}")
		if not isinstance(model_version, str) or not model_version.strip():
			raise ValueError("An operator-assigned embedding model version is required")
		try:
			from sentence_transformers import SentenceTransformer
		except ImportError as exc:
			raise RuntimeError(
				"Install pamha-core[knowledge] and provide an approved local model"
			) from exc
		self.model_id = path.name
		self.model_version = model_version
		self._model: Any = SentenceTransformer(
			str(path), device=device, local_files_only=True, trust_remote_code=False,
		)

	def encode(self, texts: list[str]) -> list[list[float]]:
		if any(not isinstance(text, str) or not text.strip() for text in texts):
			raise ValueError("Embedding inputs must be non-empty strings")
		vectors = self._model.encode(
			texts, convert_to_numpy=True, normalize_embeddings=True, show_progress_bar=False,
		)
		return [[float(value) for value in vector] for vector in vectors]
