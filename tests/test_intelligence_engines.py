from dataclasses import dataclass
from datetime import datetime, timezone

import pytest
from jsonschema import Draft202012Validator

from pamha_core.assessment_instruments import AssessmentInstrumentUnavailable
from pamha_core.data.deletion import DeletionOutcome, DeletionTargetReceipt
from pamha_core.integration import (
	AssessmentResponse,
	TenantPrincipal,
	WellnessOutput,
)
from pamha_core.intelligence.api import EngineOperation
from pamha_core.intelligence.contracts import EngineRequestContext, EngineResponseStatus
from pamha_core.intelligence.engines.assessment import (
	DATA_PURPOSE_ASSESSMENT,
	AssessmentIntelligenceEngine,
)
from pamha_core.intelligence.engines.knowledge import (
	MentalHealthKnowledgeEngine,
)
from pamha_core.intelligence.engines.longitudinal import (
	LongitudinalIntelligenceEngine,
)
from pamha_core.intelligence.engines.recommendation import (
	RecommendationIntelligenceEngine,
)
from pamha_core.recommendations.intelligence.contracts import (
	DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION,
)
from pamha_core.state import (
	DATA_PURPOSE_LONGITUDINAL_STATE,
	EvidenceClass,
	LongitudinalStateModel,
	RetractionReason,
)

TENANT = "tenant:engine-test"
SUBJECT = "subject:engine-test"
CONSENT_REF = "consent:engine-test"


class Consent:
	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		return (
			tenant_id == TENANT and subject_ref == SUBJECT
			and consent_ref == CONSENT_REF
			and purpose in {
				DATA_PURPOSE_ASSESSMENT,
				DATA_PURPOSE_LONGITUDINAL_STATE,
				DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION,
			}
		)


def _principal(*scopes):
	return TenantPrincipal(TENANT, "integration:engine-test", frozenset(scopes))


def _context(engine_purpose, *scopes):
	return EngineRequestContext(
		_principal(*scopes), "request:engine-test", engine_purpose,
		SUBJECT, CONSENT_REF,
	)


def test_knowledge_engine_returns_only_attributed_repository_results():
	@dataclass
	class Chunk:
		chunk_id: str = "chunk:1"
		item_id: str = "item:1"
		item_version: str = "1"
		text: str = "Approved educational content."
		score: float = 0.9
		metadata: dict = None
		source: dict = None
		source_locator: str = "page:1"

	class Repository:
		def search(self, tenant_id, query, **kwargs):
			assert tenant_id == TENANT
			assert query == "anxiety"
			return type("Retrieval", (), {
				"requested_mode": "keyword",
				"used_modes": ("keyword",),
				"semantic_available": False,
				"chunks": (Chunk(metadata={}, source={
					"source_id": "source:1",
					"record_version": "1",
					"title": "Reviewed source",
				}),),
			})()

		def record_retrieval(self, *args):
			self.retrieval = args

	repository = Repository()
	engine = MentalHealthKnowledgeEngine(repository)

	result = engine.search(
		EngineRequestContext(
			_principal("knowledge:read"),
			"request:knowledge-test",
			"pamha.knowledge.retrieval",
		),
		{"query": "anxiety", "mode": "keyword"},
	)

	assert result.status is EngineResponseStatus.COMPLETED
	assert result.result["results"][0]["source"]["source_id"] == "source:1"
	assert result.evidence_refs == ("chunk:1",)


def test_assessment_adapter_derives_subject_and_tenant_from_context():
	class Service:
		def assess(self, principal, tenant_id, request):
			assert principal.tenant_id == tenant_id == TENANT
			assert request.subject_ref == SUBJECT
			return AssessmentResponse(
				"assessment:1", SUBJECT, datetime.now(timezone.utc),
				(WellnessOutput("wellbeing", "observed"),),
			)

	engine = AssessmentIntelligenceEngine(Service(), Consent())
	result = engine.assess(
		_context(DATA_PURPOSE_ASSESSMENT, "assessments:submit"),
		{
			"observed_at": datetime.now(timezone.utc).isoformat(),
			"capabilities": ["wellbeing"],
			"signals": {"mood": "self_reported"},
		},
	)

	assert result.engine_id == "assessment"
	assert result.result["outputs"][0]["capability"] == "wellbeing"


def test_assessment_engine_returns_unavailable_when_instrument_approval_cannot_be_verified():
	class UnavailableService:
		def assess(self, _principal, _tenant_id, _request):
			raise AssessmentInstrumentUnavailable("approval registry is unavailable")

	result = AssessmentIntelligenceEngine(
		UnavailableService(), Consent(),
	).assess(
		_context(DATA_PURPOSE_ASSESSMENT, "assessments:submit"),
		{
			"observed_at": datetime.now(timezone.utc).isoformat(),
			"capabilities": ["wellbeing"],
			"signals": {"mood": 2},
			"instrument_id": "test-instrument",
			"instrument_version": "1.0",
		},
	)

	assert result.status is EngineResponseStatus.UNAVAILABLE
	assert result.result == {}


def test_assessment_operation_bounds_capabilities_and_signals():
	engine = AssessmentIntelligenceEngine(object(), Consent())
	operation, = engine.operations()
	validator = Draft202012Validator(operation.request_data_schema)
	base = {
		"observed_at": datetime.now(timezone.utc).isoformat(),
		"capabilities": ["wellbeing"],
		"signals": {f"signal-{index}": index for index in range(101)},
	}
	assert not validator.is_valid(base)
	base["signals"] = {"mood": 1}
	base["capabilities"] = [f"capability-{index}" for index in range(101)]
	assert not validator.is_valid(base)


