from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any


def _decode(raw: bytes) -> str:
	try:
		return raw.decode("utf-8-sig", errors="strict")
	except UnicodeDecodeError:
		try:
			from charset_normalizer import from_bytes
		except ImportError as exc:
			raise RuntimeError("Install pamha-core[corpus] for encoding detection") from exc
		match = from_bytes(raw).best()
		if match is None:
			raise UnicodeError("Unable to identify source text encoding")
		return str(match)


def _record_text(record: Any, text_field: str | None) -> str:
	if isinstance(record, str):
		return record
	if not isinstance(record, dict) or not text_field:
		raise ValueError("Structured files require a declared text_field")
	value = record.get(text_field)
	if not isinstance(value, str):
		raise ValueError(f"Declared text_field '{text_field}' is missing or not text")
	return value


def extract_documents(path: Path, metadata: dict[str, Any]) -> list[tuple[str, str]]:
	"""Extract (display name, text) records without modifying source files."""
	suffix = path.suffix.casefold()
	text_field = metadata.get("text_field")
	name_field = metadata.get("name_field")
	raw = path.read_bytes()
	if suffix in (".txt", ".md", ".markdown"):
		return [(path.name, _decode(raw))]
	if suffix in (".json", ".jsonl", ".ndjson"):
		decoded = _decode(raw)
		if suffix == ".json":
			value = json.loads(decoded)
			records = value if isinstance(value, list) else [value]
		else:
			records = [json.loads(line) for line in decoded.splitlines() if line.strip()]
		result = []
		for index, record in enumerate(records):
			text = _record_text(record, text_field)
			name = record.get(name_field) if isinstance(record, dict) and name_field else None
			result.append((str(name or f"{path.name}#{index + 1}"), text))
		return result
	if suffix == ".csv":
		if not text_field:
			raise ValueError("CSV registration requires a declared text_field")
		reader = csv.DictReader(io.StringIO(_decode(raw)))
		if text_field not in (reader.fieldnames or []):
			raise ValueError(f"CSV has no declared text_field '{text_field}'")
		result = []
		for index, record in enumerate(reader):
			name = record.get(name_field) if name_field else None
			result.append((str(name or f"{path.name}#{index + 1}"), _record_text(record, text_field)))
		return result
	if suffix in (".html", ".htm"):
		try:
			from bs4 import BeautifulSoup
		except ImportError as exc:
			raise RuntimeError("Install pamha-core[corpus] for HTML extraction") from exc
		soup = BeautifulSoup(_decode(raw), "html.parser")
		for node in soup(("script", "style", "noscript", "nav", "header", "footer", "aside", "form")):
			node.decompose()
		return [(path.name, soup.get_text("\n"))]
	if suffix == ".pdf":
		try:
			from pypdf import PdfReader
		except ImportError as exc:
			raise RuntimeError("Install pamha-core[corpus] for PDF extraction") from exc
		reader = PdfReader(str(path))
		pages = [page.extract_text() or "" for page in reader.pages]
		if not pages:
			raise ValueError("PDF has no extractable pages")
		return [(f"{path.name}#page-{index + 1}", text) for index, text in enumerate(pages)]
	if suffix == ".docx":
		try:
			from docx import Document
		except ImportError as exc:
			raise RuntimeError("Install pamha-core[corpus] for DOCX extraction") from exc
		document = Document(str(path))
		paragraphs = [paragraph.text for paragraph in document.paragraphs]
		return [(path.name, "\n".join(paragraphs))]
	raise ValueError(f"Unsupported file format: {suffix or '(no extension)'}")
