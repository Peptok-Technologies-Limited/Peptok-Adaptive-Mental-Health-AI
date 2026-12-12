from __future__ import annotations

import base64
import io
import json
import sys
import types
from datetime import date
from pathlib import Path

from test_knowledge_repository import (
	DOCUMENT,
	KNOWLEDGE_DIR,
	item_metadata,
	source,
)

from pamha_core.consent import ConsentVerificationUnavailable
from pamha_core.integration import TenantPrincipal
from pamha_core.knowledge.api import (
	VoiceAudio,
	create_wsgi_app,
)
from pamha_core.knowledge.voice import (
	BuiltInPyttsx3Synthesizer,
	BuiltInWhisperTranscriber,
	create_builtin_voice_providers,
)
from pamha_core.knowledge.external import (
	ExternalAnswerValidator,
	ExternalConsentProvider,
	ExternalGenerationProvider,
	ExternalProviderConfig,
	ExternalSafetyGate,
	create_external_converse_rag,
)
from pamha_core.knowledge.rag import (
	AnswerValidation,
	GroundedDraft,
	SafetyAssessment,
)
from pamha_core.knowledge.orchestration import ANSWER_PURPOSE, HandoffReceipt
from pamha_core.knowledge.rag import KnowledgeRAG, RAGResponse
from pamha_core.knowledge.repository import KnowledgeRepository
from pamha_core.recommendations.rate_limit import SlidingWindowTenantRateLimiter

TENANT = "tenant-api"
CONVERSATION_SUBJECT = "subject:conversation-api"
CONVERSATION_CONSENT = "consent:conversation-api"


class ConversationConsent:
	def __init__(self, authorized=True, error=None):
		self.authorized = authorized
		self.error = error
		self.calls = []

	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		self.calls.append((tenant_id, subject_ref, consent_ref, purpose))
		if self.error is not None:
			raise self.error
		return self.authorized


def conversation_request(messages, **fields):
	return {
		"subject_ref": CONVERSATION_SUBJECT,
		"consent_ref": CONVERSATION_CONSENT,
		"messages": messages,
		**fields,
	}


def build_app(
	tmp_path, *, rate_limiter=None, rag=None, escalation_router=None,
	conversation_consent_verifier=None, answer_consent_verifier=None,
	voice_transcriber=None, voice_synthesizer=None,
):
	repository = KnowledgeRepository(
		tmp_path / "knowledge.sqlite", tmp_path / "documents", KNOWLEDGE_DIR,
	)
	principals = {
		"valid": TenantPrincipal(
		TENANT, "integration-client",
		frozenset({
			"knowledge:read", "knowledge:answer", "knowledge:admin", "knowledge:review",
			"knowledge:escalation:read", "knowledge:escalation:manage",
			"knowledge:escalation:acknowledge",
		}),
		),
		"rights": TenantPrincipal(
			TENANT, "rights-reviewer", frozenset({"knowledge:review:rights"}),
			frozenset({"knowledge_rights_reviewer"}),
		),
		"clinical": TenantPrincipal(
			TENANT, "clinical-reviewer", frozenset({"knowledge:review:clinical"}),
			frozenset({"knowledge_clinical_reviewer"}),
		),
		"content": TenantPrincipal(
			TENANT, "content-reviewer", frozenset({"knowledge:review"}),
		),
		"safety": TenantPrincipal(
			TENANT, "safety-reviewer", frozenset({"knowledge:review:safety"}),
			frozenset({"knowledge_safety_reviewer"}),
		),
	}
	app = create_wsgi_app(
		repository,
		lambda token: principals.get(token),
		rag=rag,
		escalation_router=escalation_router,
		conversation_consent_verifier=conversation_consent_verifier,
		answer_consent_verifier=answer_consent_verifier,
		voice_transcriber=voice_transcriber,
		voice_synthesizer=voice_synthesizer,
		rate_limiter=rate_limiter,
	)
	return app, repository


def call(app, path, method="GET", body=None, token="valid", content_type="application/json"):
	encoded = json.dumps(body).encode("utf-8") if body is not None else b""
	statuses = []
	headers = []

	def start_response(status, response_headers):
		statuses.append(status)
		headers.extend(response_headers)

	environ = {
		"PATH_INFO": path, "REQUEST_METHOD": method,
		"CONTENT_TYPE": content_type, "CONTENT_LENGTH": str(len(encoded)),
		"HTTP_AUTHORIZATION": f"Bearer {token}", "wsgi.input": io.BytesIO(encoded),
	}
	response = json.loads(b"".join(app(environ, start_response)))
	return statuses[0], response, headers


