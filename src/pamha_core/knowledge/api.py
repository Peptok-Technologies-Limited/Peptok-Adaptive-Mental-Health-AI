from __future__ import annotations

import base64
import binascii
import json
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Protocol

from ..api import Authenticator, StartResponse
from ..api_security import strict_json_loads
from ..consent import (
	ConsentVerificationUnavailable,
	PurposeConsentChecker,
)
from ..integration import TenantPrincipal
from ..intelligence.contracts import EngineRequestContext
from ..rate_limit import (
	RateLimitUnavailable,
	TenantRateLimiter,
	check_tenant_rate_limit,
	configure_tenant_rate_limiter,
)
from .orchestration import (
	ANSWER_PURPOSE,
	HandoffReceipt,
	KnowledgeAnswerOutcome,
	SafetyEscalationRouter,
	acknowledge_handoff,
	answer_with_handoff,
	get_handoff_status,
	retry_handoff,
	serialize_handoff,
	validate_escalation_router,
)
from .rag import KnowledgeRAG
from .repository import (
	KnowledgeConflictError,
	KnowledgeErasureIncompleteError,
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
_VOICE_MEDIA_TYPES = frozenset({
	"audio/wav", "audio/x-wav", "audio/mpeg", "audio/mp3",
	"audio/ogg", "audio/mp4", "audio/webm",
})
_MAX_VOICE_AUDIO_BYTES = 2_000_000


@dataclass(frozen=True)
class VoiceAudio:
	media_type: str
	content_base64: str

	def __post_init__(self) -> None:
		if self.media_type not in _VOICE_MEDIA_TYPES:
			raise ValueError("Unsupported synthesized voice media type")
		try:
			content = base64.b64decode(self.content_base64, validate=True)
		except (TypeError, binascii.Error) as exc:
			raise ValueError("Voice audio content must be valid base64") from exc
		if not content or len(content) > _MAX_VOICE_AUDIO_BYTES:
			raise ValueError("Synthesized voice audio exceeds the configured size limit")


class VoiceTranscriptionProvider(Protocol):
	def transcribe(
		self,
		principal: TenantPrincipal,
		*,
		audio: bytes,
		media_type: str,
		language: str | None,
	) -> str: ...


class VoiceSynthesisProvider(Protocol):
	def synthesize(
		self,
		principal: TenantPrincipal,
		*,
		text: str,
		language: str | None,
		voice_profile: str | None,
	) -> VoiceAudio: ...


def create_wsgi_app(
	repository: KnowledgeRepository,
	authenticate: Authenticator,
	*,
	rag: KnowledgeRAG | None = None,
	escalation_router: SafetyEscalationRouter | None = None,
	conversation_consent_verifier: PurposeConsentChecker | None = None,
	answer_consent_verifier: PurposeConsentChecker | None = None,
	voice_transcriber: VoiceTranscriptionProvider | None = None,
	voice_synthesizer: VoiceSynthesisProvider | None = None,
	max_request_bytes: int = _MAX_REQUEST_BYTES,
	rate_limiter: TenantRateLimiter | None = None,
) -> Callable[..., list[bytes]]:
	"""Create the authenticated Knowledge APIs.

	``answer_consent_verifier`` is shared across answer and conversation routes;
	``conversation_consent_verifier`` remains as a compatibility alias.
	"""
	if not isinstance(max_request_bytes, int) or isinstance(max_request_bytes, bool) or max_request_bytes < 1:
		raise ValueError("max_request_bytes must be positive")
	if voice_transcriber is None or voice_synthesizer is None:
		from .voice import create_builtin_voice_providers
		builtin_transcriber, builtin_synthesizer = create_builtin_voice_providers()
		if voice_transcriber is None:
			voice_transcriber = builtin_transcriber
		if voice_synthesizer is None:
			voice_synthesizer = builtin_synthesizer
	validate_escalation_router(escalation_router)
	if (
		answer_consent_verifier is not None
		and conversation_consent_verifier is not None
		and answer_consent_verifier is not conversation_consent_verifier
	):
		raise ValueError("Configure only one Knowledge answer consent verifier")
	consent_verifier = (
		answer_consent_verifier
		if answer_consent_verifier is not None
		else conversation_consent_verifier
	)
	if rag is None or consent_verifier is None:
		from .external import create_external_converse_rag
		external_converse = create_external_converse_rag(repository)
		if external_converse is not None:
			external_rag, external_consent = external_converse
			if rag is None:
				rag = external_rag
			if consent_verifier is None:
				consent_verifier = external_consent
	if consent_verifier is not None and not callable(
		getattr(consent_verifier, "is_authorized", None)
	):
		raise TypeError("answer_consent_verifier must implement is_authorized")
	if voice_transcriber is not None and not callable(
		getattr(voice_transcriber, "transcribe", None)
	):
		raise TypeError("voice_transcriber must implement transcribe")
	if voice_synthesizer is not None and not callable(
		getattr(voice_synthesizer, "synthesize", None)
	):
		raise TypeError("voice_synthesizer must implement synthesize")
	limiter = configure_tenant_rate_limiter(rate_limiter)

	def app(environ: dict[str, Any], start_response: StartResponse) -> list[bytes]:
		path = environ.get("PATH_INFO", "")
		method = environ.get("REQUEST_METHOD", "")
		if path == "/v1/converse/conversations":
			path = "/v1/knowledge/conversations"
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
		try:
			decision = check_tenant_rate_limit(limiter, principal.tenant_id)
		except RateLimitUnavailable:
			return _response(
				start_response, HTTPStatus.SERVICE_UNAVAILABLE,
				{"error": "rate_limiter_unavailable"},
			)
		if not decision.allowed:
			return _response(start_response, HTTPStatus.TOO_MANY_REQUESTS,
							 {"error": "rate_limited"},
							 [("Retry-After", str(decision.retry_after_seconds))])
		try:
			if path.startswith("/v1/knowledge/escalations/"):
				return _handoff_dispatch(
					path, method, environ, start_response, principal,
					escalation_router, request_id, max_request_bytes,
				)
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
				if consent_verifier is None:
					return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
						"error": "authorization_unavailable",
						"message": "A trusted host consent verifier is required.",
					})
				payload = _read_json(environ, max_request_bytes)
				if not {"query", "subject_ref", "consent_ref"}.issubset(payload) or set(payload) - {
					"query", "subject_ref", "consent_ref", "filters", "top_k", "mode", "purpose",
				}:
					raise ValueError("Answer request fields are invalid")
				subject_ref, consent_ref = _answer_references(payload)
				if payload.get("purpose", "internal") == "third_party":
					_require_scope(principal, "knowledge:redistribute")
				context = _answer_context(
					principal, request_id, subject_ref, consent_ref,
				)
				outcome = answer_with_handoff(
					rag, context, consent_verifier, escalation_router,
					payload["query"],
					filters=payload.get("filters"), top_k=payload.get("top_k", 5),
					mode=payload.get("mode", "hybrid"), purpose=payload.get("purpose", "internal"),
				)
				if outcome.response.status == "safety_unavailable":
					body = _serialize_answer(outcome)
					body["request_id"] = request_id
					return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
						"error": "safety_unavailable", **body,
					})
				if outcome.response.status in {"grounded", "no_reliable_knowledge"}:
					repository.record_retrieval(
						principal.tenant_id, principal.subject,
						payload.get("mode", "hybrid"), len(outcome.response.citations),
					)
				status = _answer_http_status(outcome)
				body = _serialize_answer(outcome)
				body["request_id"] = request_id
				if outcome.dispatch_failed:
					body["error"] = "escalation_unavailable"
				return _response(start_response, status, body)
			if path == "/v1/knowledge/conversations" and method == "POST":
				_require_scope(principal, "knowledge:read")
				_require_scope(principal, "knowledge:answer")
				if rag is None:
					return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
						"error": "conversation_unavailable",
						"message": "A configured safety-gated knowledge service is required.",
					})
				if consent_verifier is None:
					return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
						"error": "authorization_unavailable",
						"message": "A trusted host consent verifier is required.",
					})
				payload = _read_json(environ, max_request_bytes)
				input_mode = payload.get("input_mode", "text")
				required = {"subject_ref", "consent_ref"}
				if input_mode not in {"text", "voice_transcript", "voice"}:
					raise ValueError("input_mode must be text, voice, or voice_transcript")
				if input_mode in {"text", "voice_transcript"}:
					required.add("messages")
				elif "audio" not in payload:
					raise ValueError("voice input requires an audio object")
				if not required.issubset(payload) or set(payload) - {
					"messages", "subject_ref", "consent_ref", "filters", "top_k",
					"mode", "purpose", "input_mode", "audio", "voice_output",
					"language", "voice_profile",
				}:
					raise ValueError("Conversation request fields are invalid")
				if "voice_output" in payload and not isinstance(payload["voice_output"], bool):
					raise ValueError("voice_output must be a boolean")
				for field in ("language", "voice_profile"):
					if field in payload and (
						not isinstance(payload[field], str)
						or not 1 <= len(payload[field]) <= 35
					):
						raise ValueError(f"{field} must be a short string")
				subject_ref, consent_ref = _answer_references(payload)
				if input_mode == "voice":
					transcript = _transcribe_conversation_audio(
						principal,
						payload["audio"],
						payload.get("language"),
						voice_transcriber,
					)
					history = payload.get("messages", [])
					messages = _append_voice_message(history, transcript)
					transcript_text = transcript
				else:
					messages = payload["messages"]
					transcript_text = None
				query = _conversation_query(messages)
				purpose = payload.get("purpose", "internal")
				if purpose == "third_party":
					_require_scope(principal, "knowledge:redistribute")
				context = _answer_context(
					principal, request_id, subject_ref, consent_ref,
				)
				outcome = answer_with_handoff(
					rag, context, consent_verifier, escalation_router,
					query, filters=payload.get("filters"),
					top_k=payload.get("top_k", 5), mode=payload.get("mode", "hybrid"),
					purpose=purpose,
				)
				if outcome.response.status == "safety_unavailable":
					return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
						"error": "safety_unavailable",
						**_serialize_conversation(
							outcome, request_id, input_mode,
							transcript=transcript_text,
						),
					})
				if outcome.response.status in {"grounded", "no_reliable_knowledge"}:
					repository.record_retrieval(
						principal.tenant_id, principal.subject,
						payload.get("mode", "hybrid"), len(outcome.response.citations),
					)
				status = _answer_http_status(outcome)
				body = _serialize_conversation(
					outcome, request_id, input_mode,
					transcript=transcript_text,
				)
				if payload.get("voice_output", False) and body["reply"]:
					if not isinstance(payload["voice_output"], bool):
						raise ValueError("voice_output must be a boolean")
					if voice_synthesizer is None:
						return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
							"error": "voice_synthesis_unavailable",
							"message": "A voice synthesis provider is required for voice output.",
							**body,
						})
					try:
						voice = voice_synthesizer.synthesize(
							principal,
							text=body["reply"],
							language=payload.get("language"),
							voice_profile=payload.get("voice_profile"),
						)
					except Exception as exc:
						_LOGGER.error(
							"Voice synthesis failed error_type=%s",
							type(exc).__name__,
						)
						return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
							"error": "voice_synthesis_unavailable",
							**body,
						})
					if not isinstance(voice, VoiceAudio):
						return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
							"error": "voice_synthesis_unavailable",
							**body,
						})
					body["output_format"] = "audio"
					body["audio"] = {
						"media_type": voice.media_type,
						"content_base64": voice.content_base64,
					}
				if outcome.dispatch_failed:
					body["error"] = "escalation_unavailable"
				return _response(start_response, status, body)
			if path.startswith("/v1/admin/knowledge/"):
				return _admin_dispatch(
					path, method, environ, start_response, principal, repository, max_request_bytes,
				)
			return _response(start_response, HTTPStatus.NOT_FOUND, {"error": "not_found"})
		except ConsentVerificationUnavailable:
			return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
				"error": "authorization_unavailable",
			})
		except _VoiceProviderUnavailable as exc:
			return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
				"error": str(exc),
			})
		except PermissionError:
			return _response(start_response, HTTPStatus.FORBIDDEN, {"error": "forbidden"})
		except KnowledgeNotFoundError:
			return _response(start_response, HTTPStatus.NOT_FOUND, {"error": "not_found"})
		except KnowledgeConflictError as exc:
			return _response(start_response, HTTPStatus.CONFLICT, {
				"error": "version_conflict", "message": str(exc),
			})
		except KnowledgeErasureIncompleteError as exc:
			return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
				"error": "erasure_incomplete",
				"status": "partial",
				"deleted_knowledge_records": exc.deleted_records,
				"pending_raw_files": exc.pending_files,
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


