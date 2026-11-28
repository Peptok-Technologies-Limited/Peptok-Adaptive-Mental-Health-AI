from __future__ import annotations

import math
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Protocol

from .integration import (
	AssessmentRequest,
	AssessmentResponse,
	WellnessOutput,
)

_IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,63}$")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$")


class InstrumentStatus(str, Enum):
	DRAFT = "draft"
	APPROVED = "approved"
	RETIRED = "retired"


class AssessmentInstrumentUnavailable(RuntimeError):
	"""A versioned instrument is not approved or its approval cannot be verified."""


@dataclass(frozen=True)
class AssessmentScoringRule:
	signal_code: str
	minimum: float
	maximum: float
	weight: float = 1.0
	reverse_scored: bool = False

	def __post_init__(self) -> None:
		if not isinstance(self.signal_code, str) or not _IDENTIFIER.fullmatch(self.signal_code):
			raise ValueError("signal_code must be a stable identifier")
		for name in ("minimum", "maximum", "weight"):
			value = getattr(self, name)
			if (
				isinstance(value, bool)
				or not isinstance(value, (int, float))
				or not math.isfinite(value)
			):
				raise ValueError(f"{name} must be a finite number")
		if self.minimum >= self.maximum:
			raise ValueError("minimum must be less than maximum")
		if self.weight <= 0:
			raise ValueError("weight must be positive")
		if not isinstance(self.reverse_scored, bool):
			raise TypeError("reverse_scored must be a boolean")


@dataclass(frozen=True)
class AssessmentInstrumentDefinition:
	instrument_id: str
	version: str
	capability: str
	scoring_rule_version: str
	rules: tuple[AssessmentScoringRule, ...]
	minimum_answered_items: int
	status: InstrumentStatus
	clinical_approval_ref: str | None = None
	psychometric_evaluation_ref: str | None = None

	def __post_init__(self) -> None:
		for name in ("instrument_id", "capability", "scoring_rule_version"):
			value = getattr(self, name)
			if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
				raise ValueError(f"{name} must be a stable identifier")
		if not isinstance(self.version, str) or not _VERSION.fullmatch(self.version):
			raise ValueError("version must be a stable version identifier")
		if not isinstance(self.status, InstrumentStatus):
			raise TypeError("status must be an InstrumentStatus")
		if (
			not isinstance(self.rules, tuple)
			or not 1 <= len(self.rules) <= 100
			or any(not isinstance(rule, AssessmentScoringRule) for rule in self.rules)
			or len({rule.signal_code for rule in self.rules}) != len(self.rules)
		):
			raise ValueError("rules must contain 1 to 100 unique scoring rules")
		if (
			isinstance(self.minimum_answered_items, bool)
			or not isinstance(self.minimum_answered_items, int)
			or not 1 <= self.minimum_answered_items <= len(self.rules)
		):
			raise ValueError("minimum_answered_items must be within the rule count")
		for name in ("clinical_approval_ref", "psychometric_evaluation_ref"):
			value = getattr(self, name)
			if value is not None and (
				not isinstance(value, str) or not _REFERENCE.fullmatch(value)
			):
				raise ValueError(f"{name} must be an opaque approval reference")
		if self.status is InstrumentStatus.APPROVED and (
			self.clinical_approval_ref is None
			or self.psychometric_evaluation_ref is None
		):
			raise ValueError(
				"Approved instruments require clinical and psychometric approval references"
			)


class InstrumentApprovalVerifier(Protocol):
	def is_approved(
		self,
		tenant_id: str,
		instrument_id: str,
		version: str,
		clinical_approval_ref: str,
		psychometric_evaluation_ref: str,
	) -> bool: ...