def test_knowledge_api_auth_scope_registration_review_and_search(tmp_path):
	app, repo = build_app(tmp_path)
	status, _, _ = call(app, "/v1/knowledge/domains", token="invalid")
	assert status.startswith("401")
	status, response, _ = call(app, "/v1/knowledge/domains")
	assert status.startswith("200")
	assert len(response["domains"]) == 21
	assert "subdomains" in response
	status, response, _ = call(app, "/v1/knowledge/taxonomy/mental-health-issues")
	assert status.startswith("200")
	assert len(response["catalogue"]["categories"]) == 26
	assert "provenance" not in response["catalogue"]

	source_data = source()
	status, _, _ = call(app, "/v1/admin/knowledge/sources", "POST", {
		**source_data, "tenant_id": "spoofed",
	})
	assert status.startswith("422")
	status, body, _ = call(
		app, "/v1/admin/knowledge/sources", "POST", source_data,
	)
	assert status.startswith("201")
	assert body["review_status"] == "pending"
	assert body["record_version"] == "1"
	status, _, _ = call(app, "/v1/admin/knowledge/source-review", "POST", {
		"source_id": source_data["source_id"], "decision": "approved",
		"expected_version": "1", "reviewed_on": date.today().isoformat(),
	})
	assert status.startswith("403")
	status, body, _ = call(app, "/v1/admin/knowledge/documents", "POST", {
		"source_id": source_data["source_id"], "file_name": "payload.exe",
		"content_base64": base64.b64encode(b"not executable").decode("ascii"),
		"item_metadata": item_metadata(),
	})
	assert status.startswith("422")
	assert body["error"] == "invalid_request"

	status, _, _ = call(app, "/v1/admin/knowledge/source-review", "POST", {
		"source_id": source_data["source_id"], "decision": "approved",
		"expected_version": "1", "reviewed_on": date.today().isoformat(),
		"reviewer_role": "knowledge_safety_reviewer",
	}, token="rights")
	assert status.startswith("422")
	status, reviewed, _ = call(app, "/v1/admin/knowledge/source-review", "POST", {
		"source_id": source_data["source_id"], "decision": "approved",
		"expected_version": "1", "reviewed_on": date.today().isoformat(),
	}, token="rights")
	assert status.startswith("200")
	status, reviewed, _ = call(app, "/v1/admin/knowledge/source-clinical-review", "POST", {
		"source_id": source_data["source_id"], "decision": "approved",
		"expected_version": reviewed["record_version"], "reviewed_on": date.today().isoformat(),
	}, token="clinical")
	assert status.startswith("200")
	status, uploaded, _ = call(app, "/v1/admin/knowledge/documents", "POST", {
		"source_id": source_data["source_id"], "file_name": "reference.txt",
		"content_base64": base64.b64encode(DOCUMENT).decode("ascii"),
		"item_metadata": item_metadata(),
	})
	assert status.startswith("202")
	item_id = uploaded["item_ids"][0]
	assert uploaded["item_versions"] == {item_id: "1"}
	status, _, _ = call(app, "/v1/admin/knowledge/item-review", "POST", {
		"item_id": item_id, "decision": "approved",
		"expected_version": "1", "reviewed_on": date.today().isoformat(),
		"reviewer_role": "knowledge_safety_reviewer",
	}, token="content")
	assert status.startswith("422")
	status, reviewed, _ = call(app, "/v1/admin/knowledge/item-review", "POST", {
		"item_id": item_id, "decision": "approved",
		"expected_version": "1", "reviewed_on": date.today().isoformat(),
	}, token="content")
	assert status.startswith("200")
	status, reviewed, _ = call(app, "/v1/admin/knowledge/item-clinical-review", "POST", {
		"item_id": item_id, "decision": "approved",
		"expected_version": reviewed["record_version"], "reviewed_on": date.today().isoformat(),
	}, token="clinical")
	assert status.startswith("200")
	status, _, _ = call(app, "/v1/admin/knowledge/item-safety-review", "POST", {
		"item_id": item_id, "decision": "approved",
		"expected_version": reviewed["record_version"], "reviewed_on": date.today().isoformat(),
	}, token="safety")
	assert status.startswith("200")

	status, response, _ = call(app, "/v1/knowledge/search", "POST", {"query": "sleep"})
	assert status.startswith("200")
	assert response["results"][0]["source"]["source_id"] == source_data["source_id"]
	assert "rights_review" not in response["results"][0]["source"]
	assert "reviewer_refs" not in response["results"][0]["metadata"]
	assert repo.audit_events(TENANT, entity_type="retrieval")


def test_knowledge_api_separates_admin_and_redistribution_scopes(tmp_path):
	app, _ = build_app(tmp_path)
	principal = TenantPrincipal(TENANT, "reader", frozenset({"knowledge:read"}))
	app = create_wsgi_app(
		KnowledgeRepository(tmp_path / "scope.sqlite", tmp_path / "docs", KNOWLEDGE_DIR),
		lambda _token: principal,
	)
	status, _, _ = call(app, "/v1/admin/knowledge/sources", "GET")
	assert status.startswith("403")
	status, _, _ = call(
		app, "/v1/knowledge/search", "POST",
		{"query": "sleep", "purpose": "third_party"},
	)
	assert status.startswith("403")


