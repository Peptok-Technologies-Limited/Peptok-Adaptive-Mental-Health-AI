from __future__ import annotations

import base64
import binascii
import json
import logging
import re
import uuid
from collections.abc import Callable
from http import HTTPStatus
from typing import Any, Protocol

from ..api import Authenticator, StartResponse
from ..api_security import strict_json_loads
from ..consent import (
	ConsentVerificationUnavailable,
	PurposeConsentChecker,
	verify_purpose_consent,
)
from ..integration import TenantPrincipal
from ..rate_limit import (
	SlidingWindowTenantRateLimiter,
	TenantRateLimiter,
)
from .rag import KnowledgeRAG
from .repository import (
	KnowledgeConflictError,
	KnowledgeError,
	KnowledgeNotFoundError,
	KnowledgeRepository,
)

_LOGGER = logging.getLogger(__name__)
_MAX_REQUEST_BYTES = 5_000_000
_MAX_CONVERSATION_MESSAGES = 20
_MAX_CONVERSATION_MESSAGE_CHARACTERS = 4_000
_MAX_CONVERSATION_CHARACTERS = 16_000
_MAX_QUERY_CHARACTERS = 4_000
_OPAQUE_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_CONVERSATION_PURPOSE = "pamha.conversation.process"


class SafetyEscalationRouter(Protocol):
	"""Route an opaque safety decision to the host application's approved workflow."""

	def route(
		self, principal: TenantPrincipal, *, request_id: str, decision_ref: str,
	) -> str: ...


