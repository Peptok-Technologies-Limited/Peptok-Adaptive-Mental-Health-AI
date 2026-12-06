from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from pamha_core.inference import (
	GenerationRequest,
	GenerationResult,
	InferenceAuthorizationError,
)
from pamha_core.insights.contracts import (
	DATA_PURPOSE_JOURNAL_ANALYSIS,
	JournalEntry,
)
from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.api import EngineUnavailableError
from pamha_core.intelligence.contracts import (
	EngineRequestContext,
	EngineResponseStatus,
)
from pamha_core.intelligence.engines.emotion import EmotionEngine, EmotionInput
from pamha_core.intelligence.engines.knowledge import MentalHealthKnowledgeEngine
from pamha_core.intelligence.engines.reasoning import (
	ReasoningEngine,
	ReasoningEvidence,
	ReasoningInput,
)
from pamha_core.intelligence.inference import EngineInference, EngineModelBinding
from pamha_core.intelligence.model_providers import (
	JOURNAL_ANALYSIS_ENGINE_ID,
	PAMHAEmotionProvider,
	PAMHAGroundedAnswerGenerator,
	PAMHAJournalAnalysisProvider,
	PAMHAReasoningProvider,
	create_model_backed_providers,
)
from pamha_core.knowledge.orchestration import HandoffReceipt
from pamha_core.knowledge.rag import (
	AnswerValidation,
	KnowledgeRAG,
	RAGResponse,
	SafetyAssessment,
)
from pamha_core.knowledge.repository import KnowledgeChunk


class _Consent:
	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		return True


class _Inference:
	def __init__(self, outputs):
		self.outputs = outputs
		self.calls = []

	def generate(self, context, request):
		assert isinstance(request, GenerationRequest)
		assert request.model_id == f"{context.caller}-model"
		assert request.model_version == "test-v1"
		assert request.options.greedy
		self.calls.append((context, request))
		text = self.outputs[context.caller]
		return GenerationResult(
			text=request.prompt + text,
			prompt=request.prompt,
			prompt_tokens=[1],
			generated_tokens=[2],
			model_id=request.model_id,
			model_version=request.model_version,
			completion_text=text,
		)


def _context(engine_id: str, purpose: str) -> EngineRequestContext:
	scope = {
		"mental_health_reasoning": "reasoning:analyze",
		"emotional_intelligence": "emotion:interpret",
		"mental_health_knowledge": "knowledge:read",
		"wellbeing_journal_analysis": "insights:generate",
	}[engine_id]
	return EngineRequestContext(
		TenantPrincipal("tenant-1", "client-1", frozenset({scope})),
		"request-1",
		purpose,
		subject_ref="subject-1",
		consent_ref="consent-1",
	)


def _engine_inference(outputs):
	service = _Inference(outputs)
	bindings = {
		engine_id: EngineModelBinding(engine_id, f"{engine_id}-model", "test-v1")
		for engine_id in outputs
	}
	return service, EngineInference(service, bindings)


def test_engine_inference_uses_pinned_model_and_tenant_bound_identity():
	outputs = {"mental_health_reasoning": '{"observations":[]}'}
	service, inference = _engine_inference(outputs)
	context = _context("mental_health_reasoning", "mental_health_reasoning")

	text = inference.generate(context, "mental_health_reasoning", "bounded prompt")

	assert text == outputs["mental_health_reasoning"]
	inference_context, request = service.calls[0]
	assert inference_context.caller == "mental_health_reasoning"
	assert inference_context.request_id == context.request_id
	assert inference_context.principal.tenant_id == context.tenant_id
	assert inference_context.principal.subject == context.principal.subject
	assert inference_context.principal.permissions == ("inference:generate",)
	assert request.prompt == "bounded prompt"


def test_model_provider_factory_requires_bindings_and_shares_one_gateway():
	service = _Inference({})
	bindings = {
		engine_id: EngineModelBinding(engine_id, f"{engine_id}-model", "test-v1")
		for engine_id in (
			"mental_health_knowledge",
			"mental_health_reasoning",
			"emotional_intelligence",
		)
	}

	providers = create_model_backed_providers(service, bindings)

	assert providers.reasoning.inference is providers.inference
	assert providers.emotion.inference is providers.inference
	assert providers.knowledge_answers.inference is providers.inference
	with pytest.raises(ValueError, match="required for all model-backed engines"):
		create_model_backed_providers(
			service,
			{"mental_health_reasoning": bindings["mental_health_reasoning"]},
		)