class AssessmentInstrumentRegistry:
	"""Immutable, versioned instrument configuration with live approval checks."""

	def __init__(
		self,
		definitions: Iterable[AssessmentInstrumentDefinition],
		approval_verifier: InstrumentApprovalVerifier,
	) -> None:
		if not callable(getattr(approval_verifier, "is_approved", None)):
			raise TypeError("approval_verifier must implement is_approved")
		instruments: dict[tuple[str, str], AssessmentInstrumentDefinition] = {}
		for definition in definitions:
			if not isinstance(definition, AssessmentInstrumentDefinition):
				raise TypeError("definitions must contain AssessmentInstrumentDefinition values")
			key = (definition.instrument_id, definition.version)
			if key in instruments:
				raise ValueError("Instrument versions must be unique")
			instruments[key] = definition
		self._instruments = instruments
		self.approval_verifier = approval_verifier

	def resolve(
		self, tenant_id: str, instrument_id: str, version: str,
	) -> AssessmentInstrumentDefinition:
		if not isinstance(tenant_id, str) or not tenant_id.strip():
			raise ValueError("tenant_id is required")
		definition = self._instruments.get((instrument_id, version))
		if definition is None or definition.status is not InstrumentStatus.APPROVED:
			raise AssessmentInstrumentUnavailable(
				"The requested assessment instrument version is not available"
			)
		try:
			approved = self.approval_verifier.is_approved(
				tenant_id,
				definition.instrument_id,
				definition.version,
				definition.clinical_approval_ref or "",
				definition.psychometric_evaluation_ref or "",
			)
		except Exception as error:
			raise AssessmentInstrumentUnavailable(
				"Instrument approval status could not be verified"
			) from error
		if type(approved) is not bool or not approved:
			raise AssessmentInstrumentUnavailable(
				"The requested assessment instrument is not currently approved"
			)
		return definition


class GovernedAssessmentProcessor:
	"""Deterministic scoring for explicitly approved, versioned instrument rules.

	This processor adds no clinical cut-offs or interpretation. A deployment must
	provide an empty registry until an instrument and its scoring rules have
	received the required independent approvals.
	"""

	def __init__(self, registry: AssessmentInstrumentRegistry) -> None:
		if not isinstance(registry, AssessmentInstrumentRegistry):
			raise TypeError("registry must be an AssessmentInstrumentRegistry")
		self.registry = registry

	def assess(self, tenant_id: str, request: AssessmentRequest) -> AssessmentResponse:
		if not isinstance(request, AssessmentRequest):
			raise TypeError("request must be an AssessmentRequest")
		if request.instrument_id is None or request.instrument_version is None:
			raise ValueError("instrument_id and instrument_version are required")
		instrument = self.registry.resolve(
			tenant_id, request.instrument_id, request.instrument_version,
		)
		if request.capabilities != (instrument.capability,):
			raise ValueError("Requested capability does not match the instrument")
		rules_by_code = {rule.signal_code: rule for rule in instrument.rules}
		if set(request.signals) - set(rules_by_code):
			raise ValueError("Assessment signals contain fields outside the instrument")

		weighted_scores: list[float] = []
		weights: list[float] = []
		for code, value in request.signals.items():
			rule = rules_by_code[code]
			if (
				isinstance(value, bool)
				or not isinstance(value, (int, float))
				or not math.isfinite(value)
				or not rule.minimum <= value <= rule.maximum
			):
				raise ValueError(f"{code} is outside the configured response scale")
			normalized = (float(value) - rule.minimum) / (rule.maximum - rule.minimum)
			if rule.reverse_scored:
				normalized = 1.0 - normalized
			weighted_scores.append(normalized * 100 * rule.weight)
			weights.append(rule.weight)

		answered = len(weighted_scores)
		complete = answered >= instrument.minimum_answered_items
		score = (
			round(math.fsum(weighted_scores) / math.fsum(weights), 2)
			if complete else None
		)
		output = WellnessOutput(
			capability=instrument.capability,
			value={
				"instrument_id": instrument.instrument_id,
				"instrument_version": instrument.version,
				"scoring_rule_version": instrument.scoring_rule_version,
				"status": "scored" if complete else "insufficient_data",
				"score": score,
				"coverage": round(answered / len(instrument.rules), 4),
				"interpretation": None,
			},
			explanations=(
				"Calculated using the approved, versioned deterministic scoring rules.",
				"No diagnosis or clinical interpretation is generated.",
			),
		)
		return AssessmentResponse(
			assessment_id=str(uuid.uuid4()),
			subject_ref=request.subject_ref,
			generated_at=datetime.now(timezone.utc),
			outputs=(output,),
		)


__all__ = [
	"AssessmentInstrumentDefinition",
	"AssessmentInstrumentRegistry",
	"AssessmentInstrumentUnavailable",
	"AssessmentScoringRule",
	"GovernedAssessmentProcessor",
	"InstrumentApprovalVerifier",
	"InstrumentStatus",
]