def create_wsgi_app(
	repository: KnowledgeRepository,
	authenticate: Authenticator,
	*,
	rag: KnowledgeRAG | None = None,
	escalation_router: SafetyEscalationRouter | None = None,
	conversation_consent_verifier: PurposeConsentChecker | None = None,
	max_request_bytes: int = _MAX_REQUEST_BYTES,
	rate_limiter: TenantRateLimiter | None = None,
) -> Callable[..., list[bytes]]:
	"""Create authenticated knowledge and reviewer APIs; tenant identity is never body-supplied."""
	if not isinstance(max_request_bytes, int) or isinstance(max_request_bytes, bool) or max_request_bytes < 1:
		raise ValueError("max_request_bytes must be positive")
	if conversation_consent_verifier is not None and not callable(
		getattr(conversation_consent_verifier, "is_authorized", None)
	):
		raise TypeError("conversation_consent_verifier must implement is_authorized")
	limiter = rate_limiter or SlidingWindowTenantRateLimiter(max_requests=120)

	def app(environ: dict[str, Any], start_response: StartResponse) -> list[bytes]:
		path = environ.get("PATH_INFO", "")
		method = environ.get("REQUEST_METHOD", "")
		request_id = _opaque_request_id(environ.get("HTTP_X_CORRELATION_ID"))
		if path == "/v1/knowledge/health/live" and method == "GET":
			return _response(start_response, HTTPStatus.OK, {
				"status": "alive", "request_id": request_id,
			})
		if path == "/v1/knowledge/health/ready" and method == "GET":
			try:
				repository.health_check()
			except Exception as exc:  # noqa: BLE001 - readiness checks fail closed and return only error type.
				_LOGGER.error("Knowledge readiness check failed error_type=%s", type(exc).__name__)
				return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
					"status": "not_ready", "request_id": request_id,
				})
			return _response(start_response, HTTPStatus.OK, {
				"status": "ready", "request_id": request_id,
			})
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
					"subdomains": list(repository.taxonomy.subdomains.values()),
					"collections": list(repository.taxonomy.collections.values()),
				})
			if path == "/v1/knowledge/taxonomy/mental-health-issues" and method == "GET":
				_require_scope(principal, "knowledge:read")
				return _response(start_response, HTTPStatus.OK, {
					"taxonomy_version": _taxonomy_version(repository),
					"catalogue": repository.taxonomy.issue_catalog,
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
			if path == "/v1/knowledge/conversations" and method == "POST":
				_require_scope(principal, "knowledge:read")
				_require_scope(principal, "knowledge:answer")
				if rag is None:
					return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
						"error": "conversation_unavailable",
						"message": "A configured safety-gated knowledge service is required.",
					})
				if conversation_consent_verifier is None:
					return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
						"error": "authorization_unavailable",
						"message": "A trusted host consent verifier is required.",
					})
				payload = _read_json(environ, max_request_bytes)
				if not {"messages", "subject_ref", "consent_ref"}.issubset(payload) or set(payload) - {
					"messages", "subject_ref", "consent_ref", "filters", "top_k",
					"mode", "purpose", "input_mode",
				}:
					raise ValueError("Conversation request fields are invalid")
				subject_ref = payload["subject_ref"]
				consent_ref = payload["consent_ref"]
				if (
					not isinstance(subject_ref, str)
					or not _OPAQUE_REFERENCE.fullmatch(subject_ref)
					or not isinstance(consent_ref, str)
					or not _OPAQUE_REFERENCE.fullmatch(consent_ref)
				):
					raise ValueError("subject_ref and consent_ref must be opaque references")
				if not verify_purpose_consent(
					conversation_consent_verifier,
					principal.tenant_id,
					subject_ref,
					consent_ref,
					_CONVERSATION_PURPOSE,
				):
					raise PermissionError("Active conversation-processing consent is required")
				query = _conversation_query(payload["messages"])
				input_mode = payload.get("input_mode", "text")
				if input_mode not in {"text", "voice_transcript"}:
					raise ValueError("input_mode must be text or voice_transcript")
				purpose = payload.get("purpose", "internal")
				if purpose == "third_party":
					_require_scope(principal, "knowledge:redistribute")
				request_id = uuid.uuid4().hex
				from ..intelligence.contracts import EngineRequestContext

				inference_context = EngineRequestContext(
					principal=principal,
					request_id=request_id,
					purpose=_CONVERSATION_PURPOSE,
					subject_ref=subject_ref,
					consent_ref=consent_ref,
				)
				result = rag.answer(
					principal.tenant_id, query, filters=payload.get("filters"),
					top_k=payload.get("top_k", 5), mode=payload.get("mode", "hybrid"),
					purpose=purpose, inference_context=inference_context,
				)
				if result.status == "safety_unavailable":
					return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
						"error": "safety_unavailable", "request_id": request_id,
						"reply": "", "escalation_required": False,
					})
				if result.status == "escalation_required":
					return _route_conversation_escalation(
						start_response, principal, request_id, result, escalation_router,
						input_mode,
					)
				if result.status in {"grounded", "no_reliable_knowledge"}:
					repository.record_retrieval(
						principal.tenant_id, principal.subject,
						payload.get("mode", "hybrid"), len(result.citations),
					)
				return _response(start_response, HTTPStatus.OK, {
					"request_id": request_id,
					"input_mode": input_mode,
					"output_format": "text",
					"stateless": True,
					"status": result.status,
					"reply": result.answer,
					"citations": list(result.citations),
					"limitations": list(result.limitations),
					"escalation_required": result.escalation_required,
					"handoff_status": None,
					"handoff_ref": None,
				})
			if path.startswith("/v1/admin/knowledge/"):
				return _admin_dispatch(
					path, method, environ, start_response, principal, repository, max_request_bytes,
				)
			return _response(start_response, HTTPStatus.NOT_FOUND, {"error": "not_found"})
		except ConsentVerificationUnavailable:
			return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
				"error": "authorization_unavailable",
			})
		except PermissionError:
			return _response(start_response, HTTPStatus.FORBIDDEN, {"error": "forbidden"})
		except KnowledgeNotFoundError:
			return _response(start_response, HTTPStatus.NOT_FOUND, {"error": "not_found"})
		except KnowledgeConflictError as exc:
			return _response(start_response, HTTPStatus.CONFLICT, {
				"error": "version_conflict", "message": str(exc),
			})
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