def _append_voice_message(history: Any, transcript: str) -> list[dict[str, str]]:
	if history is None:
		history = []
	if not isinstance(history, list):
		raise ValueError("messages must be an array")
	if len(history) >= _MAX_CONVERSATION_MESSAGES:
		raise ValueError(
			f"messages must contain fewer than {_MAX_CONVERSATION_MESSAGES} turns"
		)
	if history and (
		not isinstance(history[-1], dict)
		or history[-1].get("role") != "assistant"
	):
		raise ValueError("Voice history must end with an assistant message")
	return [*history, {"role": "user", "content": transcript}]


def _transcribe_conversation_audio(
	principal: TenantPrincipal,
	audio: Any,
	language: Any,
	provider: VoiceTranscriptionProvider | None,
) -> str:
	if provider is None:
		raise _VoiceProviderUnavailable("voice_transcription_unavailable")
	if not isinstance(audio, dict) or set(audio) - {
		"content_base64", "media_type", "language",
	} or not {"content_base64", "media_type"} .issubset(audio):
		raise ValueError("audio requires content_base64 and media_type")
	content_base64 = audio["content_base64"]
	media_type = audio["media_type"]
	if not isinstance(content_base64, str) or not isinstance(media_type, str):
		raise ValueError("audio content_base64 and media_type must be strings")
	if media_type not in _VOICE_MEDIA_TYPES:
		raise ValueError("Unsupported audio media_type")
	try:
		content = base64.b64decode(content_base64, validate=True)
	except (TypeError, binascii.Error) as exc:
		raise ValueError("audio content_base64 must be valid base64") from exc
	if not content or len(content) > _MAX_VOICE_AUDIO_BYTES:
		raise ValueError("Voice audio exceeds the configured size limit")
	provider_language = language
	if provider_language is None:
		provider_language = audio.get("language")
	if provider_language is not None and (
		not isinstance(provider_language, str)
		or not 1 <= len(provider_language) <= 35
	):
		raise ValueError("language must be a short language identifier")
	try:
		transcript = provider.transcribe(
			principal,
			audio=content,
			media_type=media_type,
			language=provider_language,
		)
	except Exception as exc:
		_LOGGER.error(
			"Voice transcription failed error_type=%s",
			type(exc).__name__,
		)
		raise _VoiceProviderUnavailable("voice_transcription_unavailable") from exc
	if not isinstance(transcript, str) or not transcript.strip():
		raise _VoiceProviderUnavailable("voice_transcription_unavailable")
	transcript = transcript.strip()
	if len(transcript) > _MAX_CONVERSATION_MESSAGE_CHARACTERS:
		raise ValueError("Transcribed voice message exceeds the configured character limit")
	return transcript


