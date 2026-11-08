import json

import pytest

from pamha_core.data.extractors import extract_documents


def test_jsonl_extraction_requires_and_uses_declared_text_field(tmp_path):
	path = tmp_path / "records.jsonl"
	path.write_text(json.dumps({"title": "Record A", "body": "Synthetic record body."}) + "\n",
						 encoding="utf-8")
	with pytest.raises(ValueError, match="declared text_field"):
		extract_documents(path, {})
	assert extract_documents(path, {"text_field": "body", "name_field": "title"}) == [
		("Record A", "Synthetic record body.")]


def test_csv_extraction_requires_a_valid_text_column(tmp_path):
	path = tmp_path / "records.csv"
	path.write_text("title,body\nA,Synthetic CSV content\n", encoding="utf-8")
	with pytest.raises(ValueError, match="requires a declared text_field"):
		extract_documents(path, {})
	assert extract_documents(path, {"text_field": "body", "name_field": "title"}) == [
		("A", "Synthetic CSV content")]


def test_unsupported_format_is_explicit_failure(tmp_path):
	path = tmp_path / "data.bin"
	path.write_bytes(b"not a supported format")
	with pytest.raises(ValueError, match="Unsupported file format"):
		extract_documents(path, {})
