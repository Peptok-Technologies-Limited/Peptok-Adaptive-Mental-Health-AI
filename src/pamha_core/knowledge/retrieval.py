from __future__ import annotations

import json
import math
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Any

from .repository import (
	EmbeddingUnavailableError,
	KnowledgeChunk,
	KnowledgePermissionError,
	KnowledgeRepository,
	KnowledgeRetrievalLimitError,
)
from .retrieval_limits import (
	MAX_LOCAL_EMBEDDING_DIMENSIONS,
	MAX_LOCAL_QUERY_VECTOR_PRODUCTS,
	MAX_LOCAL_RANKED_CANDIDATES,
	MAX_LOCAL_SEMANTIC_CANDIDATES,
	MAX_QUERY_CHARACTERS,
	MAX_QUERY_TERMS,
	MAX_TOP_K,
)

_TOKEN = re.compile(r"[\w'-]+", re.UNICODE)
_FILTERS = {
	"domain_id", "subdomain_id", "collection_id", "language", "age_group", "population",
	"geographic_context", "cultural_context", "evidence_classification", "clinical_review_status",
	"source_status", "permission_status",
}


@dataclass(frozen=True)
class RetrievalResponse:
	chunks: tuple[KnowledgeChunk, ...]
	requested_mode: str
	used_modes: tuple[str, ...]
	semantic_available: bool