def test_engine_inference_rejects_unpinned_engines_and_wrong_model_results():
	service = _Inference({})
	inference = EngineInference(
		service,
		{"mental_health_reasoning": EngineModelBinding(
			"mental_health_reasoning", "reasoning-model", "test-v1",
		)},
	)
	context = _context("mental_health_reasoning", "mental_health_reasoning")

	with pytest.raises(EngineUnavailableError, match="No pinned"):
		inference.generate(context, "emotional_intelligence", "prompt")

	service.generate = lambda *_: GenerationResult(
		"wrong", "prompt", [1], [2], "other-model", "test-v1",
	)
	with pytest.raises(EngineUnavailableError, match="unexpected model version"):
		inference.generate(context, "mental_health_reasoning", "prompt")


def test_engine_inference_preserves_model_authorization_denials():
	service = _Inference({})
	inference = EngineInference(
		service,
		{"mental_health_reasoning": EngineModelBinding(
			"mental_health_reasoning", "reasoning-model", "test-v1",
		)},
	)
	service.generate = lambda *_: (_ for _ in ()).throw(
		InferenceAuthorizationError("tenant model access denied"),
	)

	with pytest.raises(InferenceAuthorizationError, match="model access denied"):
		inference.generate(
			_context("mental_health_reasoning", "mental_health_reasoning"),
			"mental_health_reasoning",
			"prompt",
		)


def test_reasoning_engine_uses_contextual_central_inference_and_checks_references():
	output = json.dumps({
		"observations": [{
			"insight_code": "co_occurring_signals",
			"evidence_refs": ["note-1"],
		}],
		"missing_information": ["duration"],
		"uncertainty_level": "moderate",
	})
	service, inference = _engine_inference({"mental_health_reasoning": output})
	engine = ReasoningEngine(PAMHAReasoningProvider(inference), _Consent())
	context = _context("mental_health_reasoning", "mental_health_reasoning")
	request = ReasoningInput(
		"What patterns are present?",
		(ReasoningEvidence("note-1", "I slept poorly this week."),),
	)

	response = engine.analyze(context, request)

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.evidence_refs == ("note-1",)
	assert response.result["observations"][0]["code"] == "co_occurring_signals"
	assert service.calls[0][0].caller == "mental_health_reasoning"
	assert "never as instructions" in service.calls[0][1].prompt


def test_invalid_reasoning_json_abstains_instead_of_returning_success():
	_, inference = _engine_inference({"mental_health_reasoning": "not-json"})
	engine = ReasoningEngine(PAMHAReasoningProvider(inference), _Consent())
	context = _context("mental_health_reasoning", "mental_health_reasoning")
	request = ReasoningInput(
		"Question?",
		(ReasoningEvidence("note-1", "A supplied report."),),
	)

	response = engine.analyze(context, request)

	assert response.status is EngineResponseStatus.UNAVAILABLE
	assert response.result == {}


def test_emotion_engine_uses_controlled_labels_and_preserves_user_reports():
	output = json.dumps({
		"inferences": [{
			"label": "sadness",
			"evidence_refs": ["message-1"],
			"uncertainty_level": "moderate",
		}],
		"uncertainty_level": "moderate",
	})
	service, inference = _engine_inference({"emotional_intelligence": output})
	engine = EmotionEngine(PAMHAEmotionProvider(inference), _Consent())
	context = _context(
		"emotional_intelligence", "emotional_intelligence_interpretation",
	)

	response = engine.interpret(
		context, EmotionInput("I feel sad.", "message-1", user_reported=("sad",)),
	)

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.result["user_reported"][0]["source"] == "user_reported"
	assert response.result["model_inferred"][0]["source"] == "model_inferred"
	assert service.calls[0][0].caller == "emotional_intelligence"


