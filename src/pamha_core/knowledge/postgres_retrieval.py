from __future__ import annotations

import math
import re
from collections.abc import Generator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from typing import Protocol

import psycopg
from psycopg import Connection
from psycopg_pool import PoolTimeout

from ..timeouts import current_request_clock, request_deadline_scope
from .repository import (
	EmbeddingUnavailableError,
	KnowledgeError,
	KnowledgeRetrievalLimitError,
)
from .retrieval_limits import (
	MAX_EMBEDDING_DIMENSIONS,
	MAX_QUERY_VECTOR_PRODUCTS,
	MAX_TENANT_VECTOR_COUNT,
	MAX_TOP_K,
)

_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$")
_MAX_UPSERT_BATCH = 500
_MAX_DELETE_BATCH = 5_000
_MAX_TIMEOUT_SECONDS = 5.0


class TenantBoundDatabase(Protocol):
	def connection_for_tenant(
		self,
		tenant_id: str,
	) -> AbstractContextManager[Connection]: ...


@dataclass(frozen=True)
class KnowledgeVectorCandidate:
	chunk_id: str
	similarity: float


class KnowledgeVectorIndexUnavailableError(KnowledgeError):
	"""Raised when the PostgreSQL vector index cannot verify an operation."""


class PostgresKnowledgeVectorIndex:
	"""Tenant-indexed exact vector search with bounded corpus and query work."""

	def __init__(
		self,
		database: TenantBoundDatabase,
		*,
		max_vectors_per_tenant: int = MAX_TENANT_VECTOR_COUNT,
		max_query_vector_products: int = MAX_QUERY_VECTOR_PRODUCTS,
		max_candidates: int = MAX_TOP_K,
		timeout_seconds: float = 5.0,
	):
		if not callable(getattr(database, "connection_for_tenant", None)):
			raise TypeError("database must implement connection_for_tenant(tenant_id)")
		for name, value in (
			("max_vectors_per_tenant", max_vectors_per_tenant),
			("max_query_vector_products", max_query_vector_products),
			("max_candidates", max_candidates),
		):
			if not isinstance(value, int) or isinstance(value, bool) or value < 1:
				raise ValueError(f"{name} must be a positive integer")
		if max_candidates > MAX_TOP_K:
			raise ValueError(f"max_candidates must not exceed {MAX_TOP_K}")
		if max_vectors_per_tenant > MAX_TENANT_VECTOR_COUNT:
			raise ValueError(
				f"max_vectors_per_tenant must not exceed {MAX_TENANT_VECTOR_COUNT}",
			)
		if max_query_vector_products > MAX_QUERY_VECTOR_PRODUCTS:
			raise ValueError(
				"max_query_vector_products must not exceed "
				f"{MAX_QUERY_VECTOR_PRODUCTS}",
			)
		if (
			isinstance(timeout_seconds, bool)
			or not isinstance(timeout_seconds, (int, float))
			or not math.isfinite(timeout_seconds)
			or not 0 < timeout_seconds <= _MAX_TIMEOUT_SECONDS
		):
			raise ValueError(
				f"timeout_seconds must be positive and at most {_MAX_TIMEOUT_SECONDS}",
			)
		self.database = database
		self.max_vectors_per_tenant = max_vectors_per_tenant
		self.max_query_vector_products = max_query_vector_products
		self.max_candidates = max_candidates
		self.timeout_seconds = float(timeout_seconds)

	def upsert_embeddings(
		self,
		tenant_id: str,
		model_id: str,
		model_version: str,
		embeddings: Mapping[str, Sequence[float]],
	) -> int:
		"""Insert or replace a bounded batch of embeddings idempotently."""
		_validate_reference(tenant_id, "tenant_id")
		_validate_reference(model_id, "model_id")
		_validate_reference(model_version, "model_version")
		if not isinstance(embeddings, Mapping) or not embeddings:
			raise ValueError("embeddings must be a non-empty chunk-to-vector mapping")
		if len(embeddings) > _MAX_UPSERT_BATCH:
			raise KnowledgeRetrievalLimitError(
				f"An embedding batch may contain at most {_MAX_UPSERT_BATCH} chunks",
			)

		rows: list[tuple[str, list[float]]] = []
		dimensions: int | None = None
		for chunk_id, vector in embeddings.items():
			_validate_reference(chunk_id, "chunk_id")
			values = _validate_vector(vector)
			if dimensions is None:
				dimensions = len(values)
			elif len(values) != dimensions:
				raise ValueError("All vectors in an embedding batch must have equal dimensions")
			rows.append((chunk_id, values))

		with self._operation_scope(), self.database.connection_for_tenant(
			tenant_id,
		) as connection, connection.transaction():
			connection.execute(
				"SELECT pg_advisory_xact_lock(hashtextextended(%s, 774203))",
				(tenant_id,),
			)
			current_count = connection.execute(
				"""
				SELECT count(*) AS vector_count
				FROM pamha.knowledge_vector_embeddings
				WHERE tenant_id = %s
				""",
				(tenant_id,),
			).fetchone()["vector_count"]
			existing_count = connection.execute(
				"""
				SELECT count(*) AS vector_count
				FROM pamha.knowledge_vector_embeddings
				WHERE tenant_id = %s AND chunk_id = ANY(%s)
				""",
				(tenant_id, [chunk_id for chunk_id, _ in rows]),
			).fetchone()["vector_count"]
			new_count = len(rows) - existing_count
			if current_count + new_count > self.max_vectors_per_tenant:
				raise KnowledgeRetrievalLimitError(
					"Tenant knowledge-vector corpus quota would be exceeded",
				)
			connection.executemany(
				"""
				INSERT INTO pamha.knowledge_vector_embeddings (
					tenant_id, chunk_id, embedding_model, embedding_version,
					embedding_values
				) VALUES (%s, %s, %s, %s, %s::double precision[])
				ON CONFLICT (tenant_id, chunk_id) DO UPDATE SET
					embedding_model = EXCLUDED.embedding_model,
					embedding_version = EXCLUDED.embedding_version,
					embedding_values = EXCLUDED.embedding_values,
					updated_at = clock_timestamp()
				""",
				[
					(tenant_id, chunk_id, model_id, model_version, values)
					for chunk_id, values in rows
				],
			)
			return len(rows)

	def delete_chunks(self, tenant_id: str, chunk_ids: Sequence[str]) -> int:
		"""Delete indexed vectors idempotently; safe to retry after erasure."""
		_validate_reference(tenant_id, "tenant_id")
		if not isinstance(chunk_ids, Sequence) or isinstance(chunk_ids, (str, bytes)):
			raise TypeError("chunk_ids must be a sequence of chunk references")
		if len(chunk_ids) > _MAX_DELETE_BATCH:
			raise KnowledgeRetrievalLimitError(
				f"A deletion batch may contain at most {_MAX_DELETE_BATCH} chunks",
			)
		ids = tuple(dict.fromkeys(chunk_ids))
		for chunk_id in ids:
			_validate_reference(chunk_id, "chunk_id")
		if not ids:
			return 0
		with self._operation_scope(), self.database.connection_for_tenant(
			tenant_id,
		) as connection, connection.transaction():
			connection.execute(
				"SELECT pg_advisory_xact_lock(hashtextextended(%s, 774203))",
				(tenant_id,),
			)
			cursor = connection.execute(
				"""
				DELETE FROM pamha.knowledge_vector_embeddings
				WHERE tenant_id = %s AND chunk_id = ANY(%s)
				""",
				(tenant_id, list(ids)),
			)
			return cursor.rowcount

	def search(
		self,
		tenant_id: str,
		query_vector: Sequence[float],
		model_id: str,
		model_version: str,
		*,
		limit: int = 5,
	) -> tuple[KnowledgeVectorCandidate, ...]:
		"""Return exact cosine-ranked IDs with deterministic tie ordering."""
		_validate_reference(tenant_id, "tenant_id")
		_validate_reference(model_id, "model_id")
		_validate_reference(model_version, "model_version")
		if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= self.max_candidates:
			raise ValueError(f"limit must be between 1 and {self.max_candidates}")
		vector = _validate_vector(query_vector)
		with self._operation_scope(), self.database.connection_for_tenant(
			tenant_id,
		) as connection, connection.transaction():
			connection.execute(
				"SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 774203))",
				(tenant_id,),
			)
			count = connection.execute(
				"""
				SELECT count(*) AS total_count,
					count(*) FILTER (
						WHERE embedding_model = %s AND embedding_version = %s
					) AS vector_count
				FROM pamha.knowledge_vector_embeddings
				WHERE tenant_id = %s
				""",
				(model_id, model_version, tenant_id),
			).fetchone()
			if count["total_count"] > self.max_vectors_per_tenant:
				raise KnowledgeRetrievalLimitError(
					"Tenant knowledge-vector corpus exceeds its configured quota",
				)
			if count["vector_count"] == 0:
				if count["total_count"]:
					raise EmbeddingUnavailableError(
						"Indexed embeddings use a different model version; "
						"reprocess items before semantic retrieval",
					)
				return ()
			work = count["vector_count"] * len(vector)
			if work > self.max_query_vector_products:
				raise KnowledgeRetrievalLimitError(
					"Tenant knowledge-vector query exceeds its vector-work budget",
				)
			rows = connection.execute(
				"""
				WITH query_embedding AS (
					SELECT %s::double precision[] AS query_values
				),
				scored AS (
					SELECT indexed.chunk_id,
						SUM(pair.query_value * pair.embedding_value)
						/ NULLIF(SQRT(
							SUM(pair.query_value * pair.query_value)
							* SUM(pair.embedding_value * pair.embedding_value)
						), 0) AS similarity
					FROM pamha.knowledge_vector_embeddings AS indexed
					CROSS JOIN query_embedding AS query
					CROSS JOIN LATERAL UNNEST(
						query.query_values, indexed.embedding_values
					) AS pair(query_value, embedding_value)
					WHERE indexed.tenant_id = %s
						AND indexed.embedding_model = %s
						AND indexed.embedding_version = %s
						AND cardinality(indexed.embedding_values) = cardinality(query.query_values)
					GROUP BY indexed.chunk_id
				)
				SELECT chunk_id, similarity
				FROM scored
				ORDER BY similarity DESC, chunk_id ASC
				LIMIT %s
				""",
				(vector, tenant_id, model_id, model_version, limit),
			).fetchall()
		return tuple(
			KnowledgeVectorCandidate(
				chunk_id=row["chunk_id"],
				similarity=float(row["similarity"]),
			)
			for row in rows
			if row["similarity"] is not None
		)

	@contextmanager
	def _operation_scope(self) -> Generator[None, None, None]:
		clock = current_request_clock()
		try:
			with request_deadline_scope(
				clock() + self.timeout_seconds,
				clock=clock,
			):
				yield
		except (
			psycopg.Error,
			PoolTimeout,
			TimeoutError,
			OSError,
			ConnectionError,
		) as error:
			raise KnowledgeVectorIndexUnavailableError(
				"PostgreSQL knowledge-vector operation could not be verified",
			) from error


def _validate_reference(value: str, name: str) -> None:
	if not isinstance(value, str) or not _REFERENCE.fullmatch(value):
		raise ValueError(f"{name} must be a valid opaque reference")


def _validate_vector(vector: Sequence[float]) -> list[float]:
	if not isinstance(vector, Sequence) or isinstance(vector, (str, bytes)) or not vector:
		raise ValueError("Vectors must be non-empty sequences of finite numbers")
	if len(vector) > MAX_EMBEDDING_DIMENSIONS:
		raise ValueError(
			f"Embedding dimension must not exceed {MAX_EMBEDDING_DIMENSIONS}",
		)
	values: list[float] = []
	for value in vector:
		if isinstance(value, bool) or not isinstance(value, (int, float)):
			raise TypeError("Vector values must be finite numbers")
		number = float(value)
		if not math.isfinite(number):
			raise ValueError("Vector values must be finite numbers")
		values.append(number)
	if not any(value != 0.0 for value in values):
		raise ValueError("Zero vectors cannot be used for cosine retrieval")
	return values


__all__ = [
	"KnowledgeVectorCandidate",
	"KnowledgeVectorIndexUnavailableError",
	"PostgresKnowledgeVectorIndex",
]
