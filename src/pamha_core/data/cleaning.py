from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import defaultdict
from typing import Iterable

_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d ()-]{7,}\d)(?!\w)")
_GOVERNMENT_ID = re.compile(r"\b\d{3}[- ]?\d{2}[- ]?\d{4}\b")
_IP_ADDRESS = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_PII_REDACTION_PATTERNS = (
	("government_identifier_pattern", _GOVERNMENT_ID, "[REDACTED_ID]"),
	("email", _EMAIL, "[REDACTED_EMAIL]"),
	("telephone", _PHONE, "[REDACTED_PHONE]"),
	("ip_address", _IP_ADDRESS, "[REDACTED_IP]"),
)
_PERSONAL_CLINICAL_NARRATIVE = re.compile(
	r"\b(?:my|i am|i was|i have been)\b.{0,100}\b(?:therapist|diagnosis|medication|treatment|counsell?or)\b",
	re.IGNORECASE,
)
_MINOR_PERSONAL_CONTEXT = re.compile(
	r"\b(?:my|i am|i was|i have been)\b.{0,80}\b(?:1[0-7]|[1-9])[- ]?year[- ]?old\b",
	re.IGNORECASE,
)
_PRIVATE_PERSONAL_CONTENT = re.compile(
	r"\b(?:private|confidential)\s+(?:conversation|chat|messages?|journal|diary|medical records?|"
	r"patient records?|therapy notes?|therapist communications?)\b|"
	r"\b(?:my|our)\s+(?:personal\s+)?(?:journal|diary|medical record|therapy notes?)\b",
	re.IGNORECASE,
)


def clean_text(text: str) -> str:
	text = unicodedata.normalize("NFKC", text).replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")
	text = "".join(char for char in text if char in "\n\t" or unicodedata.category(char) not in ("Cc", "Cf"))
	text = re.sub(r"[ \t]+", " ", text)
	text = re.sub(r"\n[ \t]+", "\n ", text)
	text = re.sub(r"\n{3,}", "\n\n", text)
	return text.strip()


def pii_findings(text: str) -> list[str]:
	patterns = (("email", _EMAIL), ("telephone", _PHONE),
				("government_identifier_pattern", _GOVERNMENT_ID), ("ip_address", _IP_ADDRESS))
	return [name for name, pattern in patterns if pattern.search(text)]


def redact_pii(text: str) -> tuple[str, list[str]]:
	"""Redact recognized direct-identifier patterns; this is not comprehensive PII detection."""
	findings = []
	for name, pattern, replacement in _PII_REDACTION_PATTERNS:
		if pattern.search(text):
			findings.append(name)
			text = pattern.sub(replacement, text)
	return text, findings


def sensitive_data_findings(text: str) -> list[str]:
	patterns = (("personal_clinical_narrative_pattern", _PERSONAL_CLINICAL_NARRATIVE),
				("minor_personal_context_pattern", _MINOR_PERSONAL_CONTEXT),
				("private_or_confidential_personal_content_pattern", _PRIVATE_PERSONAL_CONTENT))
	return [name for name, pattern in patterns if pattern.search(text)]


def quality_findings(text: str, min_characters: int = 80) -> list[str]:
	findings = []
	if len(text) < min_characters:
		findings.append("below_minimum_character_count")
	if "\ufffd" in text and text.count("\ufffd") / max(1, len(text)) > 0.01:
		findings.append("high_unicode_replacement_ratio")
	visible = [char for char in text if not char.isspace()]
	if visible and sum(char.isalpha() for char in visible) / len(visible) < 0.25:
		findings.append("low_alphabetic_character_ratio")
	if "\x00" in text:
		findings.append("null_bytes_detected")
	return findings


def identify_language(text: str, seed: int) -> str:
	try:
		from langdetect import DetectorFactory, detect
	except ImportError as exc:
		raise RuntimeError("Install pamha-core[corpus] for language identification") from exc
	DetectorFactory.seed = seed
	try:
		return detect(text)
	except Exception as exc:
		raise ValueError(f"language identification inconclusive: {exc}") from exc


def document_digest(text: str) -> str:
	return hashlib.sha256(text.casefold().encode("utf-8")).hexdigest()


def _shingles(text: str, size: int = 5) -> set[str]:
	words = re.findall(r"\w+", text.casefold())
	if not words:
		return set()
	if len(words) < size:
		return {" ".join(words)}
	return {" ".join(words[index:index + size]) for index in range(len(words) - size + 1)}


def near_duplicate_pairs(texts: Iterable[str], threshold: float) -> dict[int, int]:
	"""Return later-index -> earlier-index for candidate near duplicates."""
	if not 0 < threshold <= 1:
		raise ValueError("near-duplicate threshold must be in (0, 1]")
	shingle_sets = [_shingles(text) for text in texts]
	postings: dict[str, list[int]] = defaultdict(list)
	duplicates: dict[int, int] = {}
	for current, shingles in enumerate(shingle_sets):
		candidates = {previous for shingle in shingles for previous in postings[shingle]}
		for previous in sorted(candidates):
			other = shingle_sets[previous]
			union = shingles | other
			if union and len(shingles & other) / len(union) >= threshold:
				duplicates[current] = previous
				break
		for shingle in shingles:
			postings[shingle].append(current)
	return duplicates
