from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path

from pamha_core.data.mesh import (
	build_mesh_term_candidate,
	download_mesh_descriptor_candidate,
)


def _write_new_json(path: Path, value: dict[str, object]) -> None:
	path.parent.mkdir(parents=True, exist_ok=True)
	if path.exists():
		raise FileExistsError(f"Refusing to overwrite acquisition manifest: {path}")
	temporary: Path | None = None
	try:
		with tempfile.NamedTemporaryFile(
			mode="w", encoding="utf-8", dir=path.parent, delete=False,
			prefix=f".{path.name}.",
		) as stream:
			temporary = Path(stream.name)
			json.dump(value, stream, ensure_ascii=False, indent=2)
			stream.write("\n")
			stream.flush()
			os.fsync(stream.fileno())
		if temporary is None:
			raise RuntimeError("Acquisition manifest staging file was not created")
		os.replace(temporary, path)
	except Exception:
		if temporary is not None:
			temporary.unlink(missing_ok=True)
		raise


def main() -> None:
	parser = argparse.ArgumentParser(
		description="Acquire and extract a pinned NLM MeSH term candidate; never mark it training-approved")
	parser.add_argument(
		"--raw-dir",
		type=Path,
		default=Path("data/raw/candidates/nlm-mesh/2026"),
		help="Git-ignored directory for the original compressed source and download manifest",
	)
	parser.add_argument(
		"--candidate",
		type=Path,
		default=Path("data/quarantine/candidates/nlm-mesh/2026/mesh-terms-candidate.json"),
		help="Git-ignored quarantine destination for extracted terms",
	)
	args = parser.parse_args()

	source_path, download_manifest = download_mesh_descriptor_candidate(args.raw_dir)
	_write_new_json(args.raw_dir / "download_manifest.json", download_manifest)
	candidate_report = build_mesh_term_candidate(source_path, args.candidate)
	print(json.dumps({
		"download": download_manifest,
		"candidate": candidate_report,
	}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
	main()
