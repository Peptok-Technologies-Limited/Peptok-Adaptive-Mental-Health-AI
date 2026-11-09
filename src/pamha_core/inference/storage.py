from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Protocol


class ArtifactStore(Protocol):
	def resolve(self, reference: str, *, must_exist: bool = True) -> Path: ...


class LocalArtifactStore:
	"""Resolve artifact references beneath a single approved local storage root."""

	def __init__(self, root: Path):
		self.root = root.resolve()
		self.root.mkdir(parents=True, exist_ok=True)

	def resolve(self, reference: str, *, must_exist: bool = True) -> Path:
		if not isinstance(reference, str) or not reference or "\\" in reference:
			raise ValueError("Artifact references must be non-empty, storage-relative POSIX paths")
		posix = PurePosixPath(reference)
		windows = PureWindowsPath(reference)
		if posix.is_absolute() or windows.is_absolute() or windows.drive or ".." in posix.parts:
			raise ValueError("Artifact path must remain within the approved storage root")
		path = self.root.joinpath(*posix.parts).resolve(strict=must_exist)
		try:
			path.relative_to(self.root)
		except ValueError as exc:
			raise ValueError("Artifact path resolves outside the approved storage root") from exc
		if must_exist and not path.is_file() and not path.is_dir():
			raise FileNotFoundError(f"Registered artifact does not exist: {reference}")
		return path


def sha256_file(path: Path) -> str:
	digest = hashlib.sha256()
	with path.open("rb") as stream:
		for block in iter(lambda: stream.read(1024 * 1024), b""):
			digest.update(block)
	return digest.hexdigest()
