from __future__ import annotations

import base64
import binascii
import json
import logging
from collections.abc import Callable
from http import HTTPStatus
from typing import Any

from ..api import Authenticator, StartResponse
from ..api_security import strict_json_loads
from ..integration import TenantPrincipal
from ..rate_limit import (
	SlidingWindowTenantRateLimiter,
	TenantRateLimiter,
)
from .rag import KnowledgeRAG
from .repository import KnowledgeError, KnowledgeNotFoundError, KnowledgeRepository

_LOGGER = logging.getLogger(__name__)
_MAX_REQUEST_BYTES = 5_000_000


def create_wsgi_app(
	repository: KnowledgeRepository,
	authenticate: Authenticator,
	*,
	rag: KnowledgeRAG | None = None,
	max_request_bytes: int = _MAX_REQUEST_BYTES,
	rate_limiter: TenantRateLimiter | None = None,
) -> Callable[..., list[bytes]]:
	"""Create authenticated knowledge and reviewer APIs; tenant identity is never body-supplied."""
	if not isinstance(max_request_bytes, int) or isinstance(max_request_bytes, bool) or max_request_bytes < 1:
		raise ValueError("max_request_bytes must be positive")
	limiter = rate_limiter or SlidingWindowTenantRateLimiter(max_requests=120)

	def app(environ: dict[str, Any], start_response: StartResponse) -> list[bytes]:
		path = environ.get("PATH_INFO", "")
		method = environ.get("REQUEST_METHOD", "")
		principal = _authenticate(environ, authenticate)
		if principal is None:
			return _response(start_response, HTTPStatus.UNAUTHORIZED,
							 {"error": "unauthorized"}, [("WWW-Authenticate", "Bearer")])
		decision = limiter.check(principal.tenant_id)
		if not decision.allowed:
			return _response(start_response, HTTPStatus.TOO_MANY_REQUESTS,
							 {"error": "rate_limited"},
							 [("Retry-After", str(decision.retry_after_seconds))])
		try:
			if path == "/v1/knowledge/domains" and method == "GET":
				_require_scope(principal, "knowledge:read")
				return _response(start_response, HTTPStatus.OK, {
					"taxonomy_version": _taxonomy_version(repository),
					"domains": list(repository.taxonomy.domains.values()),
					"collections": list(repository.taxonomy.collections.values()),
				})
			if path == "/v1/knowledge/search" and method == "POST":
				_require_scope(principal, "knowledge:read")
				payload = _read_json(environ, max_request_bytes)
				if not {"query"}.issubset(payload) or set(payload) - {
					"query", "filters", "top_k", "mode", "purpose",
				}:
					raise ValueError("Search request fields are invalid")
				purpose = payload.get("purpose", "internal")
				if purpose == "third_party":
					_require_scope(principal, "knowledge:redistribute")
				result = repository.search(
					principal.tenant_id, payload["query"],
					filters=payload.get("filters"), top_k=payload.get("top_k", 5),
					mode=payload.get("mode", "hybrid"), purpose=purpose,
				)
				repository.record_retrieval(
					principal.tenant_id, principal.subject,
					payload.get("mode", "hybrid"), len(result.chunks),
				)
				return _response(start_response, HTTPStatus.OK, _serialize_search(result))
			if path == "/v1/knowledge/answer" and method == "POST":
				_require_scope(principal, "knowledge:read")
				_require_scope(principal, "knowledge:answer")
				if rag is None:
					return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
						"error": "rag_unavailable", "message": "RAG is not configured",
					})
				payload = _read_json(environ, max_request_bytes)
				if not {"query"}.issubset(payload) or set(payload) - {
					"query", "filters", "top_k", "mode", "purpose",
				}:
					raise ValueError("Answer request fields are invalid")
				if payload.get("purpose", "internal") == "third_party":
					_require_scope(principal, "knowledge:redistribute")
				result = rag.answer(
					principal.tenant_id, payload["query"],
					filters=payload.get("filters"), top_k=payload.get("top_k", 5),
					mode=payload.get("mode", "hybrid"), purpose=payload.get("purpose", "internal"),
				)
				repository.record_retrieval(
					principal.tenant_id, principal.subject,
					payload.get("mode", "hybrid"), len(result.citations),
				)
				return _response(start_response, HTTPStatus.OK, {
					"status": result.status, "answer": result.answer,
					"citations": list(result.citations), "limitations": list(result.limitations),
					"escalation_required": result.escalation_required,
				})
			if path.startswith("/v1/admin/knowledge/"):
				return _admin_dispatch(
					path, method, environ, start_response, principal, repository, max_request_bytes,
				)
			return _response(start_response, HTTPStatus.NOT_FOUND, {"error": "not_found"})
		except PermissionError:
			return _response(start_response, HTTPStatus.FORBIDDEN, {"error": "forbidden"})
		except KnowledgeNotFoundError:
			return _response(start_response, HTTPStatus.NOT_FOUND, {"error": "not_found"})
		except (ValueError, KeyError, TypeError, binascii.Error, json.JSONDecodeError) as exc:
			return _response(start_response, HTTPStatus.UNPROCESSABLE_ENTITY, {
				"error": "invalid_request", "message": str(exc),
			})
		except KnowledgeError as exc:
			return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
				"error": "knowledge_unavailable", "message": str(exc),
			})
		except Exception:
			_LOGGER.exception("Knowledge API request failed")
			return _response(start_response, HTTPStatus.INTERNAL_SERVER_ERROR, {
				"error": "processing_error",
			})

	return app