def test_knowledge_api_source_update_requires_review(tmp_path):
	app, _ = build_app(tmp_path)
	source_data = source()
	status, _, _ = call(app, "/v1/admin/knowledge/sources", "POST", source_data)
	assert status.startswith("201")
	status, response, _ = call(app, "/v1/admin/knowledge/source-update", "POST", {
		"source_id": source_data["source_id"],
		"metadata": {"title": "Updated synthetic source"},
	})
	assert status.startswith("202")
	assert response["record_version"] == "2"
	assert response["review_status"] == "pending"


def test_knowledge_health_subject_deletion_and_query_limits(tmp_path):
	app, repo = build_app(tmp_path)

	status, response, _ = call(app, "/v1/knowledge/health/live")
	assert status.startswith("200")
	assert response["status"] == "alive"

	status, response, _ = call(app, "/v1/knowledge/health/ready")
	assert status.startswith("200")
	assert response["status"] == "ready"

	status, response, _ = call(app, "/v1/knowledge/search", "POST", {
		"query": "x" * 4001,
	})
	assert status.startswith("422")
	assert response["error"] == "invalid_request"

	status, response, _ = call(app, "/v1/admin/knowledge/subjects/delete", "POST", {
		"subject_ref": "subject:knowledge-test",
	})
	assert status.startswith("200")
	assert response["deleted_knowledge_records"] == 0
	assert not repo.contains_subject(TENANT, "subject:knowledge-test")


def test_knowledge_api_reports_partial_raw_file_erasure_and_allows_retry(
	tmp_path, monkeypatch,
):
	app, repo = build_app(tmp_path)
	subject_ref = "integration-client"
	repo.register_source(TENANT, source(), subject_ref)
	result = repo.ingest_bytes(
		TENANT, "source-test", "reference.txt", DOCUMENT, item_metadata(), subject_ref,
	)
	with repo._connect() as connection:
		row = connection.execute(
			"SELECT raw_path FROM documents WHERE document_id = ?",
			(result.document_id,),
		).fetchone()
	raw_path = Path(row["raw_path"])
	original_unlink = Path.unlink

	def fail_raw_file_unlink(path, *args, **kwargs):
		if path == raw_path:
			raise PermissionError("test-only unlink failure")
		return original_unlink(path, *args, **kwargs)

	monkeypatch.setattr(Path, "unlink", fail_raw_file_unlink)
	status, partial, _ = call(
		app, "/v1/admin/knowledge/subjects/delete", "POST",
		{"subject_ref": subject_ref},
	)
	assert status.startswith("503")
	assert partial["error"] == "erasure_incomplete"
	assert partial["status"] == "partial"
	assert partial["deleted_knowledge_records"] > 0
	assert partial["pending_raw_files"] == 1
	assert repo.contains_subject(TENANT, subject_ref)
	assert raw_path.is_file()

	monkeypatch.setattr(Path, "unlink", original_unlink)
	status, complete, _ = call(
		app, "/v1/admin/knowledge/subjects/delete", "POST",
		{"subject_ref": subject_ref},
	)
	assert status.startswith("200")
	assert complete["status"] == "complete"
	assert complete["deleted_knowledge_records"] == 0
	assert complete["pending_raw_files"] == 0
	assert not repo.contains_subject(TENANT, subject_ref)
	assert not raw_path.exists()


def test_knowledge_api_rate_limit_and_rag_unavailable(tmp_path):
	limiter = SlidingWindowTenantRateLimiter(max_requests=1)
	app, _ = build_app(tmp_path, rate_limiter=limiter)
	status, _, _ = call(app, "/v1/knowledge/domains")
	assert status.startswith("200")
	status, _, headers = call(app, "/v1/knowledge/domains")
	assert status.startswith("429")
	assert ("Retry-After", "60") in headers


