from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import tempfile
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO
from urllib.request import HTTPRedirectHandler, Request, build_opener

from defusedxml import ElementTree as ET

MESH_DESCRIPTOR_URL = (
	"https://nlmpubs.nlm.nih.gov/projects/mesh/MESH_FILES/xmlmesh/desc2026.gz")
MESH_DESCRIPTOR_RELEASE = "2026 production year"
MESH_DESCRIPTOR_EXPECTED_BYTES = 16_812_612
MESH_TERMS_AND_CONDITIONS_URL = (
	"https://www.nlm.nih.gov/databases/download/terms_and_conditions.html")


def _sha256_file(path: Path) -> str:
	digest = hashlib.sha256()
	with path.open("rb") as stream:
		for chunk in iter(lambda: stream.read(1024 * 1024), b""):
			digest.update(chunk)
	return digest.hexdigest()


class _NoRedirectHandler(HTTPRedirectHandler):
	def redirect_request(self, req, fp, code, msg, headers, newurl):
		return None


def _local_name(tag: str) -> str:
	return tag.rsplit("}", 1)[-1]


def _direct_text(element: ET.Element, child_name: str) -> str | None:
	for child in element:
		if _local_name(child.tag) == child_name:
			return "".join(child.itertext()).strip()
	return None


def _descriptor_terms(stream: BinaryIO) -> Iterator[str]:
	for _, element in ET.iterparse(stream, events=("end",)):
		if _local_name(element.tag) != "DescriptorRecord":
			continue
		preferred_name = None
		terms: list[str] = []
		for node in element.iter():
			name = _local_name(node.tag)
			if name == "DescriptorName":
				preferred_name = _direct_text(node, "String")
			elif name == "Term":
				term = _direct_text(node, "String")
				if term:
					terms.append(term)
		if preferred_name:
			terms.append(preferred_name)
		yield from terms
		element.clear()


def build_mesh_term_candidate(source_path: Path, output_path: Path) -> dict[str, object]:
	"""Extract unique MeSH descriptor terms to a pending, non-training candidate."""
	source_path = source_path.resolve(strict=True)
	if not source_path.is_file():
		raise ValueError("MeSH input must be a regular file")
	unique_terms: dict[str, str] = {}
	with (
		gzip.open(source_path, "rb")
		if source_path.suffix.casefold() == ".gz"
		else source_path.open("rb")
	) as stream:
		for term in _descriptor_terms(stream):
			normalized = " ".join(term.split())
			if normalized:
				unique_terms.setdefault(normalized.casefold(), normalized)
	terms = sorted(unique_terms.values(), key=str.casefold)
	if not terms:
		raise ValueError("No MeSH descriptor terms were extracted")

	terms_sha256 = hashlib.sha256(
		json.dumps(terms, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
	).hexdigest()
	source_sha256 = _sha256_file(source_path)
	candidate = {
		"schema_version": 1,
		"term_count": len(terms),
		"terms_sha256": terms_sha256,
		"terms": terms,
		"source": {
			"name": "Medical Subject Headings (MeSH) descriptors",
			"url": MESH_DESCRIPTOR_URL,
			"version": MESH_DESCRIPTOR_RELEASE,
			"license": "NLM Terms and Conditions; legal/reuse review pending",
			"terms_url": MESH_TERMS_AND_CONDITIONS_URL,
			"source_file_sha256": source_sha256,
			"review_status": "pending",
			"reviewer": "",
			"evidence_ref": "",
			"evidence_sha256": "",
			"attribution": "Courtesy of the U.S. National Library of Medicine",
			"non_endorsement": True,
			"training_eligible": False,
		},
	}
	output_path = output_path.resolve()
	output_path.parent.mkdir(parents=True, exist_ok=True)
	if output_path.exists():
		raise FileExistsError(f"Refusing to overwrite MeSH candidate: {output_path}")
	temporary_path: Path | None = None
	try:
		with tempfile.NamedTemporaryFile(
			mode="w", encoding="utf-8", dir=output_path.parent, delete=False,
			prefix=f".{output_path.name}.",
		) as stream:
			temporary_path = Path(stream.name)
			json.dump(candidate, stream, ensure_ascii=False, indent=2)
			stream.write("\n")
			stream.flush()
			os.fsync(stream.fileno())
		if temporary_path is None:
			raise RuntimeError("MeSH candidate staging file was not created")
		os.replace(temporary_path, output_path)
	except Exception:
		if temporary_path is not None:
			temporary_path.unlink(missing_ok=True)
		raise
	return {
		"status": "pending_rights_review",
		"term_count": len(terms),
		"terms_sha256": terms_sha256,
		"source_file_sha256": source_sha256,
		"candidate_path": str(output_path),
	}


def download_mesh_descriptor_candidate(output_dir: Path) -> tuple[Path, dict[str, object]]:
	"""Resume a pinned NLM MeSH descriptor download and verify its published size."""

	output_dir = output_dir.resolve()
	output_dir.mkdir(parents=True, exist_ok=True)
	target = output_dir / "desc2026.gz"
	partial = output_dir / "desc2026.gz.partial"
	if target.exists():
		raise FileExistsError(f"Refusing to overwrite existing MeSH candidate: {target}")
	offset = partial.stat().st_size if partial.exists() else 0
	if offset > MESH_DESCRIPTOR_EXPECTED_BYTES:
		raise ValueError("Existing partial MeSH download exceeds its published size")
	if offset == MESH_DESCRIPTOR_EXPECTED_BYTES:
		os.replace(partial, target)
		return target, _mesh_download_manifest(target)
	headers = {"User-Agent": "PAMHA-Corpus-Candidate-Acquisition/1.0"}
	if offset:
		headers["Range"] = f"bytes={offset}-"
	request = Request(MESH_DESCRIPTOR_URL, headers=headers)
	with build_opener(_NoRedirectHandler()).open(request, timeout=60) as response:
		status = getattr(response, "status", None)
		if offset and status == 206:
			content_range = response.headers.get("Content-Range", "")
			if not re.match(rf"bytes {offset}-\d+/{MESH_DESCRIPTOR_EXPECTED_BYTES}$", content_range):
				raise ValueError("Resumed MeSH response has an invalid Content-Range")
		elif status == 200:
			partial.unlink(missing_ok=True)
			offset = 0
		else:
			raise ValueError(f"Unexpected MeSH download HTTP status: {status}")
		mode = "ab" if offset else "wb"
		with partial.open(mode) as destination:
			while chunk := response.read(1024 * 1024):
				destination.write(chunk)
	if partial.stat().st_size != MESH_DESCRIPTOR_EXPECTED_BYTES:
		raise ValueError(
			f"MeSH descriptor download size mismatch: {partial.stat().st_size} bytes, "
			f"expected {MESH_DESCRIPTOR_EXPECTED_BYTES}"
		)
	os.replace(partial, target)
	return target, _mesh_download_manifest(target)


def _mesh_download_manifest(target: Path) -> dict[str, object]:
	manifest = {
		"source_url": MESH_DESCRIPTOR_URL,
		"release": MESH_DESCRIPTOR_RELEASE,
		"downloaded_at": datetime.now(timezone.utc).isoformat(),
		"expected_bytes": MESH_DESCRIPTOR_EXPECTED_BYTES,
		"actual_bytes": target.stat().st_size,
		"source_file_sha256": _sha256_file(target),
		"terms_url": MESH_TERMS_AND_CONDITIONS_URL,
		"approval_status": "pending",
		"training_eligible": False,
	}
	return manifest