class KnowledgeRetriever:
	def __init__(self, repository: KnowledgeRepository):
		self.repository = repository

	def search(
		self,
		tenant_id: str,
		query: str,
		*,
		filters: dict[str, Any] | None = None,
		top_k: int = 5,
		mode: str = "hybrid",
		purpose: str = "internal",
	) -> RetrievalResponse:
		if not isinstance(tenant_id, str) or not tenant_id.strip():
			raise ValueError("tenant_id is required")
		if not isinstance(query, str) or not query.strip():
			raise ValueError("query must be a non-empty string")
		if len(query) > MAX_QUERY_CHARACTERS:
			raise ValueError(
				f"query must not exceed {MAX_QUERY_CHARACTERS} characters",
			)
		if len(_TOKEN.findall(query)) > MAX_QUERY_TERMS:
			raise ValueError(
				f"query must not exceed {MAX_QUERY_TERMS} terms",
			)
		if (
			not isinstance(top_k, int)
			or isinstance(top_k, bool)
			or not 1 <= top_k <= MAX_TOP_K
		):
			raise ValueError(f"top_k must be between 1 and {MAX_TOP_K}")
		if mode not in {"keyword", "semantic", "hybrid"}:
			raise ValueError("mode must be keyword, semantic, or hybrid")
		if purpose not in {"internal", "third_party"}:
			raise ValueError("purpose must be internal or third_party")
		filters = filters or {}
		if not isinstance(filters, dict) or set(filters) - _FILTERS:
			raise ValueError("Unsupported knowledge retrieval filter")
		self._validate_filters(filters)

		keyword_ids = self._keyword_candidates(tenant_id, query, filters) if mode in {"keyword", "hybrid"} else []
		semantic_available = self.repository.embedding_provider is not None
		semantic_ids: list[str] = []
		if mode in {"semantic", "hybrid"}:
			if not semantic_available:
				if mode == "semantic":
					raise EmbeddingUnavailableError(
						"No approved local embedding model is configured; semantic retrieval is unavailable"
					)
			else:
				semantic_ids = self._semantic_candidates(tenant_id, query, filters)
		if mode == "semantic" and not semantic_ids:
			return RetrievalResponse((), mode, ("semantic",), semantic_available)

		if mode == "keyword":
			ranked_ids = keyword_ids
			used_modes = ("keyword",)
		elif mode == "semantic":
			ranked_ids = semantic_ids
			used_modes = ("semantic",)
		elif semantic_available:
			ranked_ids = _reciprocal_rank_fusion(keyword_ids, semantic_ids)
			used_modes = ("keyword", "semantic") if semantic_ids else ("keyword",)
		else:
			ranked_ids = keyword_ids
			used_modes = ("keyword",)

		chunks = self._load_eligible_chunks(tenant_id, ranked_ids, filters, purpose)
		ranked = _rank_by_evidence_and_recency(chunks)
		return RetrievalResponse(tuple(ranked[:top_k]), mode, used_modes, semantic_available)

	@staticmethod
	def _validate_filters(filters: dict[str, Any]) -> None:
		for key, value in filters.items():
			if key in {"domain_id", "subdomain_id", "collection_id", "language", "age_group",
					   "population", "geographic_context", "cultural_context",
					   "evidence_classification"}:
				if not isinstance(value, str) or not value.strip():
					raise ValueError(f"{key} filter must be a non-empty string")
			elif key == "clinical_review_status" and value not in {"approved", "not_required"}:
				raise ValueError("clinical_review_status can only further restrict to approved content")
			elif key == "source_status" and value != "approved":
				raise ValueError("source_status can only be approved")
			elif key == "permission_status" and value != "permitted":
				raise ValueError("permission_status can only be permitted")

	def _keyword_candidates(
		self, tenant_id: str, query: str, filters: dict[str, Any],
	) -> list[str]:
		tokens = _TOKEN.findall(query)
		if not tokens:
			return []
		# Each term is quoted before binding to FTS5, avoiding query-operator injection.
		match = " OR ".join(f'"{token.replace(chr(34), chr(34) * 2)}"' for token in tokens)
		with self.repository._connect() as connection:
			rows = connection.execute(
				"SELECT chunk_id, bm25(chunk_search) AS score FROM chunk_search "
				"WHERE chunk_search MATCH ? AND tenant_id = ? "
				"ORDER BY score, chunk_id LIMIT ?",
				(match, tenant_id, MAX_LOCAL_RANKED_CANDIDATES),
			).fetchall()
		return [row["chunk_id"] for row in rows
				if self._passes_metadata(tenant_id, row["chunk_id"], filters)]

	def _semantic_candidates(
		self, tenant_id: str, query: str, filters: dict[str, Any],
	) -> list[str]:
		provider = self.repository.embedding_provider
		if provider is None:
			raise EmbeddingUnavailableError("No embedding provider is configured")
		try:
			query_vectors = provider.encode([query])
		except Exception as exc:
			raise EmbeddingUnavailableError("Embedding provider could not encode the query") from exc
		if len(query_vectors) != 1 or not query_vectors[0]:
			raise EmbeddingUnavailableError("Embedding provider returned an invalid query vector")
		query_vector = [float(value) for value in query_vectors[0]]
		if any(not math.isfinite(value) for value in query_vector):
			raise EmbeddingUnavailableError("Embedding provider returned non-finite query values")
		if len(query_vector) > MAX_LOCAL_EMBEDDING_DIMENSIONS:
			raise EmbeddingUnavailableError(
				"Embedding dimension exceeds the local retrieval limit",
			)
		with self.repository._connect() as connection:
			counts = connection.execute(
				"""
				SELECT count(*) AS total,
					sum(CASE WHEN embedding_model = ? AND embedding_version = ?
						THEN 1 ELSE 0 END) AS matching
				FROM chunks
				WHERE tenant_id = ? AND embedding_json IS NOT NULL
				""",
				(provider.model_id, provider.model_version, tenant_id),
			).fetchone()
			if counts["total"] > MAX_LOCAL_SEMANTIC_CANDIDATES:
				raise KnowledgeRetrievalLimitError(
					"Tenant local embedding corpus exceeds the semantic retrieval limit",
				)
			matching_count = counts["matching"] or 0
			if matching_count * len(query_vector) > MAX_LOCAL_QUERY_VECTOR_PRODUCTS:
				raise KnowledgeRetrievalLimitError(
					"Tenant local semantic query exceeds its vector-work budget",
				)
			if counts["total"] and not matching_count:
				raise EmbeddingUnavailableError(
					"Indexed embeddings use a different model version; "
					"reprocess items before semantic retrieval",
				)
			rows = connection.execute(
				"SELECT chunk_id, embedding_json, embedding_model, embedding_version FROM chunks WHERE tenant_id = ? "
				"AND embedding_model = ? AND embedding_version = ? "
				"AND embedding_json IS NOT NULL LIMIT ?",
				(
					tenant_id, provider.model_id, provider.model_version,
					MAX_LOCAL_SEMANTIC_CANDIDATES + 1,
				),
			).fetchall()
		scored: list[tuple[float, str]] = []
		for row in rows:
			if not self._passes_metadata(tenant_id, row["chunk_id"], filters):
				continue
			vector = json.loads(row["embedding_json"])
			if len(vector) != len(query_vector):
				continue
			score = _cosine(query_vector, vector)
			scored.append((score, row["chunk_id"]))
		scored.sort(key=lambda pair: (-pair[0], pair[1]))
		return [
			chunk_id for _, chunk_id in scored[:MAX_LOCAL_RANKED_CANDIDATES]
		]

	def _passes_metadata(
		self, tenant_id: str, chunk_id: str, filters: dict[str, Any],
	) -> bool:
		row = self._chunk_and_item(tenant_id, chunk_id)
		if row is None:
			return False
		item = json.loads(row["metadata_json"])
		current_source = json.loads(row["current_source_json"])
		try:
			self.repository._require_source_retrievable(current_source, "internal")
		except (KnowledgePermissionError, ValueError):
			return False
		if not _item_is_retrievable(item):
			return False
		for key, value in filters.items():
			if key == "domain_id" and item["domain_id"] != value:
				return False
			if key == "subdomain_id" and value not in item["subdomain_ids"]:
				return False
			if key == "collection_id" and value not in item.get("collection_ids", []):
				return False
			if key == "language" and value not in item["languages"]:
				return False
			if key == "age_group" and value not in item["age_groups"]:
				return False
			if key == "population" and value not in item["applicable_populations"]:
				return False
			if key == "geographic_context" and value not in item["geographic_relevance"]:
				return False
			if key == "cultural_context" and value not in item["cultural_relevance"]:
				return False
			if key == "evidence_classification" and item["evidence_classification"] != value:
				return False
			if key == "clinical_review_status" and item["clinical_review_status"] != value:
				return False
			if key == "source_status" and current_source["review_status"] != value:
				return False
			if key == "permission_status" and current_source["license"]["knowledge_retrieval_permission"] != value:
				return False
		return True

	def _chunk_and_item(self, tenant_id: str, chunk_id: str) -> sqlite3.Row | None:
		with self.repository._connect() as connection:
			return connection.execute(
				"SELECT i.metadata_json, source_version.metadata_json AS source_json, "
				"current_source.metadata_json AS current_source_json "
				"FROM chunks c JOIN items i ON i.tenant_id = c.tenant_id "
				"AND i.item_id = c.item_id AND i.record_version = c.record_version "
				"AND i.is_current = 1 JOIN documents d ON d.tenant_id = i.tenant_id "
				"AND d.document_id = i.document_id JOIN sources source_version "
				"ON source_version.tenant_id = d.tenant_id AND source_version.source_id = d.source_id "
				"AND source_version.record_version = d.source_version "
				"JOIN sources current_source ON current_source.tenant_id = i.tenant_id "
				"AND current_source.source_id = i.source_id AND current_source.is_current = 1 "
				"WHERE c.tenant_id = ? AND c.chunk_id = ?",
				(tenant_id, chunk_id),
			).fetchone()

	def _load_eligible_chunks(
		self, tenant_id: str, ranked_ids: list[str], filters: dict[str, Any], purpose: str,
	) -> list[KnowledgeChunk]:
		result: list[KnowledgeChunk] = []
		with self.repository._connect() as connection:
			for rank, chunk_id in enumerate(ranked_ids):
				row = connection.execute(
					"SELECT c.*, i.metadata_json, source_version.metadata_json AS source_json, "
					"current_source.metadata_json AS current_source_json "
					"FROM chunks c JOIN items i ON i.tenant_id = c.tenant_id "
					"AND i.item_id = c.item_id AND i.record_version = c.record_version "
					"AND i.is_current = 1 JOIN documents d ON d.tenant_id = i.tenant_id "
					"AND d.document_id = i.document_id JOIN sources source_version "
					"ON source_version.tenant_id = d.tenant_id AND source_version.source_id = d.source_id "
					"AND source_version.record_version = d.source_version "
					"JOIN sources current_source ON current_source.tenant_id = i.tenant_id "
					"AND current_source.source_id = i.source_id AND current_source.is_current = 1 "
					"WHERE c.tenant_id = ? AND c.chunk_id = ?",
					(tenant_id, chunk_id),
				).fetchone()
				if row is None:
					continue
				item = json.loads(row["metadata_json"])
				source = json.loads(row["source_json"])
				current_source = json.loads(row["current_source_json"])
				try:
					self.repository._require_source_retrievable(current_source, purpose)
				except (KnowledgePermissionError, ValueError):
					continue
				if not _item_is_retrievable(item):
					continue
				if not self._passes_metadata(tenant_id, chunk_id, filters):
					continue
				result.append(KnowledgeChunk(
					chunk_id=row["chunk_id"],
					item_id=row["item_id"],
					item_version=row["record_version"],
					text=row["chunk_text"],
					score=1.0 / (60 + rank + 1),
					metadata={key: value for key, value in item.items() if key != "reviewer_refs"},
					source={
						**{
							key: value for key, value in source.items()
							if key not in {"rights_review", "clinical_review"}
						},
						"license": current_source["license"],
						"rights_review": {
							key: value for key, value in current_source["rights_review"].items()
							if key != "reviewer_ref"
						},
						"clinical_review": {
							key: value for key, value in current_source["clinical_review"].items()
							if key != "reviewer_ref"
						},
						"review_status": current_source["review_status"],
						"update_status": current_source["update_status"],
						"current_record_version": current_source["record_version"],
					},
					source_locator="".join(filter(None, (
						item.get("source_locator"),
						f"#{row['source_locator']}" if row["source_locator"] else None,
					))),
				))
		return result