class _VoiceProviderUnavailable(Exception):
	pass


def _answer_references(payload: dict[str, Any]) -> tuple[str, str]:
	subject_ref, consent_ref = payload["subject_ref"], payload["consent_ref"]
	if (
		not isinstance(subject_ref, str)
		or not _OPAQUE_REFERENCE.fullmatch(subject_ref)
		or not isinstance(consent_ref, str)
		or not _OPAQUE_REFERENCE.fullmatch(consent_ref)
	):
		raise ValueError("subject_ref and consent_ref must be opaque references")
	return subject_ref, consent_ref


def _answer_context(
	principal: TenantPrincipal,
	request_id: str,
	subject_ref: str,
	consent_ref: str,
) -> EngineRequestContext:
	return EngineRequestContext(
		principal=principal,
		request_id=request_id,
		purpose=ANSWER_PURPOSE,
		subject_ref=subject_ref,
		consent_ref=consent_ref,
	)


def _serialize_answer(outcome: KnowledgeAnswerOutcome) -> dict[str, Any]:
	response = outcome.response
	return {
		"status": response.status,
		"answer": response.answer,
		"citations": list(response.citations),
		"limitations": list(response.limitations),
		"escalation_required": response.escalation_required,
		"dispatch_status": outcome.dispatch_status,
		"acknowledgement_status": outcome.acknowledgement_status,
		"handoff_ref": outcome.handoff_ref,
		"retry_count": outcome.retry_count,
	}


