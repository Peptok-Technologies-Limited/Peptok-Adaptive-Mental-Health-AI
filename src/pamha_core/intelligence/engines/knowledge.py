from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...knowledge.orchestration import (
	ANSWER_PURPOSE,
	SafetyEscalationRouter,
	answer_with_handoff,
	validate_escalation_router,
)
from ...knowledge.rag import KnowledgeRAG
from ...knowledge.repository import EmbeddingUnavailableError, KnowledgeRepository
from ..api import EngineOperation, EngineUnavailableError
from ..contracts import (
	EngineConsentVerifier,
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
)

ENGINE_ID = "mental_health_knowledge"
ROUTE = "/v1/engines/mental_health_knowledge/search"
ANSWER_ROUTE = "/v1/engines/mental_health_knowledge/answers"
_MAX_QUERY_CHARACTERS = 4000


class MentalHealthKnowledgeEngine:
	"""Permissioned evidence retrieval over the existing governed repository."""

	def __init__(
		self,
		repository: KnowledgeRepository,
		rag: KnowledgeRAG | None = None,
		consent_verifier: EngineConsentVerifier | None = None,
		escalation_router: SafetyEscalationRouter | None = None,
	):
		if (rag is None) != (consent_verifier is None):
			raise ValueError("Knowledge answers require both KnowledgeRAG and a consent verifier")
		validate_escalation_router(escalation_router)
		self.repository = repository
		self.rag = rag
		self.consent_verifier = consent_verifier
		self.escalation_router = escalation_router

	def search(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		authorize_engine_context(context, "knowledge:read")
		if set(data) - {"query", "filters", "top_k", "mode"}:
			raise ValueError("Unsupported knowledge search fields")
		if not isinstance(data.get("query"), str) or not data["query"].strip():
			raise ValueError("query must be non-empty text")
		if len(data["query"]) > _MAX_QUERY_CHARACTERS:
			raise ValueError("query exceeds the configured character limit")
		if "filters" in data and not isinstance(data["filters"], dict):
			raise ValueError("filters must be an object")
		try:
			retrieval = self.repository.search(
				context.tenant_id, data["query"],
				filters=data.get("filters"),
				top_k=data.get("top_k", 5),
				mode=data.get("mode", "hybrid"),
				purpose="internal",
			)
		except EmbeddingUnavailableError as error:
			raise EngineUnavailableError("Knowledge retrieval provider is unavailable") from error
		results = [{
			"chunk_id": chunk.chunk_id,
			"item_id": chunk.item_id,
			"item_version": chunk.item_version,
			"text": chunk.text,
			"score": chunk.score,
			"metadata": chunk.metadata,
			"source": {
				"source_id": chunk.source.get("source_id"),
				"source_version": chunk.source.get("record_version"),
				"title": chunk.source.get("title"),
				"publisher": chunk.source.get("publisher"),
				"source_url": chunk.source.get("source_url"),
				"doi_or_identifier": chunk.source.get("doi_or_identifier"),
				"license": chunk.source.get("license", {}),
				"source_locator": chunk.metadata.get("source_locator") or chunk.source_locator,
			},
		} for chunk in retrieval.chunks]
		self.repository.record_retrieval(
			context.tenant_id, context.principal.subject,
			retrieval.requested_mode, len(results),
		)
		return EngineResponse(
			engine_id=ENGINE_ID,
			request_id=context.request_id,
			status=(
				EngineResponseStatus.COMPLETED
				if results else EngineResponseStatus.INSUFFICIENT_EVIDENCE
			),
			result={
				"requested_mode": retrieval.requested_mode,
				"used_modes": list(retrieval.used_modes),
				"semantic_available": retrieval.semantic_available,
				"results": results,
			},
			evidence_refs=tuple(chunk.chunk_id for chunk in retrieval.chunks),
			limitations=(
				"Retrieved material is not a diagnosis or personalized medical advice.",
				"Only current, approved and permissioned knowledge is eligible for retrieval.",
			),
		)

	def answer(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		if self.rag is None or self.consent_verifier is None:
			raise EngineUnavailableError("Grounded knowledge answering is not configured")
		if not isinstance(context, EngineRequestContext):
			raise TypeError("context must be an EngineRequestContext")
		if "knowledge:read" not in context.principal.scopes:
			raise PermissionError("Missing required scope: knowledge:read")
		if context.purpose != ANSWER_PURPOSE:
			raise PermissionError("Knowledge answers require purpose-specific consent")
		if set(data) - {"query", "filters", "top_k", "mode"}:
			raise ValueError("Unsupported knowledge answer fields")
		query = data.get("query")
		if not isinstance(query, str) or not query.strip():
			raise ValueError("query must be non-empty text")
		if len(query) > _MAX_QUERY_CHARACTERS:
			raise ValueError("query exceeds the configured character limit")
		filters = data.get("filters")
		if filters is not None and not isinstance(filters, dict):
			raise ValueError("filters must be an object")
		top_k = data.get("top_k", 5)
		if not isinstance(top_k, int) or isinstance(top_k, bool) or not 1 <= top_k <= 20:
			raise ValueError("top_k must be an integer between 1 and 20")
		mode = data.get("mode", "hybrid")
		if mode not in {"keyword", "semantic", "hybrid"}:
			raise ValueError("mode must be keyword, semantic, or hybrid")
		outcome = answer_with_handoff(
			self.rag,
			context,
			self.consent_verifier,
			self.escalation_router,
			query.strip(),
			filters=filters,
			top_k=top_k,
			mode=mode,
			purpose="internal",
		)
		response = outcome.response
		if response.status in {"grounded", "no_reliable_knowledge"}:
			self.repository.record_retrieval(
				context.tenant_id,
				context.principal.subject,
				mode,
				len(response.citations),
			)
		if response.status == "grounded":
			return EngineResponse(
				engine_id=ENGINE_ID,
				request_id=context.request_id,
				status=EngineResponseStatus.COMPLETED,
				result={
					"answer": response.answer,
					"citations": list(response.citations),
				},
				evidence_refs=tuple(
					citation["chunk_id"] for citation in response.citations
				),
				limitations=response.limitations,
			)
		if response.status == "no_reliable_knowledge":
			return EngineResponse(
				engine_id=ENGINE_ID,
				request_id=context.request_id,
				status=EngineResponseStatus.INSUFFICIENT_EVIDENCE,
				result={"answer": "", "citations": []},
				limitations=response.limitations,
			)
		if response.status in {"safety_blocked", "escalation_required"}:
			if response.status == "escalation_required":
				return EngineResponse(
					engine_id=ENGINE_ID,
					request_id=context.request_id,
					status=EngineResponseStatus.ESCALATION_REQUIRED,
					result={
						"answer": "",
						"citations": [],
						"escalation_required": True,
						"dispatch_status": outcome.dispatch_status,
						"acknowledgement_status": outcome.acknowledgement_status,
						"handoff_ref": outcome.handoff_ref,
						"retry_count": outcome.retry_count,
					},
					limitations=response.limitations,
				)
			return EngineResponse(
				engine_id=ENGINE_ID,
				request_id=context.request_id,
				status=EngineResponseStatus.WITHHELD,
				result={},
				uncertainty="Knowledge generation was blocked by the configured safety gate.",
				limitations=response.limitations,
			)
		return EngineResponse(
			engine_id=ENGINE_ID,
			request_id=context.request_id,
			status=EngineResponseStatus.UNAVAILABLE,
			result={},
			uncertainty="Knowledge generation requires an available safety gate.",
			limitations=response.limitations,
		)

	def operations(self) -> tuple[EngineOperation, ...]:
		operations = [
			EngineOperation(
				path=ROUTE,
				engine_id=ENGINE_ID,
				required_scope="knowledge:read",
				purpose="pamha.knowledge.retrieval",
				handler=self.search,
				subject_scoped=False,
				request_data_schema={
					"type": "object",
					"required": ["query"],
					"properties": {
						"query": {
							"type": "string",
							"minLength": 1,
							"maxLength": _MAX_QUERY_CHARACTERS,
						},
						"filters": {
							"type": "object",
							"properties": {
								key: {"type": "string"}
								for key in (
									"domain_id", "subdomain_id", "collection_id", "language",
									"age_group", "population", "geographic_context",
									"cultural_context", "evidence_classification",
									"clinical_review_status", "source_status", "permission_status",
								)
							},
							"additionalProperties": False,
						},
						"top_k": {"type": "integer", "minimum": 1, "maximum": 100},
						"mode": {"type": "string", "enum": ["keyword", "semantic", "hybrid"]},
					},
					"additionalProperties": False,
				},
			),
		]
		if self.rag is not None and self.consent_verifier is not None:
			operations.append(EngineOperation(
				path=ANSWER_ROUTE,
				engine_id=ENGINE_ID,
				required_scope="knowledge:read",
				purpose=ANSWER_PURPOSE,
				handler=self.answer,
				subject_scoped=True,
				consent_verifier=self.consent_verifier,
				request_data_schema={
					"type": "object",
					"required": ["query"],
					"properties": {
						"query": {
							"type": "string",
							"minLength": 1,
							"maxLength": _MAX_QUERY_CHARACTERS,
						},
						"filters": {
							"type": "object",
							"properties": {
								key: {"type": "string"}
								for key in (
									"domain_id", "subdomain_id", "collection_id", "language",
									"age_group", "population", "geographic_context",
									"cultural_context", "evidence_classification",
									"clinical_review_status", "source_status", "permission_status",
								)
							},
							"additionalProperties": False,
						},
						"top_k": {"type": "integer", "minimum": 1, "maximum": 20},
						"mode": {"type": "string", "enum": ["keyword", "semantic", "hybrid"]},
					},
					"additionalProperties": False,
				},
			))
		return tuple(operations)


__all__ = [
	"ANSWER_PURPOSE",
	"ANSWER_ROUTE",
	"ENGINE_ID",
	"ROUTE",
	"MentalHealthKnowledgeEngine",
]