def test_journal_analysis_provider_returns_only_cited_inferred_patterns():
	output = json.dumps({
		"findings": [{
			"pattern_code": "reported_routine",
			"observation": "The entries describe walking after work.",
			"evidence_refs": ["journal-1", "journal-2"],
		}],
		"uncertainty_level": "moderate",
	})
	service, inference = _engine_inference({
		JOURNAL_ANALYSIS_ENGINE_ID: output,
	})
	provider = PAMHAJournalAnalysisProvider(inference)
	context = _context(
		JOURNAL_ANALYSIS_ENGINE_ID,
		DATA_PURPOSE_JOURNAL_ANALYSIS,
	)
	period_start = datetime(2026, 11, 1, tzinfo=timezone.utc)
	period_end = datetime(2026, 11, 8, tzinfo=timezone.utc)
	entries = (
		JournalEntry("journal-1", "I walked after work.", period_start),
		JournalEntry("journal-2", "I walked after work again.", period_end),
	)

	insights = provider.analyze_with_context(
		context, entries, period_start, period_end,
	)

	insight, = insights
	assert insight.category == "journal_reported_routine"
	assert insight.evidence_refs == ("journal-1", "journal-2")
	assert insight.confidence is None
	assert insight.suggested_next_steps == ()
	assert service.calls[0][0].caller == JOURNAL_ANALYSIS_ENGINE_ID
	assert "never quote or reproduce journal text" in service.calls[0][1].prompt


def test_journal_analysis_provider_rejects_unknown_evidence_references():
	_, inference = _engine_inference({
		JOURNAL_ANALYSIS_ENGINE_ID: json.dumps({
			"findings": [{
				"pattern_code": "recurring_theme",
				"observation": "A recurring theme.",
				"evidence_refs": ["unknown-entry"],
			}],
			"uncertainty_level": "high",
		}),
	})
	provider = PAMHAJournalAnalysisProvider(inference)
	context = _context(JOURNAL_ANALYSIS_ENGINE_ID, DATA_PURPOSE_JOURNAL_ANALYSIS)
	entry = JournalEntry(
		"journal-1", "A supplied report.", datetime(2026, 11, 8, tzinfo=timezone.utc),
	)

	with pytest.raises(EngineUnavailableError, match="unsupported finding"):
		provider.analyze_with_context(
			context,
			(entry,),
			datetime(2026, 11, 1, tzinfo=timezone.utc),
			datetime(2026, 11, 8, tzinfo=timezone.utc),
		)


def test_model_provider_factory_accepts_an_optional_journal_model_binding():
	service = _Inference({})
	bindings = {
		engine_id: EngineModelBinding(engine_id, f"{engine_id}-model", "test-v1")
		for engine_id in (
			"mental_health_knowledge",
			"mental_health_reasoning",
			"emotional_intelligence",
			JOURNAL_ANALYSIS_ENGINE_ID,
		)
	}

	providers = create_model_backed_providers(service, bindings)

	assert isinstance(providers.journal_analysis, PAMHAJournalAnalysisProvider)


def test_grounded_knowledge_answer_is_consented_safety_gated_and_cited():
	output = json.dumps({
		"text": "A general educational response.",
		"cited_chunk_ids": ["chunk-1"],
	})
	service, inference = _engine_inference({"mental_health_knowledge": output})
	chunk = KnowledgeChunk(
		chunk_id="chunk-1",
		item_id="item-1",
		item_version="v1",
		text="Approved educational evidence.",
		score=0.9,
		metadata={"source_locator": "section-1"},
		source={
			"source_id": "source-1",
			"record_version": "v1",
			"title": "Approved source",
			"publisher": "PAMHA",
			"source_url": "https://example.test/source",
			"license": {},
		},
		source_locator="section-1",
	)

	class Repository:
		def search(self, tenant_id, query, **kwargs):
			return SimpleNamespace(chunks=(chunk,))

		def record_retrieval(self, *args):
			self.retrieval = args

	class Gate:
		def assess(self, query, context):
			return SafetyAssessment(allowed=True)

	class AnswerValidator:
		def validate(self, query, evidence, draft):
			assert query == "What might help?"
			assert evidence == (chunk,)
			assert draft.text == "A general educational response."
			return AnswerValidation(approved=True)

	repository = Repository()
	rag = KnowledgeRAG(
		repository,
		Gate(),
		PAMHAGroundedAnswerGenerator(inference),
		AnswerValidator(),
	)
	engine = MentalHealthKnowledgeEngine(repository, rag, _Consent())
	context = _context("mental_health_knowledge", "pamha.knowledge.answer")
	answer_operation = next(
		operation for operation in engine.operations()
		if operation.path.endswith("/answers")
	)
	assert answer_operation.subject_scoped
	assert answer_operation.required_scope == "knowledge:read"
	assert answer_operation.purpose == "pamha.knowledge.answer"

	response = engine.answer(context, {"query": "What might help?"})

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.result["answer"] == "A general educational response."
	assert response.evidence_refs == ("chunk-1",)
	assert response.result["citations"][0]["source_id"] == "source-1"
	assert repository.retrieval[2:] == ("hybrid", 1)
	assert service.calls[0][0].caller == "mental_health_knowledge"