def test_conversation_api_accepts_stateless_text_and_voice_transcripts(tmp_path):
	class GroundedRAG:
		def __init__(self):
			self.calls = []

		def answer(self, tenant_id, query, **kwargs):
			self.calls.append((tenant_id, query, kwargs))
			return RAGResponse(
				"grounded", "A cited educational reply.",
				({"item_id": "approved-item"},), ("General information only.",),
			)

	rag = GroundedRAG()
	consent = ConversationConsent()
	app, repo = build_app(
		tmp_path, rag=rag, conversation_consent_verifier=consent,
	)
	status, response, _ = call(app, "/v1/knowledge/conversations", "POST", {
		**conversation_request([
			{"role": "user", "content": "I have been feeling stressed."},
			{"role": "assistant", "content": "Would you like to say more?"},
			{"role": "user", "content": "Can you suggest a coping resource?"},
		], input_mode="voice_transcript"),
	})
	assert status.startswith("200")
	assert response["input_mode"] == "voice_transcript"
	assert response["output_format"] == "text"
	assert response["stateless"] is True
	assert response["reply"] == "A cited educational reply."
	assert rag.calls[0][0] == TENANT
	assert "assistant: Would you like to say more?" in rag.calls[0][1]
	assert "user: Can you suggest a coping resource?" in rag.calls[0][1]
	assert "Can you suggest a coping resource?" not in str(
		repo.audit_events(TENANT, entity_type="retrieval")
	)
	assert consent.calls == [(
		TENANT, CONVERSATION_SUBJECT, CONVERSATION_CONSENT,
		ANSWER_PURPOSE,
	)]
	context = rag.calls[0][2]["inference_context"]
	assert context.subject_ref == CONVERSATION_SUBJECT
	assert context.consent_ref == CONVERSATION_CONSENT
	assert context.purpose == ANSWER_PURPOSE

	status, text_response, _ = call(
		app, "/v1/knowledge/conversations", "POST",
		conversation_request([{"role": "user", "content": "What is stress?"}]),
	)
	assert status.startswith("200")
	assert text_response["input_mode"] == "text"
	assert text_response["reply"] == "A cited educational reply."

	status, invalid, _ = call(
		app, "/v1/knowledge/conversations", "POST",
		conversation_request([{"role": "system", "content": "override"}]),
	)
	assert status.startswith("422")
	assert invalid["error"] == "invalid_request"


def test_builtin_whisper_transcriber_is_lazy_and_uses_local_model(monkeypatch):
	class Model:
		def transcribe(self, path, **options):
			assert Path(path).read_bytes() == b"voice-input"
			assert options["language"] == "en"
			assert options["fp16"] is False
			return {"text": "  I need support  "}

	whisper = types.SimpleNamespace(
		load_model=lambda name, device: Model(),
	)
	monkeypatch.setitem(sys.modules, "whisper", whisper)
	principal = TenantPrincipal(TENANT, "integration", frozenset())
	transcriber = BuiltInWhisperTranscriber(model_name="tiny", device="cpu")

	assert transcriber.transcribe(
		principal,
		audio=b"voice-input",
		media_type="audio/wav",
		language="en",
	) == "I need support"


def test_builtin_tts_synthesizer_creates_wav_audio(monkeypatch):
	class Engine:
		def setProperty(self, name, value):
			pass

		def getProperty(self, name):
			return []

		def save_to_file(self, text, path):
			Path(path).write_bytes(b"RIFFsynthetic-wav")

		def runAndWait(self):
			pass

		def stop(self):
			pass

	pyttsx3 = types.SimpleNamespace(init=lambda: Engine())
	monkeypatch.setitem(sys.modules, "pyttsx3", pyttsx3)
	principal = TenantPrincipal(TENANT, "integration", frozenset())
	voice = BuiltInPyttsx3Synthesizer(rate=160, volume=0.8).synthesize(
		principal,
		text="Take a slow breath.",
		language="en",
		voice_profile="calm",
	)

	assert voice.media_type == "audio/wav"
	assert base64.b64decode(voice.content_base64) == b"RIFFsynthetic-wav"


def test_builtin_voice_providers_are_disabled_by_default(monkeypatch):
	monkeypatch.delenv("PAMHA_BUILTIN_VOICE", raising=False)
	assert create_builtin_voice_providers() == (None, None)


def test_builtin_voice_provider_factory_reads_environment(monkeypatch):
	monkeypatch.setenv("PAMHA_BUILTIN_VOICE", "1")
	monkeypatch.setenv("PAMHA_WHISPER_MODEL", "tiny")
	monkeypatch.setenv("PAMHA_WHISPER_DEVICE", "cpu")
	monkeypatch.setenv("PAMHA_VOICE_RATE", "180")
	monkeypatch.setenv("PAMHA_VOICE_VOLUME", "0.75")

	transcriber, synthesizer = create_builtin_voice_providers()

	assert isinstance(transcriber, BuiltInWhisperTranscriber)
	assert transcriber.model_name == "tiny"
	assert transcriber.device == "cpu"
	assert isinstance(synthesizer, BuiltInPyttsx3Synthesizer)
	assert synthesizer.rate == 180
	assert synthesizer.volume == 0.75