def _admin_dispatch(
	path: str, method: str, environ: dict[str, Any], start_response: StartResponse,
	principal: TenantPrincipal, repository: KnowledgeRepository, maximum: int,
) -> list[bytes]:
	if path == "/v1/admin/knowledge/sources" and method == "GET":
		_require_scope(principal, "knowledge:admin")
		return _response(start_response, HTTPStatus.OK, {"sources": list(
			repository.list_sources(principal.tenant_id),
		)})
	if path == "/v1/admin/knowledge/documents" and method == "GET":
		_require_scope(principal, "knowledge:admin")
		return _response(start_response, HTTPStatus.OK, {"documents": list(
			repository.list_documents(principal.tenant_id),
		)})
	if path == "/v1/admin/knowledge/sources" and method == "POST":
		_require_scope(principal, "knowledge:admin")
		source = _read_json(environ, maximum)
		repository.register_source(principal.tenant_id, source, principal.subject)
		return _response(start_response, HTTPStatus.CREATED, {
			"source_id": source["source_id"], "review_status": "pending",
		})
	if path == "/v1/admin/knowledge/documents" and method == "POST":
		_require_scope(principal, "knowledge:admin")
		payload = _read_json(environ, maximum)
		if set(payload) != {"source_id", "file_name", "content_base64", "item_metadata"}:
			raise ValueError("Document ingestion request fields are invalid")
		file_name = payload["file_name"]
		if not isinstance(file_name, str) or file_name.rsplit(".", 1)[-1].casefold() not in {
			"txt", "md", "markdown", "json", "jsonl", "ndjson", "csv",
			"html", "htm", "pdf", "docx",
		}:
			raise ValueError("Document file type is not supported")
		try:
			content = base64.b64decode(payload["content_base64"], validate=True)
		except (TypeError, binascii.Error) as exc:
			raise ValueError("content_base64 must be valid base64") from exc
		result = repository.ingest_bytes(
			principal.tenant_id, payload["source_id"], file_name,
			content, payload["item_metadata"], principal.subject,
		)
		return _response(start_response, HTTPStatus.ACCEPTED, {
			"document_id": result.document_id, "status": result.status,
			"item_ids": list(result.item_ids), "error": result.error,
		})
	if path == "/v1/admin/knowledge/source-review" and method == "POST":
		_require_scope(principal, "knowledge:review")
		payload = _read_json(environ, maximum)
		required = {
			"source_id", "decision", "reviewer_role", "reviewed_on",
			"clinical_review_status",
		}
		if not required.issubset(payload) or set(payload) - required - {"notes_ref"}:
			raise ValueError("Source review request fields are invalid")
		source = repository.review_source(
			principal.tenant_id, payload["source_id"], payload["decision"],
			principal.subject, payload["reviewer_role"], payload["reviewed_on"],
			clinical_review_status=payload["clinical_review_status"],
			notes_ref=payload.get("notes_ref"),
		)
		return _response(start_response, HTTPStatus.OK, {
			"source_id": source["source_id"], "record_version": source["record_version"],
			"review_status": source["review_status"],
		})
	if path == "/v1/admin/knowledge/source-update" and method == "POST":
		_require_scope(principal, "knowledge:admin")
		payload = _read_json(environ, maximum)
		if set(payload) != {"source_id", "metadata"}:
			raise ValueError("Source update request fields are invalid")
		source = repository.update_source(
			principal.tenant_id, payload["source_id"], payload["metadata"], principal.subject,
		)
		return _response(start_response, HTTPStatus.ACCEPTED, {
			"source_id": source["source_id"], "record_version": source["record_version"],
			"review_status": source["review_status"],
		})
	if path == "/v1/admin/knowledge/item-review" and method == "POST":
		_require_scope(principal, "knowledge:review")
		payload = _read_json(environ, maximum)
		required = {
			"item_id", "decision", "reviewer_role", "reviewed_on",
			"clinical_review_status",
		}
		if not required.issubset(payload) or set(payload) - required - {"notes_ref"}:
			raise ValueError("Item review request fields are invalid")
		item = repository.review_item(
			principal.tenant_id, payload["item_id"], payload["decision"],
			principal.subject, payload["reviewer_role"], payload["reviewed_on"],
			clinical_review_status=payload["clinical_review_status"],
			notes_ref=payload.get("notes_ref"),
		)
		return _response(start_response, HTTPStatus.OK, {
			"item_id": item["item_id"], "record_version": item["record_version"],
			"review_status": item["review_status"], "index_status": item["index_status"],
		})
	if path == "/v1/admin/knowledge/source-withdraw" and method == "POST":
		_require_scope(principal, "knowledge:review")
		payload = _read_json(environ, maximum)
		if set(payload) != {"source_id", "reason"}:
			raise ValueError("Source withdrawal fields are invalid")
		source = repository.withdraw_source(
			principal.tenant_id, payload["source_id"], principal.subject, payload["reason"],
		)
		return _response(start_response, HTTPStatus.OK, {
			"source_id": source["source_id"], "record_version": source["record_version"],
			"review_status": source["review_status"],
		})
	if path == "/v1/admin/knowledge/item-update" and method == "POST":
		_require_scope(principal, "knowledge:review")
		payload = _read_json(environ, maximum)
		if set(payload) != {"item_id", "content", "metadata"}:
			raise ValueError("Item update fields are invalid")
		item = repository.update_item(
			principal.tenant_id, payload["item_id"], payload["content"],
			payload["metadata"], principal.subject,
		)
		return _response(start_response, HTTPStatus.ACCEPTED, {
			"item_id": item["item_id"], "record_version": item["record_version"],
			"review_status": item["review_status"],
		})
	if path == "/v1/admin/knowledge/document-reprocess" and method == "POST":
		_require_scope(principal, "knowledge:admin")
		payload = _read_json(environ, maximum)
		if set(payload) != {"document_id", "item_metadata"}:
			raise ValueError("Document reprocessing fields are invalid")
		result = repository.reprocess_document(
			principal.tenant_id, payload["document_id"],
			payload["item_metadata"], principal.subject,
		)
		return _response(start_response, HTTPStatus.ACCEPTED, {
			"document_id": result.document_id, "status": result.status,
			"item_ids": list(result.item_ids), "error": result.error,
		})
	if path == "/v1/admin/knowledge/audit" and method == "GET":
		_require_scope(principal, "knowledge:audit")
		return _response(start_response, HTTPStatus.OK, {"events": list(
			repository.audit_events(principal.tenant_id),
		)})
	raise ValueError("Unsupported knowledge administration route")