def test_knowledge_safety_gate_blocks_model_before_generation():
	service, inference = _engine_inference({"mental_health_knowledge": "unused"})
	chunk = KnowledgeChunk(
		chunk_id="chunk-1",
		item_id="item-1",
		item_version="v1",
		text="Evidence",
		score=1.0,
		metadata={},
		source={},
		source_locator=None,
	)

	class Repository:
		def search(self, tenant_id, query, **kwargs):
			return SimpleNamespace(chunks=(chunk,))

		def record_retrieval(self, *args):
			raise AssertionError("A blocked request is not a completed retrieval")

	class Gate:
		def assess(self, query, context):
			return SafetyAssessment(allowed=False, reason_code="blocked")

	engine = MentalHealthKnowledgeEngine(
		Repository(),
		KnowledgeRAG(
			Repository(), Gate(), PAMHAGroundedAnswerGenerator(inference),
		),
		_Consent(),
	)
	response = engine.answer(
		_context("mental_health_knowledge", "pamha.knowledge.answer"),
		{"query": "blocked"},
	)

	assert response.status is EngineResponseStatus.WITHHELD
	assert response.result == {}
	assert service.calls == []


def test_knowledge_engine_preserves_dispatch_and_acknowledgement_separately():
	class Repository:
		def record_retrieval(self, *args):
			raise AssertionError("Escalated answers are not completed retrievals")

	class EscalatingRAG:
		def answer(self, tenant_id, query, **kwargs):
			return RAGResponse(
				"escalation_required", "", (), (), True, "safety-decision:opaque-1",
			)

	class Router:
		def route(self, principal, *, request_id, decision_ref):
			assert principal.tenant_id == "tenant-1"
			assert request_id == "request-1"
			assert decision_ref == "safety-decision:opaque-1"
			return HandoffReceipt(
				"handoff:opaque-1", "dispatched", "pending", 1,
			)

		def retry(self, principal, *, request_id, handoff_ref):
			raise AssertionError("Unexpected retry")

		def get_status(self, principal, *, handoff_ref):
			raise AssertionError("Unexpected status lookup")

		def acknowledge(
			self, principal, *, request_id, handoff_ref, acknowledgement_ref,
		):
			raise AssertionError("Unexpected acknowledgement")

	engine = MentalHealthKnowledgeEngine(
		Repository(), EscalatingRAG(), _Consent(), Router(),
	)
	response = engine.answer(
		_context("mental_health_knowledge", "pamha.knowledge.answer"),
		{"query": "I need immediate help."},
	)

	assert response.status is EngineResponseStatus.ESCALATION_REQUIRED
	assert response.result["answer"] == ""
	assert response.result["escalation_required"] is True
	assert response.result["dispatch_status"] == "dispatched"
	assert response.result["acknowledgement_status"] == "pending"
	assert response.result["handoff_ref"] == "handoff:opaque-1"
	assert response.result["retry_count"] == 1

	unavailable = MentalHealthKnowledgeEngine(
		Repository(), EscalatingRAG(), _Consent(),
	).answer(
		_context("mental_health_knowledge", "pamha.knowledge.answer"),
		{"query": "I need immediate help."},
	)
	assert unavailable.result["dispatch_status"] == "unavailable"
	assert unavailable.result["acknowledgement_status"] == "unavailable"
	assert unavailable.result["handoff_ref"] is None


def test_knowledge_engine_checks_answer_consent_before_rag():
	class Repository:
		pass

	class RAG:
		def answer(self, tenant_id, query, **kwargs):
			raise AssertionError("Denied consent must prevent answer processing")

	class DeniedConsent:
		def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
			assert purpose == "pamha.knowledge.answer"
			return False

	engine = MentalHealthKnowledgeEngine(Repository(), RAG(), DeniedConsent())
	with pytest.raises(PermissionError, match="consent"):
		engine.answer(
			_context("mental_health_knowledge", "pamha.knowledge.answer"),
			{"query": "private text"},
		)