def _item_is_retrievable(item: dict[str, Any]) -> bool:
	if (item.get("review_status") != "approved"
			or item.get("clinical_review_status") not in {"approved", "not_required"}
			or item.get("safety_review_status") not in {"approved", "not_required"}
			or item.get("index_status") != "indexed"):
		return False
	review_due = item.get("review_due_on")
	return not review_due or review_due >= date.today().isoformat()


def _cosine(left: list[float], right: list[float]) -> float:
	left_norm = math.sqrt(sum(value * value for value in left))
	right_norm = math.sqrt(sum(value * value for value in right))
	if left_norm == 0 or right_norm == 0:
		return 0.0
	return sum(a * b for a, b in zip(left, right)) / (left_norm * right_norm)


def _reciprocal_rank_fusion(first: list[str], second: list[str]) -> list[str]:
	scores: dict[str, float] = {}
	for ranked in (first, second):
		for rank, item_id in enumerate(ranked, start=1):
			scores[item_id] = scores.get(item_id, 0.0) + 1.0 / (60 + rank)
	return sorted(scores, key=lambda item_id: (-scores[item_id], item_id))


def _rank_by_evidence_and_recency(chunks: list[KnowledgeChunk]) -> list[KnowledgeChunk]:
	quality_weight = {"high": 1.0, "moderate": 0.9, "low": 0.8, "very_low": 0.7,
					  "not_assessed": 0.6}
	today = date.today()
	def key(chunk: KnowledgeChunk) -> float:
		quality = quality_weight.get(chunk.source.get("evidence_quality", "not_assessed"), 0.6)
		published = chunk.metadata.get("published_on")
		recency = 1.0
		if isinstance(published, str):
			try:
				age_days = max(0, (today - date.fromisoformat(published)).days)
				recency = max(0.7, 1.0 - age_days / (365.25 * 50))
			except ValueError:
				recency = 0.8
		return chunk.score * (0.8 + quality * 0.2) * (0.9 + recency * 0.1)
	return sorted(chunks, key=lambda chunk: (-key(chunk), chunk.chunk_id))