def _authenticate(environ: dict[str, Any], authenticate: Authenticator) -> TenantPrincipal | None:
	parts = environ.get("HTTP_AUTHORIZATION", "").split()
	if len(parts) != 2 or parts[0].casefold() != "bearer":
		return None
	try:
		principal = authenticate(parts[1])
	except Exception as exc:  # noqa: BLE001 - auth failures must fail closed at the API boundary.
		_LOGGER.warning("Knowledge API authentication failed error_type=%s", type(exc).__name__)
		return None
	return principal if isinstance(principal, TenantPrincipal) else None


def _require_scope(principal: TenantPrincipal, scope: str) -> None:
	if scope not in principal.scopes:
		raise PermissionError("Missing required scope")


def _read_json(environ: dict[str, Any], maximum: int) -> dict[str, Any]:
	if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().casefold() != "application/json":
		raise ValueError("Content-Type must be application/json")
	try:
		length = int(environ.get("CONTENT_LENGTH", ""))
	except ValueError as exc:
		raise ValueError("A valid Content-Length is required") from exc
	if length < 0 or length > maximum:
		raise ValueError("Request body exceeds configured limits")
	body = environ["wsgi.input"].read(length)
	value = strict_json_loads(body)
	if not isinstance(value, dict):
		raise TypeError("Request body must be a JSON object")
	return value


def _serialize_search(result: Any) -> dict[str, Any]:
	return {
		"requested_mode": result.requested_mode,
		"used_modes": list(result.used_modes),
		"semantic_available": result.semantic_available,
		"results": [{
			"chunk_id": chunk.chunk_id,
			"item_id": chunk.item_id,
			"item_version": chunk.item_version,
			"text": chunk.text,
			"score": chunk.score,
			"metadata": chunk.metadata,
			"source": {
				"source_id": chunk.source.get("source_id"),
				"record_version": chunk.source.get("record_version"),
				"current_record_version": chunk.source.get("current_record_version"),
				"title": chunk.source.get("title"),
				"publisher": chunk.source.get("publisher"),
				"source_url": chunk.source.get("source_url"),
				"doi_or_identifier": chunk.source.get("doi_or_identifier"),
				"license": {
					"name": chunk.source.get("license", {}).get("name"),
					"version": chunk.source.get("license", {}).get("version"),
					"attribution_requirements": chunk.source.get("license", {}).get(
						"attribution_requirements",
					),
				},
			},
			"source_locator": chunk.source_locator,
		} for chunk in result.chunks],
	}


def _response(
	start_response: StartResponse, status: HTTPStatus, body: dict[str, Any],
	extra_headers: list[tuple[str, str]] | None = None,
) -> list[bytes]:
	encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
	headers = [
		("Content-Type", "application/json; charset=utf-8"),
		("Content-Length", str(len(encoded))),
		("Cache-Control", "no-store"),
		("X-Content-Type-Options", "nosniff"),
	]
	if extra_headers:
		headers.extend(extra_headers)
	start_response(f"{status.value} {status.phrase}", headers)
	return [encoded]


def _taxonomy_version(repository: KnowledgeRepository) -> str:
	import json

	path = repository.knowledge_dir / "taxonomy" / "domains.json"
	return json.loads(path.read_text(encoding="utf-8"))["taxonomy_version"]
