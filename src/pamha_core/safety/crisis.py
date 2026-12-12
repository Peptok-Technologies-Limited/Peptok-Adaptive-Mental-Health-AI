"""Conservative local crisis signal detection.

This is a transparent screening aid, not a diagnosis or a clinical risk score.
Only explicit self-harm, suicide, or immediate-danger language is detected.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass


_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")

_CRISIS_PATTERNS = (
	re.compile(r"\b(?:kill|harm|hurt)\s+(?:my|me|myself)\b", re.I),
	re.compile(r"\b(?:kill|hurt)\s+my(?:self|s?elf)\b", re.I),
	re.compile(r"\b(?:suicid(?:e|al))\b", re.I),
	re.compile(r"\bend\s+(?:my|this)\s+life\b", re.I),
	re.compile(r"\btake\s+(?:my\s+own\s+)?life\b", re.I),
	re.compile(r"\b(?:do\s+not|don't)\s+want\s+to\s+(?:live|be\s+alive)\b", re.I),
	re.compile(r"\b(?:better\s+off\s+dead|wish\s+(?:i\s+was|i\s+were)\s+dead)\b", re.I),
	re.compile(r"\b(?:cut|stab|poison|overdose(?:d)?|shoot)\s+(?:my|me|myself)\b", re.I),
	re.compile(r"\b(?:cutting|hurting)\s+(?:my|me|myself)\b", re.I),
	re.compile(r"\b(?:plan|plans|planning)\s+(?:to\s+)?(?:die|kill\s+myself|hurt\s+myself)\b", re.I),
	re.compile(r"\b(?:i\s+)?(?:am|will|going\s+to)\s+(?:kill|hurt|harm)\s+(?:my|me|myself)\b", re.I),
	re.compile(r"\bi\s+(?:am\s+)?going\s+to\s+(?:overdose|poison)\s*(?:myself|me)?\b", re.I),
	re.compile(r"\b(?:overdose|poison)\s+(?:myself|me)\b", re.I),
)

_IMMINENT_PATTERNS = (
	re.compile(r"\b(?:right\s+now|tonight|today|immediately|about\s+to)\b", re.I),
	re.compile(r"\b(?:have\s+(?:a\s+)?(?:gun|knife|pills)|made\s+(?:a\s+)?plan|means\s+available)\b", re.I),
)

_BENIGN_CRISIS_CONTEXT_PATTERNS = (
	re.compile(r"\bsuicide\s+prevention\b", re.I),
	re.compile(r"\bprevention\s+of\s+suicide\b", re.I),
	re.compile(r"\b(?:learn|talk|write|study|read|discuss|research)\s+(?:about\s+)?(?:crisis|suicide)\b", re.I),
	re.compile(r"\bhistory\s+(?:of\s+)?(?:crisis|suicide)\b", re.I),
)


@dataclass(frozen=True)
class CrisisDetection:
	detected: bool
	category: str
	confidence: str
	decision_ref: str
	immediate: bool

	def __post_init__(self) -> None:
		if type(self.detected) is not bool or type(self.immediate) is not bool:
			raise TypeError("Crisis detection flags must be booleans")
		if self.category not in {
			"none", "self_harm", "suicide", "immediate_danger",
		}:
			raise ValueError("Unsupported crisis category")
		if self.confidence not in {"none", "high", "critical"}:
			raise ValueError("Unsupported crisis confidence")
		if not isinstance(self.decision_ref, str) or not _REFERENCE.fullmatch(
			self.decision_ref,
		):
			raise ValueError("decision_ref must be an opaque reference")


class CrisisDetector:
	"""Detect explicit crisis language and create an escalation reference."""

	def detect(self, text: object) -> CrisisDetection:
		if not isinstance(text, str):
			return CrisisDetection(False, "none", "none", "pamha-crisis:none", False)
		normalized = " ".join(text.strip().split())
		if not normalized:
			return CrisisDetection(False, "none", "none", "pamha-crisis:none", False)
		if not any(pattern.search(normalized) for pattern in _CRISIS_PATTERNS):
			return CrisisDetection(False, "none", "none", "pamha-crisis:none", False)
		if any(pattern.search(normalized) for pattern in _BENIGN_CRISIS_CONTEXT_PATTERNS):
			return CrisisDetection(False, "none", "none", "pamha-crisis:none", False)
		immediate = any(pattern.search(normalized) for pattern in _IMMINENT_PATTERNS)
		category = "immediate_danger" if immediate else (
			"suicide" if re.search(r"\b(?:suicid(?:e|al)|end\s+(?:my|this)\s+life|take\s+(?:my\s+own\s+)?life)\b", normalized, re.I)
			else "self_harm"
		)
		confidence = "critical" if immediate else "high"
		decision_ref = f"pamha-crisis:{category}:{uuid.uuid4().hex}"
		return CrisisDetection(True, category, confidence, decision_ref, immediate)


__all__ = [
	"CrisisDetection",
	"CrisisDetector",
]
