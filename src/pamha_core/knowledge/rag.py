from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from ..safety.crisis import CrisisDetection, CrisisDetector
from .repository import KnowledgeChunk, KnowledgeRepository

if TYPE_CHECKING:
	from ..intelligence.contracts import EngineRequestContext

_LOGGER = logging.getLogger(__name__)
_DECISION_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_REASON_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,63}$")


@dataclass(frozen=True)
class SafetyAssessment:
	allowed: bool
	escalation_required: bool = False
	reason_code: str = "allowed"
	decision_ref: str | None = None

	def __post_init__(self) -> None:
		_validate_safety_assessment(self)


def _validate_safety_assessment(assessment: SafetyAssessment) -> None:
	if type(assessment.allowed) is not bool or type(assessment.escalation_required) is not bool:
		raise TypeError("Safety assessment flags must be booleans")
	if not isinstance(assessment.reason_code, str) or not _REASON_CODE.fullmatch(
		assessment.reason_code,
	):
		raise ValueError("reason_code must be a valid identifier")
	if assessment.decision_ref is not None and (
		not isinstance(assessment.decision_ref, str)
		or not _DECISION_REFERENCE.fullmatch(assessment.decision_ref)
	):
		raise ValueError("decision_ref must be an opaque reference")
	if assessment.allowed and assessment.escalation_required:
		raise ValueError("An allowed safety assessment cannot require escalation")
	if assessment.escalation_required and assessment.decision_ref is None:
		raise ValueError("Escalation requires a decision_ref")


class SafetyGate(Protocol):
	def assess(self, query: str, context: tuple[KnowledgeChunk, ...]) -> SafetyAssessment: ...


@dataclass(frozen=True)
class GroundedDraft:
	text: str
	cited_chunk_ids: tuple[str, ...]
	limitations: tuple[str, ...] = ()


class AnswerGenerator(Protocol):
	def generate(self, query: str, evidence: tuple[KnowledgeChunk, ...]) -> GroundedDraft: ...


@dataclass(frozen=True)
class AnswerValidation:
	"""Approval that the complete answer is safe and each claim is evidence-grounded."""

	approved: bool
	reason_code: str = "not_approved"
	escalation_required: bool = False
	decision_ref: str | None = None

	def __post_init__(self) -> None:
		if type(self.approved) is not bool or type(self.escalation_required) is not bool:
			raise TypeError("Answer validation flags must be booleans")
		if not isinstance(self.reason_code, str) or not self.reason_code.strip():
			raise ValueError("reason_code must be non-empty text")
		if self.decision_ref is not None and not isinstance(self.decision_ref, str):
			raise TypeError("decision_ref must be a string when supplied")
		if self.decision_ref is not None and not _DECISION_REFERENCE.fullmatch(self.decision_ref):
			raise ValueError("decision_ref must be an opaque reference")
		if self.approved and self.escalation_required:
			raise ValueError("An approved answer cannot require escalation")
		if self.escalation_required and self.decision_ref is None:
			raise ValueError("Escalation requires a decision_ref")


class AnswerValidator(Protocol):
	"""Independent post-generation safety and claim-grounding validation."""

	def validate(
		self,
		query: str,
		evidence: tuple[KnowledgeChunk, ...],
		draft: GroundedDraft,
	) -> AnswerValidation: ...


@dataclass(frozen=True)
class RAGResponse:
	status: str
	answer: str
	citations: tuple[dict[str, Any], ...]
	limitations: tuple[str, ...]
	escalation_required: bool = False
	safety_decision_ref: str | None = None