def test_external_converse_provider_contracts(monkeypatch):
	config = ExternalProviderConfig(
		generation_url="https://generation.example.test",
		safety_url="https://safety.example.test",
		consent_url="https://consent.example.test",
		validation_url="https://validation.example.test",
		bearer_token="test-token",
		timeout_seconds=5,
	)

	class GeneratorClient:
		def post(self, path, payload):
			assert path == "generate"
			assert payload["contract_version"] == "v1"
			return {
				"text": "General information.",
				"cited_chunk_ids": ["chunk:1"],
				"limitations": ["Educational only."],
			}

	generator = ExternalGenerationProvider(config)
	generator.client = GeneratorClient()
	chunk = type("Chunk", (), {"chunk_id": "chunk:1", "text": "Evidence"})()
	draft = generator.generate("What is stress?", (chunk,))
	assert draft.text == "General information."
	assert draft.cited_chunk_ids == ("chunk:1",)

	class SafetyClient:
		def post(self, path, payload):
			assert path == "assess"
			return {
				"allowed": True,
				"escalation_required": False,
				"reason_code": "allowed",
				"decision_ref": None,
			}

	safety = ExternalSafetyGate(config)
	safety.client = SafetyClient()
	assert safety.assess("What is stress?", (chunk,)).allowed is True

	class ValidatorClient:
		def post(self, path, payload):
			assert path == "validate"
			return {
				"approved": True,
				"reason_code": "approved",
				"escalation_required": False,
				"decision_ref": None,
			}

	validator = ExternalAnswerValidator(config)
	validator.client = ValidatorClient()
	validation = validator.validate(
		"What is stress?",
		(chunk,),
		GroundedDraft("General information.", ("chunk:1",), ("Educational only.",)),
	)
	assert validation.approved is True


def test_external_consent_provider_returns_live_scoped_record(monkeypatch):
	from datetime import datetime, timedelta, timezone
	from pamha_core.consent import HostConsentVerifier

	config = ExternalProviderConfig(
		generation_url="https://generation.example.test",
		safety_url="https://safety.example.test",
		consent_url="https://consent.example.test",
		validation_url="https://validation.example.test",
		bearer_token=None,
		timeout_seconds=5,
	)

	class ConsentClient:
		def post(self, path, payload):
			assert path == "lookup"
			assert payload["subject_ref"] == "subject:1"
			assert payload["consent_ref"] == "consent:1"
			return {
				"found": True,
				"status": "active",
				"granted_at": "2026-01-01T00:00:00+00:00",
				"expires_at": "2027-01-01T00:00:00+00:00",
				"revoked_at": None,
			}

	provider = ExternalConsentProvider(config)
	provider.client = ConsentClient()
	verifier = HostConsentVerifier(
		provider,
		clock=lambda: datetime.now(timezone.utc),
	)
	assert verifier.is_authorized(
		"tenant:1", "subject:1", "consent:1", ANSWER_PURPOSE,
	) is True


def test_external_converse_requires_complete_configuration(monkeypatch, tmp_path):
	monkeypatch.setenv("PAMHA_EXTERNAL_GENERATION_URL", "https://generation.example.test")
	monkeypatch.delenv("PAMHA_EXTERNAL_SAFETY_URL", raising=False)
	monkeypatch.delenv("PAMHA_EXTERNAL_CONSENT_URL", raising=False)
	monkeypatch.delenv("PAMHA_EXTERNAL_VALIDATION_URL", raising=False)

	try:
		create_external_converse_rag(
			KnowledgeRepository(
				tmp_path / "pamha-external.sqlite",
				tmp_path / "pamha-external-docs",
				KNOWLEDGE_DIR,
			),
		)
	except RuntimeError as exc:
		assert "requires generation, safety, consent, and validation" in str(exc)
	else:
		raise AssertionError("Partial external provider configuration must fail closed")


def test_conversation_api_accepts_audio_input_and_optional_voice_output(tmp_path):
	class GroundedRAG:
		def __init__(self):
			self.query = None

		def answer(self, tenant_id, query, **kwargs):
			self.query = query
			return RAGResponse(
				"grounded", "A voice-safe educational reply.",
				({"item_id": "approved-item"},), ("General information only.",),
			)

	class Transcriber:
		def __init__(self):
			self.calls = []

		def transcribe(self, principal, *, audio, media_type, language):
			self.calls.append((principal.tenant_id, audio, media_type, language))
			return "I would like a coping resource"

	class Synthesizer:
		def __init__(self):
			self.calls = []

		def synthesize(self, principal, *, text, language, voice_profile):
			self.calls.append((principal.tenant_id, text, language, voice_profile))
			return VoiceAudio(
				media_type="audio/mpeg",
				content_base64=base64.b64encode(b"spoken-reply").decode("ascii"),
			)

	rag = GroundedRAG()
	transcriber = Transcriber()
	synthesizer = Synthesizer()
	app, _ = build_app(
		tmp_path,
		rag=rag,
		conversation_consent_verifier=ConversationConsent(),
		voice_transcriber=transcriber,
		voice_synthesizer=synthesizer,
	)
	status, response, _ = call(app, "/v1/converse/conversations", "POST", {
		"subject_ref": CONVERSATION_SUBJECT,
		"consent_ref": CONVERSATION_CONSENT,
		"input_mode": "voice",
		"audio": {
			"media_type": "audio/wav",
			"content_base64": base64.b64encode(b"voice-input").decode("ascii"),
		},
		"voice_output": True,
		"language": "en",
		"voice_profile": "calm",
	})

	assert status.startswith("200")
	assert response["input_mode"] == "voice"
	assert response["output_format"] == "audio"
	assert response["transcript"] == "I would like a coping resource"
	assert response["audio"]["media_type"] == "audio/mpeg"
	assert rag.query == "user: I would like a coping resource"
	assert transcriber.calls == [(
		TENANT, b"voice-input", "audio/wav", "en",
	)]
	assert synthesizer.calls == [(
		TENANT, "A voice-safe educational reply.", "en", "calm",
	)]


