from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...knowledge.repository import EmbeddingUnavailableError, KnowledgeRepository
from ..api import EngineOperation, EngineUnavailableError
from ..contracts import (
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
)

ENGINE_ID = "mental_health_knowledge"
ROUTE = "/v1/engines/mental_health_knowledge/search"


class MentalHealthKnowledgeEngine:
	"""Permissioned evidence retrieval over the existing governed repository."""

	def __init__(self, repository: KnowledgeRepository):
		self.repository = repository

	def search(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		authorize_engine_context(context, "knowledge:read")
		if set(data) - {"query", "filters", "top_k", "mode"}:
			raise ValueError("Unsupported knowledge search fields")
		if not isinstance(data.get("query"), str) or not data["query"].strip():
			raise ValueError("query must be non-empty text")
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

	def operations(self) -> tuple[EngineOperation, ...]:
		return (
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
						"query": {"type": "string", "minLength": 1},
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
		)


__all__ = ["ENGINE_ID", "ROUTE", "MentalHealthKnowledgeEngine"]