def test_longitudinal_adapter_records_and_projects_consent_scoped_state():
	model = LongitudinalStateModel(Consent())
	engine = LongitudinalIntelligenceEngine(model)
	context = _context(
		DATA_PURPOSE_LONGITUDINAL_STATE,
		"state:observations:write",
		"state:snapshot:read",
	)
	now = datetime.now(timezone.utc)
	created = engine.record(context, {
		"observation_id": "observation:1",
		"key": "mood",
		"value_code": "low",
		"evidence_class": EvidenceClass.DIRECT_REPORT.value,
		"source_ref": "source:1",
		"observed_at": now.isoformat(),
		"recorded_at": now.isoformat(),
		"methodology_version": "state:v1",
	})
	snapshot = engine.snapshot(context, {})

	assert created.result["recorded"] is True
	assert snapshot.result["current"][0]["value_code"] == "low"
	assert snapshot.result["current"][0]["evidence_class"] == "direct_report"
	retracted = engine.retract(context, {
		"event_id": "event:1",
		"observation_id": "observation:1",
		"reason": RetractionReason.CORRECTED.value,
		"retracted_at": datetime.now(timezone.utc).isoformat(),
	})
	assert retracted.result["retracted"] is True
	assert engine.snapshot(context, {}).result["history"] == []

	erase_context = EngineRequestContext(
		_principal("state:subject:erase"),
		"request:erase-state",
		"pamha.longitudinal_state.erase",
	)
	with pytest.raises(RuntimeError, match="Coordinated subject deletion"):
		engine.erase_subject(erase_context, {"subject_ref": SUBJECT})

	class DeletionCoordinator:
		def erase_subject(self, tenant_id, subject_ref, *, actor_ref):
			assert tenant_id == TENANT
			assert subject_ref == SUBJECT
			assert actor_ref == erase_context.principal.subject
			return DeletionOutcome(
				request_id="deletion-request-1",
				status="complete",
				targets=(DeletionTargetReceipt(
					target="longitudinal_state",
					status="verified_absent",
					deleted_count=2,
					checked_at=datetime.now(timezone.utc).isoformat(),
				),),
				required_targets=frozenset({"longitudinal_state"}),
			)

	engine = LongitudinalIntelligenceEngine(
		model, deletion_coordinator=DeletionCoordinator(),
	)
	assert engine.erase_subject(
		erase_context, {"subject_ref": SUBJECT},
	).result["complete"] is True


def test_recommendation_adapter_fails_closed_when_escalation_router_is_missing():
	class Service:
		consent_verifier = Consent()

		def generate(self, principal, request):
			assert request.subject_ref == SUBJECT
			assert request.facts == ()
			return {
				"status": "safety_escalation_required",
				"recommendations": [],
				"safety_directive": {"decision_ref": "safety-decision:opaque-1"},
			}

	engine = RecommendationIntelligenceEngine(Service())
	result = engine.generate(
		_context(
			DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION,
			"recommendations:intelligence:generate",
		),
		{},
	)

	assert result.status is EngineResponseStatus.UNAVAILABLE
	assert result.result == {}


def test_recommendation_adapter_routes_escalation_without_exposing_recommendations():
	class Service:
		consent_verifier = Consent()

		def generate(self, principal, request):
			return {
				"status": "safety_escalation_required",
				"recommendations": [],
				"safety_directive": {"decision_ref": "safety-decision:opaque-1"},
			}

	class Router:
		calls = []

		def route(self, principal, subject_ref, *, request_id, decision_ref):
			self.calls.append((principal.subject, subject_ref, request_id, decision_ref))
			assert subject_ref == SUBJECT
			assert decision_ref == "safety-decision:opaque-1"
			return "host-handoff:opaque-1"

	router = Router()
	result = RecommendationIntelligenceEngine(
		Service(), escalation_router=router,
	).generate(
		_context(
			DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION,
			"recommendations:intelligence:generate",
		),
		{},
	)

	assert result.status is EngineResponseStatus.COMPLETED
	assert result.result == {
		"status": "safety_escalation_routed",
		"handoff_ref": "host-handoff:opaque-1",
	}
	assert router.calls == [
		("integration:engine-test", SUBJECT, "request:engine-test", "safety-decision:opaque-1"),
	]


def test_engine_service_operations_are_versioned_and_consent_bound():
	operation = AssessmentIntelligenceEngine(
		object(), Consent(),
	).operations()[0]
	assert isinstance(operation, EngineOperation)
	assert operation.path == "/v1/engines/assessment/assessments"
	assert operation.purpose == DATA_PURPOSE_ASSESSMENT
	assert operation.consent_verifier is not None


def test_existing_engine_adapters_enforce_their_own_purpose_boundary():
	assessment = AssessmentIntelligenceEngine(object(), Consent())
	longitudinal = LongitudinalIntelligenceEngine(LongitudinalStateModel(Consent()))
	recommendation = RecommendationIntelligenceEngine(object())
	wrong_purpose = _context("generic_personalization", "assessments:submit")

	with pytest.raises(PermissionError, match="purpose-specific"):
		assessment.assess(wrong_purpose, {})
	with pytest.raises(PermissionError, match="purpose-specific"):
		longitudinal.record(wrong_purpose, {})
	with pytest.raises(PermissionError, match="purpose-specific"):
		recommendation.generate(wrong_purpose, {})