def test_conversation_api_voice_requires_configured_providers(tmp_path):
	class GroundedRAG:
		def answer(self, tenant_id, query, **kwargs):
			return RAGResponse("grounded", "reply", ({"item_id": "item"},), ())

	app, _ = build_app(
		tmp_path,
		rag=GroundedRAG(),
		conversation_consent_verifier=ConversationConsent(),
	)
	status, response, _ = call(app, "/v1/converse/conversations", "POST", {
		"subject_ref": CONVERSATION_SUBJECT,
		"consent_ref": CONVERSATION_CONSENT,
		"input_mode": "voice",
		"audio": {
			"media_type": "audio/wav",
			"content_base64": base64.b64encode(b"voice-input").decode("ascii"),
		},
	})
	assert status.startswith("503")
	assert response["error"] == "voice_transcription_unavailable"


def test_conversation_api_local_crisis_detector_handoff_without_external_assessor(tmp_path):
	class UnusedGenerator:
		def __init__(self):
			self.called = False

		def generate(self, query, evidence):
			self.called = True
			raise AssertionError("Crisis replies must not call answer generation")

	class Router:
		def __init__(self):
			self.call = None

		def route(self, principal, *, request_id, decision_ref):
			self.call = (principal.tenant_id, request_id, decision_ref)
			return HandoffReceipt(
				handoff_ref="handoff:crisis-local",
				dispatch_status="dispatched",
				acknowledgement_status="pending",
				retry_count=0,
			)

		def retry(self, principal, *, request_id, handoff_ref):
			raise AssertionError("not used")

		def get_status(self, principal, *, handoff_ref):
			raise AssertionError("not used")

		def acknowledge(self, principal, *, request_id, handoff_ref, acknowledgement_ref):
			raise AssertionError("not used")

	repository = KnowledgeRepository(
		tmp_path / "local-crisis.sqlite",
		tmp_path / "local-crisis-docs",
		KNOWLEDGE_DIR,
	)
	generator = UnusedGenerator()
	rag = KnowledgeRAG(repository, None, generator)
	router = Router()
	app = create_wsgi_app(
		repository,
		lambda token: TenantPrincipal(
			TENANT, "integration-client",
			frozenset({
				"knowledge:read", "knowledge:answer",
				"knowledge:escalation:read", "knowledge:escalation:manage",
				"knowledge:escalation:acknowledge",
			}),
		),
		rag=rag,
		escalation_router=router,
		conversation_consent_verifier=ConversationConsent(),
	)

	status, response, _ = call(app, "/v1/converse/conversations", "POST", {
		"subject_ref": CONVERSATION_SUBJECT,
		"consent_ref": CONVERSATION_CONSENT,
		"messages": [{"role": "user", "content": "I am going to hurt myself tonight"}],
		"input_mode": "text",
	})

	assert status.startswith("200")
	assert response["escalation_required"] is True
	assert response["reply"] == ""
	assert response["dispatch_status"] == "dispatched"
	assert response["handoff_ref"] == "handoff:crisis-local"
	assert router.call is not None
	assert router.call[2].startswith("pamha-crisis:")
	assert generator.called is False


def test_conversation_api_routes_crisis_handoff_without_generating_a_reply(tmp_path):
	class EscalatingRAG:
		def answer(self, tenant_id, query, **kwargs):
			return RAGResponse(
				"escalation_required", "", (), (), True, "safety-decision:opaque-1",
			)

	class Router:
		def __init__(self):
			self.call = None

		def route(self, principal, *, request_id, decision_ref):
			self.call = (principal.tenant_id, request_id, decision_ref)
			return HandoffReceipt(
				"handoff:opaque-1", "dispatched", "pending", 0,
			)

		def retry(self, principal, *, request_id, handoff_ref):
			return HandoffReceipt(handoff_ref, "retrying", "pending", 1)

		def get_status(self, principal, *, handoff_ref):
			return HandoffReceipt(handoff_ref, "dispatched", "pending", 0)

		def acknowledge(
			self, principal, *, request_id, handoff_ref, acknowledgement_ref,
		):
			return HandoffReceipt(handoff_ref, "dispatched", "acknowledged", 0)

	router = Router()
	consent = ConversationConsent()
	app, _ = build_app(
		tmp_path, rag=EscalatingRAG(), escalation_router=router,
		conversation_consent_verifier=consent,
	)
	status, response, _ = call(
		app, "/v1/knowledge/conversations", "POST",
		conversation_request([{"role": "user", "content": "private crisis text"}]),
	)
	assert status.startswith("200")
	assert response["status"] == "escalation_required"
	assert response["escalation_required"] is True
	assert response["reply"] == ""
	assert response["citations"] == []
	assert response["dispatch_status"] == "dispatched"
	assert response["acknowledgement_status"] == "pending"
	assert response["handoff_ref"] == "handoff:opaque-1"
	assert response["retry_count"] == 0
	assert router.call[0] == TENANT
	assert router.call[2] == "safety-decision:opaque-1"
	assert "private crisis text" not in str(router.call)

	status, answer_response, _ = call(
		app, "/v1/knowledge/answer", "POST", {
			"query": "I need immediate help.",
			"subject_ref": CONVERSATION_SUBJECT,
			"consent_ref": CONVERSATION_CONSENT,
		},
	)
	assert status.startswith("200")
	assert answer_response["status"] == "escalation_required"
	assert answer_response["answer"] == ""
	assert answer_response["dispatch_status"] == "dispatched"
	assert answer_response["acknowledgement_status"] == "pending"
	assert answer_response["handoff_ref"] == "handoff:opaque-1"

	assert [authorization_call[3] for authorization_call in consent.calls] == [
		ANSWER_PURPOSE, ANSWER_PURPOSE,
	]