def _conversation_query(messages: Any) -> str:
	if not isinstance(messages, list) or not 1 <= len(messages) <= _MAX_CONVERSATION_MESSAGES:
		raise ValueError(
			f"messages must contain between 1 and {_MAX_CONVERSATION_MESSAGES} turns"
		)
	if not isinstance(messages[-1], dict) or messages[-1].get("role") != "user":
		raise ValueError("The final conversation message must be from the user")
	parts: list[str] = []
	for message in messages:
		if not isinstance(message, dict) or set(message) != {"role", "content"}:
			raise ValueError("Each message must contain only role and content")
		role, content = message["role"], message["content"]
		if role not in {"user", "assistant"}:
			raise ValueError("Message role must be user or assistant")
		if not isinstance(content, str) or not content.strip():
			raise ValueError("Message content must be non-empty text")
		if len(content) > _MAX_CONVERSATION_MESSAGE_CHARACTERS:
			raise ValueError("A conversation message exceeds the configured character limit")
		parts.append(f"{role}: {content}")
	query = "\n".join(parts)
	if len(query) > _MAX_CONVERSATION_CHARACTERS:
		raise ValueError("Conversation exceeds the configured character limit")
	return query


def _route_conversation_escalation(
	start_response: StartResponse,
	principal: TenantPrincipal,
	request_id: str,
	result: Any,
	router: SafetyEscalationRouter | None,
	input_mode: str,
) -> list[bytes]:
	base = {
		"request_id": request_id,
		"input_mode": input_mode,
		"output_format": "text",
		"stateless": True,
		"status": "escalation_required",
		"reply": "",
		"citations": [],
		"limitations": [
			"Use the host application's approved safety response and verified local resources.",
		],
		"escalation_required": True,
	}
	decision_ref = result.safety_decision_ref
	if router is None or not isinstance(decision_ref, str) or not _OPAQUE_REFERENCE.fullmatch(decision_ref):
		return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
			**base, "error": "escalation_unavailable", "handoff_status": "unavailable",
			"handoff_ref": None,
		})
	handoff_ref = router.route(
		principal, request_id=request_id, decision_ref=decision_ref,
	)
	if not isinstance(handoff_ref, str) or not _OPAQUE_REFERENCE.fullmatch(handoff_ref):
		_LOGGER.error("Conversation safety router returned an invalid handoff reference")
		return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
			**base, "error": "escalation_unavailable", "handoff_status": "unavailable",
			"handoff_ref": None,
		})
	return _response(start_response, HTTPStatus.OK, {
		**base, "handoff_status": "routed", "handoff_ref": handoff_ref,
	})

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
			"source_id": source["source_id"], "record_version": source["record_version"],
			"review_status": "pending",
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
			"item_ids": list(result.item_ids),
			"item_versions": dict(result.item_versions),
			"error": result.error,
		})
	if path == "/v1/admin/knowledge/source-review" and method == "POST":
		_require_reviewer(principal, "knowledge:review:rights", "knowledge_rights_reviewer")
		payload = _read_json(environ, maximum)
		required = {"source_id", "decision", "reviewed_on", "expected_version"}
		if not required.issubset(payload) or set(payload) - required - {"notes_ref"}:
			raise ValueError("Source review request fields are invalid")
		source = repository.review_source_rights(
			principal.tenant_id, payload["source_id"], payload["decision"],
			principal.subject, payload["reviewed_on"], payload["expected_version"],
			notes_ref=payload.get("notes_ref"),
		)
		return _response(start_response, HTTPStatus.OK, {
			"source_id": source["source_id"], "record_version": source["record_version"],
			"review_status": source["review_status"],
			"rights_review_status": source["rights_review"]["status"],
			"clinical_review_status": source["clinical_review"]["status"],
		})
	if path == "/v1/admin/knowledge/source-clinical-review" and method == "POST":
		_require_reviewer(principal, "knowledge:review:clinical", "knowledge_clinical_reviewer")
		payload = _read_json(environ, maximum)
		required = {"source_id", "decision", "reviewed_on", "expected_version"}
		if not required.issubset(payload) or set(payload) - required - {"notes_ref"}:
			raise ValueError("Source clinical review request fields are invalid")
		source = repository.review_source_clinical(
			principal.tenant_id, payload["source_id"], payload["decision"],
			principal.subject, payload["reviewed_on"], payload["expected_version"],
			notes_ref=payload.get("notes_ref"),
		)
		return _response(start_response, HTTPStatus.OK, {
			"source_id": source["source_id"], "record_version": source["record_version"],
			"review_status": source["review_status"],
			"rights_review_status": source["rights_review"]["status"],
			"clinical_review_status": source["clinical_review"]["status"],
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
		required = {"item_id", "decision", "reviewed_on", "expected_version"}
		if not required.issubset(payload) or set(payload) - required - {"notes_ref"}:
			raise ValueError("Item review request fields are invalid")
		item = repository.review_item(
			principal.tenant_id, payload["item_id"], payload["decision"],
			principal.subject, payload["reviewed_on"], payload["expected_version"],
			notes_ref=payload.get("notes_ref"),
		)
		return _response(start_response, HTTPStatus.OK, {
			"item_id": item["item_id"], "record_version": item["record_version"],
			"review_status": item["review_status"],
			"clinical_review_status": item["clinical_review_status"],
			"safety_review_status": item["safety_review_status"],
			"index_status": item["index_status"],
		})
	if path == "/v1/admin/knowledge/item-clinical-review" and method == "POST":
		_require_reviewer(principal, "knowledge:review:clinical", "knowledge_clinical_reviewer")
		payload = _read_json(environ, maximum)
		required = {"item_id", "decision", "reviewed_on", "expected_version"}
		if not required.issubset(payload) or set(payload) - required - {"notes_ref"}:
			raise ValueError("Item clinical review request fields are invalid")
		item = repository.review_item_clinical(
			principal.tenant_id, payload["item_id"], payload["decision"],
			principal.subject, payload["reviewed_on"], payload["expected_version"],
			notes_ref=payload.get("notes_ref"),
		)
		return _response(start_response, HTTPStatus.OK, {
			"item_id": item["item_id"], "record_version": item["record_version"],
			"clinical_review_status": item["clinical_review_status"],
			"safety_review_status": item["safety_review_status"],
		})
	if path == "/v1/admin/knowledge/item-safety-review" and method == "POST":
		_require_reviewer(principal, "knowledge:review:safety", "knowledge_safety_reviewer")
		payload = _read_json(environ, maximum)
		required = {"item_id", "decision", "reviewed_on", "expected_version"}
		if not required.issubset(payload) or set(payload) - required - {"notes_ref"}:
			raise ValueError("Item safety review request fields are invalid")
		item = repository.review_item_safety(
			principal.tenant_id, payload["item_id"], payload["decision"],
			principal.subject, payload["reviewed_on"], payload["expected_version"],
			notes_ref=payload.get("notes_ref"),
		)
		return _response(start_response, HTTPStatus.OK, {
			"item_id": item["item_id"], "record_version": item["record_version"],
			"safety_review_status": item["safety_review_status"],
			"index_status": item["index_status"],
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
	if path == "/v1/admin/knowledge/subjects/delete" and method == "POST":
		_require_scope(principal, "knowledge:admin")
		payload = _read_json(environ, maximum)
		if set(payload) != {"subject_ref"}:
			raise ValueError("Subject deletion request accepts subject_ref only")
		if not isinstance(payload["subject_ref"], str) or not payload["subject_ref"].strip():
			raise ValueError("subject_ref must be a non-empty string")
		deleted = repository.delete_subject(
			principal.tenant_id, payload["subject_ref"], actor=principal.subject,
		)
		return _response(start_response, HTTPStatus.OK, {
			"subject_ref": payload["subject_ref"], "deleted_knowledge_records": deleted,
		})
	raise ValueError("Unsupported knowledge administration route")


def _opaque_request_id(value: Any) -> str:
	if isinstance(value, str) and _OPAQUE_REFERENCE.fullmatch(value):
		return value
	return uuid.uuid4().hex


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


def _require_reviewer(principal: TenantPrincipal, scope: str, role: str) -> None:
	_require_scope(principal, scope)
	if role not in principal.roles:
		raise PermissionError("Missing required reviewer role")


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