def _serialize_conversation(
	outcome: KnowledgeAnswerOutcome,
	request_id: str,
	input_mode: str,
	transcript: str | None = None,
) -> dict[str, Any]:
	body = _serialize_answer(outcome)
	body["reply"] = body.pop("answer")
	body.update({
		"request_id": request_id,
		"input_mode": input_mode,
		"output_format": "text",
		"stateless": True,
	})
	if transcript is not None:
		body["transcript"] = transcript
	return body


def _answer_http_status(outcome: KnowledgeAnswerOutcome) -> HTTPStatus:
	if outcome.dispatch_failed:
		return HTTPStatus.SERVICE_UNAVAILABLE
	if outcome.dispatch_status in {"queued", "retrying"}:
		return HTTPStatus.ACCEPTED
	return HTTPStatus.OK


def _handoff_dispatch(
	path: str,
	method: str,
	environ: dict[str, Any],
	start_response: StartResponse,
	principal: TenantPrincipal,
	router: SafetyEscalationRouter | None,
	request_id: str,
	maximum: int,
) -> list[bytes]:
	parts = path.split("/")
	if len(parts) not in {5, 6}:
		return _response(start_response, HTTPStatus.NOT_FOUND, {"error": "not_found"})
	handoff_ref = parts[4]
	action = parts[5] if len(parts) == 6 else "status"
	if not _OPAQUE_REFERENCE.fullmatch(handoff_ref):
		return _response(start_response, HTTPStatus.NOT_FOUND, {"error": "not_found"})
	operation: Callable[[], HandoffReceipt]
	if action == "status" and method == "GET" and len(parts) == 5:
		_require_scope(principal, "knowledge:escalation:read")
		if router is None:
			return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
				"error": "escalation_unavailable",
			})
		operation = lambda: get_handoff_status(
			router, principal, handoff_ref=handoff_ref,
		)
	elif action == "retry" and method == "POST" and len(parts) == 6:
		_require_scope(principal, "knowledge:escalation:manage")
		if _read_json(environ, maximum):
			raise ValueError("Retry request body must be an empty object")
		if router is None:
			return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
				"error": "escalation_unavailable",
			})
		operation = lambda: retry_handoff(
			router, principal, request_id=request_id, handoff_ref=handoff_ref,
		)
	elif action == "acknowledge" and method == "POST" and len(parts) == 6:
		_require_scope(principal, "knowledge:escalation:acknowledge")
		payload = _read_json(environ, maximum)
		if set(payload) != {"acknowledgement_ref"}:
			raise ValueError("Acknowledgement request fields are invalid")
		acknowledgement_ref = payload["acknowledgement_ref"]
		if (
			not isinstance(acknowledgement_ref, str)
			or not _OPAQUE_REFERENCE.fullmatch(acknowledgement_ref)
		):
			raise ValueError("acknowledgement_ref must be an opaque reference")
		if router is None:
			return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
				"error": "escalation_unavailable",
			})
		operation = lambda: acknowledge_handoff(
			router,
			principal,
			request_id=request_id,
			handoff_ref=handoff_ref,
			acknowledgement_ref=acknowledgement_ref,
		)
	else:
		return _response(start_response, HTTPStatus.NOT_FOUND, {"error": "not_found"})
	try:
		receipt = operation()
	except Exception as error:  # noqa: BLE001 - host workflow failures must return unavailable.
		_LOGGER.error(
			"Knowledge handoff workflow failed error_type=%s",
			type(error).__name__,
		)
		return _response(start_response, HTTPStatus.SERVICE_UNAVAILABLE, {
			"error": "escalation_unavailable",
		})
	return _response(start_response, HTTPStatus.OK, serialize_handoff(receipt))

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
			"subject_ref": payload["subject_ref"],
			"status": "complete",
			"deleted_knowledge_records": deleted,
			"pending_raw_files": 0,
		})
	raise ValueError("Unsupported knowledge administration route")


def _opaque_request_id(value: Any) -> str:
	if isinstance(value, str) and len(value) <= 128 and _OPAQUE_REFERENCE.fullmatch(value):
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