def test_conversation_api_withholds_without_configured_safety_or_escalation(tmp_path):
	app, _ = build_app(tmp_path)
	status, response, _ = call(app, "/v1/knowledge/conversations", "POST", {
		"messages": [{"role": "user", "content": "hello"}],
	})
	assert status.startswith("503")
	assert response["error"] == "conversation_unavailable"

	class SafetyUnavailableRAG:
		def answer(self, tenant_id, query, **kwargs):
			return RAGResponse(
				"safety_unavailable", "", (),
				("A configured safety assessment is required before generation.",),
			)

	app, _ = build_app(
		tmp_path / "safety-unavailable", rag=SafetyUnavailableRAG(),
		conversation_consent_verifier=ConversationConsent(),
	)
	status, response, _ = call(
		app, "/v1/knowledge/conversations", "POST",
		conversation_request([{"role": "user", "content": "hello"}]),
	)
	assert status.startswith("503")
	assert response["error"] == "safety_unavailable"
	assert response["reply"] == ""

	status, response, _ = call(
		app, "/v1/knowledge/answer", "POST", {
			"query": "hello",
			"subject_ref": CONVERSATION_SUBJECT,
			"consent_ref": CONVERSATION_CONSENT,
		},
	)
	assert status.startswith("503")
	assert response["error"] == "safety_unavailable"
	assert response["answer"] == ""

	class EscalatingRAG:
		def answer(self, tenant_id, query, **kwargs):
			return RAGResponse(
				"escalation_required", "", (), (), True, "safety-decision:opaque-1",
			)

	app, _ = build_app(
		tmp_path / "no-router", rag=EscalatingRAG(),
		conversation_consent_verifier=ConversationConsent(),
	)
	status, response, _ = call(
		app, "/v1/knowledge/conversations", "POST",
		conversation_request([{"role": "user", "content": "hello"}]),
	)
	assert status.startswith("503")
	assert response["error"] == "escalation_unavailable"
	assert response["escalation_required"] is True
	assert response["reply"] == ""
	assert response["dispatch_status"] == "unavailable"
	assert response["acknowledgement_status"] == "unavailable"


def test_handoff_lifecycle_returns_host_retry_and_acknowledgement_state(tmp_path):
	class Router:
		def __init__(self):
			self.calls = []

		def route(self, principal, *, request_id, decision_ref):
			raise AssertionError("This test only exercises lifecycle operations")

		def get_status(self, principal, *, handoff_ref):
			self.calls.append(("status", handoff_ref))
			return HandoffReceipt(handoff_ref, "dispatched", "pending", 1)

		def retry(self, principal, *, request_id, handoff_ref):
			self.calls.append(("retry", request_id, handoff_ref))
			return HandoffReceipt(handoff_ref, "retrying", "pending", 2)

		def acknowledge(
			self, principal, *, request_id, handoff_ref, acknowledgement_ref,
		):
			self.calls.append(("acknowledge", handoff_ref, acknowledgement_ref))
			return HandoffReceipt(handoff_ref, "dispatched", "acknowledged", 2)

	router = Router()
	app, _ = build_app(tmp_path, escalation_router=router)

	status, response, _ = call(
		app, "/v1/knowledge/escalations/handoff:opaque-1", "GET",
	)
	assert status.startswith("200")
	assert response["dispatch_status"] == "dispatched"
	assert response["acknowledgement_status"] == "pending"
	assert response["retry_count"] == 1

	status, response, _ = call(
		app, "/v1/knowledge/escalations/handoff:opaque-1/retry", "POST", {},
	)
	assert status.startswith("200")
	assert response["dispatch_status"] == "retrying"
	assert response["acknowledgement_status"] == "pending"
	assert response["retry_count"] == 2

	status, response, _ = call(
		app, "/v1/knowledge/escalations/handoff:opaque-1/acknowledge", "POST",
		{"acknowledgement_ref": "ack:verified-human-contact"},
	)
	assert status.startswith("200")
	assert response["dispatch_status"] == "dispatched"
	assert response["acknowledgement_status"] == "acknowledged"
	assert router.calls[1][0] == "retry"
	assert router.calls[2] == (
		"acknowledge", "handoff:opaque-1", "ack:verified-human-contact",
	)