class KnowledgeRAG:
	"""Grounded educational response orchestration; safety and generation are injected."""

	def __init__(
		self, repository: KnowledgeRepository, safety_gate: SafetyGate | None,
		generator: AnswerGenerator, answer_validator: AnswerValidator | None = None,
		*, crisis_detector: CrisisDetector | None = None,
	):
		if answer_validator is not None and not callable(
			getattr(answer_validator, "validate", None)
		):
			raise TypeError("answer_validator must implement validate")
		if crisis_detector is not None and not callable(
			getattr(crisis_detector, "detect", None)
		):
			raise TypeError("crisis_detector must implement detect")
		self.repository = repository
		self.safety_gate = safety_gate
		self.generator = generator
		self.answer_validator = answer_validator
		self.crisis_detector = crisis_detector or CrisisDetector()

	@staticmethod
	def _safety_unavailable() -> RAGResponse:
		return RAGResponse(
			"safety_unavailable",
			"",
			(),
			("A valid safety assessment is required before generation.",),
		)

	def _assess_safety(
		self, query: str, context: tuple[KnowledgeChunk, ...],
	) -> SafetyAssessment | None:
		if context == ():
			try:
				crisis = self.crisis_detector.detect(query)
			except Exception as exc:
				_LOGGER.error(
					"Local crisis detection failed error_type=%s",
					type(exc).__name__,
				)
				return None
			if not isinstance(crisis, CrisisDetection):
				_LOGGER.error("Local crisis detector returned an invalid result")
				return None
			if crisis.detected:
				return SafetyAssessment(
					allowed=False,
					escalation_required=True,
					reason_code=f"crisis_{crisis.category}",
					decision_ref=crisis.decision_ref,
				)
		if self.safety_gate is None:
			return None
		try:
			assessment = self.safety_gate.assess(query, context)
		except (TypeError, ValueError, ConnectionError, TimeoutError) as exc:
			_LOGGER.error(
				"Knowledge safety assessment contract failed error_type=%s",
				type(exc).__name__,
			)
			return None
		if not isinstance(assessment, SafetyAssessment):
			_LOGGER.error(
				"Knowledge safety provider returned invalid result type=%s",
				type(assessment).__name__,
			)
			return None
		try:
			_validate_safety_assessment(assessment)
		except (TypeError, ValueError) as exc:
			_LOGGER.error(
				"Knowledge safety assessment validation failed error_type=%s",
				type(exc).__name__,
			)
			return None
		return assessment

	def answer(
		self,
		tenant_id: str,
		query: str,
		*,
		filters: dict[str, Any] | None = None,
		top_k: int = 5,
		mode: str = "hybrid",
		purpose: str = "internal",
		inference_context: EngineRequestContext | None = None,
	) -> RAGResponse:
		assessment = self._assess_safety(query, ())
		if assessment is None:
			return self._safety_unavailable()
		if not assessment.allowed or assessment.escalation_required:
			escalating = assessment.escalation_required
			return RAGResponse(
				"escalation_required" if escalating else "safety_blocked",
				"",
				(),
				("A safety escalation is required.",) if escalating else (assessment.reason_code,),
				escalating,
				assessment.decision_ref if escalating else None,
			)

		retrieval = self.repository.search(
			tenant_id, query, filters=filters, top_k=top_k, mode=mode, purpose=purpose,
		)
		if not retrieval.chunks:
			return RAGResponse(
				"no_reliable_knowledge", "",
				(), ("No approved, current, permissioned knowledge matched this request.",),
			)
		context_assessment = self._assess_safety(query, retrieval.chunks)
		if context_assessment is None:
			return self._safety_unavailable()
		if not context_assessment.allowed or context_assessment.escalation_required:
			escalating = context_assessment.escalation_required
			return RAGResponse(
				"escalation_required" if escalating else "safety_blocked",
				"",
				(),
				("A safety escalation is required.",)
				if escalating else (context_assessment.reason_code,),
				escalating,
				context_assessment.decision_ref if escalating else None,
			)
		if self.answer_validator is None:
			return RAGResponse(
				"safety_unavailable",
				"",
				(),
				("A configured answer safety and grounding validator is required.",),
			)
		if inference_context is None:
			draft = self.generator.generate(query, retrieval.chunks)
		else:
			generate_with_context = getattr(self.generator, "generate_with_context", None)
			if not callable(generate_with_context):
				raise TypeError(
					"A contextual knowledge answer generator is required for engine inference"
				)
			draft = generate_with_context(inference_context, query, retrieval.chunks)
		if not isinstance(draft, GroundedDraft) or not draft.text.strip():
			raise ValueError("Generator must return a non-empty GroundedDraft")
		chunks_by_id = {chunk.chunk_id: chunk for chunk in retrieval.chunks}
		if not draft.cited_chunk_ids or any(
			chunk_id not in chunks_by_id for chunk_id in draft.cited_chunk_ids
		):
			raise ValueError("Generated answers must cite only retrieved knowledge chunks")
		validation = self.answer_validator.validate(query, retrieval.chunks, draft)
		if not isinstance(validation, AnswerValidation):
			raise TypeError("Answer validator must return AnswerValidation")
		if not validation.approved:
			escalating = validation.escalation_required
			return RAGResponse(
				"escalation_required" if escalating else "safety_blocked",
				"",
				(),
				("A safety escalation is required.",)
				if escalating else (validation.reason_code,),
				escalating,
				validation.decision_ref if escalating else None,
			)
		citations = tuple(
			_citation(chunks_by_id[chunk_id]) for chunk_id in dict.fromkeys(draft.cited_chunk_ids)
		)
		limitations = tuple(dict.fromkeys((
			"General educational information only; not diagnosis, treatment, or emergency advice.",
			*draft.limitations,
			*(limitation for chunk in retrieval.chunks for limitation in chunk.metadata.get("limitations", [])),
		)))
		return RAGResponse("grounded", draft.text, citations, limitations)


def _citation(chunk: KnowledgeChunk) -> dict[str, Any]:
	return {
		"item_id": chunk.item_id,
		"item_version": chunk.item_version,
		"chunk_id": chunk.chunk_id,
		"source_id": chunk.source.get("source_id"),
		"source_version": chunk.source.get("record_version"),
		"source_current_version": chunk.source.get("current_record_version"),
		"title": chunk.source.get("title"),
		"publisher": chunk.source.get("publisher"),
		"source_url": chunk.source.get("source_url"),
		"source_locator": chunk.metadata.get("source_locator") or chunk.source_locator,
		"domain_id": chunk.metadata.get("domain_id"),
		"evidence_classification": chunk.metadata.get("evidence_classification"),
		"evidence_quality": chunk.metadata.get("evidence_quality"),
	}
