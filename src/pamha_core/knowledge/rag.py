from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from .repository import KnowledgeChunk, KnowledgeRepository

if TYPE_CHECKING:
	from ..intelligence.contracts import EngineRequestContext


@dataclass(frozen=True)
class SafetyAssessment:
	allowed: bool
	escalation_required: bool = False
	reason_code: str = "allowed"
	decision_ref: str | None = None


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
		generator: AnswerGenerator,
	):
		self.repository = repository
		self.safety_gate = safety_gate
		self.generator = generator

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
		if self.safety_gate is None:
			return RAGResponse(
				"safety_unavailable", "",
				(), ("A configured safety assessment is required before generation.",),
			)
		assessment = self.safety_gate.assess(query, ())
		if not isinstance(assessment, SafetyAssessment):
			raise TypeError("Safety gate must return SafetyAssessment")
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