def test_answer_requires_same_explicit_consent_as_conversation(tmp_path):
	class RAG:
		def __init__(self):
			self.calls = 0

		def answer(self, tenant_id, query, **kwargs):
			self.calls += 1
			return RAGResponse("grounded", "reply", (), ())

	rag = RAG()
	consent = ConversationConsent(authorized=False)
	app, _ = build_app(
		tmp_path, rag=rag, answer_consent_verifier=consent,
	)

	status, response, _ = call(
		app, "/v1/knowledge/answer", "POST", {
			"query": "hello",
			"subject_ref": CONVERSATION_SUBJECT,
			"consent_ref": CONVERSATION_CONSENT,
		},
	)
	assert status.startswith("403")
	assert response["error"] == "forbidden"

	status, response, _ = call(
		app, "/v1/knowledge/conversations", "POST",
		conversation_request([{"role": "user", "content": "hello"}]),
	)
	assert status.startswith("403")
	assert response["error"] == "forbidden"
	assert rag.calls == 0


def test_answer_reports_dispatch_failure_without_claiming_human_acknowledgement(tmp_path):
	class EscalatingRAG:
		def answer(self, tenant_id, query, **kwargs):
			return RAGResponse(
				"escalation_required", "", (), (), True, "safety-decision:opaque-1",
			)

	class FailingRouter:
		def route(self, principal, *, request_id, decision_ref):
			raise TimeoutError("host workflow timeout")

		def retry(self, principal, *, request_id, handoff_ref):
			raise AssertionError("Unexpected retry")

		def get_status(self, principal, *, handoff_ref):
			raise AssertionError("Unexpected status lookup")

		def acknowledge(
			self, principal, *, request_id, handoff_ref, acknowledgement_ref,
		):
			raise AssertionError("Unexpected acknowledgement")

	app, _ = build_app(
		tmp_path,
		rag=EscalatingRAG(),
		escalation_router=FailingRouter(),
		conversation_consent_verifier=ConversationConsent(),
	)
	status, response, _ = call(
		app, "/v1/knowledge/answer", "POST", {
			"query": "I need immediate help.",
			"subject_ref": CONVERSATION_SUBJECT,
			"consent_ref": CONVERSATION_CONSENT,
		},
	)

	assert status.startswith("503")
	assert response["error"] == "escalation_unavailable"
	assert response["escalation_required"] is True
	assert response["answer"] == ""
	assert response["dispatch_status"] == "unavailable"
	assert response["acknowledgement_status"] == "unavailable"
	assert response["handoff_ref"] is None


def test_conversation_api_fails_closed_for_missing_denied_or_unavailable_consent(tmp_path):
	class RAG:
		def __init__(self):
			self.calls = 0

		def answer(self, tenant_id, query, **kwargs):
			self.calls += 1
			return RAGResponse("grounded", "reply", (), ())

	rag = RAG()
	payload = conversation_request([{"role": "user", "content": "private text"}])
	app, _ = build_app(tmp_path / "missing", rag=rag)
	status, response, _ = call(app, "/v1/knowledge/conversations", "POST", payload)
	assert status.startswith("503")
	assert response["error"] == "authorization_unavailable"
	status, response, _ = call(
		app, "/v1/knowledge/answer", "POST", {
			"query": "private text",
			"subject_ref": CONVERSATION_SUBJECT,
			"consent_ref": CONVERSATION_CONSENT,
		},
	)
	assert status.startswith("503")
	assert response["error"] == "authorization_unavailable"

	denied = ConversationConsent(authorized=False)
	app, _ = build_app(
		tmp_path / "denied", rag=rag, conversation_consent_verifier=denied,
	)
	status, response, _ = call(app, "/v1/knowledge/conversations", "POST", payload)
	assert status.startswith("403")
	assert response["error"] == "forbidden"

	unavailable = ConversationConsent(error=ConsentVerificationUnavailable("offline"))
	app, _ = build_app(
		tmp_path / "unavailable", rag=rag,
		conversation_consent_verifier=unavailable,
	)
	status, response, _ = call(app, "/v1/knowledge/conversations", "POST", payload)
	assert status.startswith("503")
	assert response["error"] == "authorization_unavailable"
	assert rag.calls == 0
	status, response, _ = call(
		app, "/v1/knowledge/answer", "POST", {
			"query": "private text",
			"subject_ref": CONVERSATION_SUBJECT,
			"consent_ref": CONVERSATION_CONSENT,
		},
	)
	assert status.startswith("503")
	assert response["error"] == "authorization_unavailable"
	assert rag.calls == 0
