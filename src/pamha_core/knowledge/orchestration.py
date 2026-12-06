from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Protocol

from ..consent import PurposeConsentChecker, verify_purpose_consent
from ..integration import TenantPrincipal
from ..intelligence.contracts import EngineRequestContext
from .rag import KnowledgeRAG, RAGResponse

_LOGGER = logging.getLogger(__name__)
_OPAQUE_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
ANSWER_PURPOSE = "pamha.knowledge.answer"
_DISPATCH_STATES = frozenset({"queued", "dispatched", "retrying", "failed", "unavailable"})
_ACKNOWLEDGEMENT_STATES = frozenset({"pending", "acknowledged", "unavailable"})


@dataclass(frozen=True)
class HandoffReceipt:
	"""Opaque, durable host-workflow receipt; dispatch is not human acknowledgement."""

	handoff_ref: str
	dispatch_status: str
	acknowledgement_status: str
	retry_count: int

	def __post_init__(self) -> None:
		if not isinstance(self.handoff_ref, str) or not _OPAQUE_REFERENCE.fullmatch(
			self.handoff_ref,
		):
			raise ValueError("handoff_ref must be an opaque provider receipt")
		if not isinstance(self.dispatch_status, str) or self.dispatch_status not in _DISPATCH_STATES:
			raise ValueError("Unsupported handoff dispatch status")
		if (
			not isinstance(self.acknowledgement_status, str)
			or self.acknowledgement_status not in _ACKNOWLEDGEMENT_STATES
		):
			raise ValueError("Unsupported handoff acknowledgement status")
		if (
			not isinstance(self.retry_count, int)
			or isinstance(self.retry_count, bool)
			or self.retry_count < 0
		):
			raise ValueError("retry_count must be a non-negative integer")


class SafetyEscalationRouter(Protocol):
	"""Host-owned durable dispatch workflow, including retries and human acknowledgement."""

	def route(
		self, principal: TenantPrincipal, *, request_id: str, decision_ref: str,
	) -> HandoffReceipt:
		"""Idempotently persist and dispatch by request_id; return the durable receipt/state."""
		...

	def retry(
		self, principal: TenantPrincipal, *, request_id: str, handoff_ref: str,
	) -> HandoffReceipt:
		"""Persist each retry and make request_id idempotent."""
		...

	def get_status(
		self, principal: TenantPrincipal, *, handoff_ref: str,
	) -> HandoffReceipt:
		"""Return the latest durable, tenant-scoped dispatch and acknowledgement state."""
		...

	def acknowledge(
		self,
		principal: TenantPrincipal,
		*,
		request_id: str,
		handoff_ref: str,
		acknowledgement_ref: str,
	) -> HandoffReceipt:
		"""Record a host-verified human acknowledgement, never infer contact from dispatch."""
		...


def validate_escalation_router(router: SafetyEscalationRouter | None) -> None:
	if router is None:
		return
	for method_name in ("route", "retry", "get_status", "acknowledge"):
		if not callable(getattr(router, method_name, None)):
			raise TypeError(
				"escalation_router must implement route, retry, get_status, and acknowledge",
			)


@dataclass(frozen=True)
class KnowledgeAnswerOutcome:
	response: RAGResponse
	dispatch_status: str
	acknowledgement_status: str
	handoff_ref: str | None = None
	retry_count: int = 0

	@property
	def dispatch_failed(self) -> bool:
		return self.dispatch_status in {"failed", "unavailable"}


def authorize_answer_context(
	context: EngineRequestContext,
	consent_verifier: PurposeConsentChecker,
) -> None:
	if not isinstance(context, EngineRequestContext):
		raise TypeError("context must be an EngineRequestContext")
	if context.purpose != ANSWER_PURPOSE:
		raise PermissionError("Knowledge answers require purpose-specific consent")
	if context.subject_ref is None or context.consent_ref is None:
		raise PermissionError("Knowledge answers require subject-specific consent")
	if not verify_purpose_consent(
		consent_verifier,
		context.tenant_id,
		context.subject_ref,
		context.consent_ref,
		ANSWER_PURPOSE,
	):
		raise PermissionError("Active purpose-specific consent is required")


def answer_with_handoff(
	rag: KnowledgeRAG,
	context: EngineRequestContext,
	consent_verifier: PurposeConsentChecker,
	escalation_router: SafetyEscalationRouter | None,
	query: str,
	**answer_options: object,
) -> KnowledgeAnswerOutcome:
	"""Apply one consent, answer, and escalation contract to all Knowledge entry points."""
	authorize_answer_context(context, consent_verifier)
	response = rag.answer(
		context.tenant_id,
		query,
		**answer_options,
		inference_context=context,
	)
	if response.status != "escalation_required":
		return KnowledgeAnswerOutcome(
			response,
			"not_required",
			"not_applicable",
		)

	decision_ref = response.safety_decision_ref
	if escalation_router is None or not isinstance(decision_ref, str) or not _OPAQUE_REFERENCE.fullmatch(
		decision_ref,
	):
		return _unavailable_handoff(response)
	try:
		receipt = escalation_router.route(
			context.principal,
			request_id=context.request_id,
			decision_ref=decision_ref,
		)
		if not isinstance(receipt, HandoffReceipt):
			raise TypeError("Host escalation workflow returned an invalid receipt")
	except Exception as error:  # noqa: BLE001 - host workflow failures must fail closed as unavailable.
		_LOGGER.error(
			"Knowledge escalation dispatch failed error_type=%s",
			type(error).__name__,
		)
		return _unavailable_handoff(response)
	return KnowledgeAnswerOutcome(
		response,
		receipt.dispatch_status,
		receipt.acknowledgement_status,
		receipt.handoff_ref,
		receipt.retry_count,
	)


def retry_handoff(
	router: SafetyEscalationRouter,
	principal: TenantPrincipal,
	*,
	request_id: str,
	handoff_ref: str,
) -> HandoffReceipt:
	return _validated_router_receipt(
		router.retry(principal, request_id=request_id, handoff_ref=handoff_ref),
	)


def get_handoff_status(
	router: SafetyEscalationRouter,
	principal: TenantPrincipal,
	*,
	handoff_ref: str,
) -> HandoffReceipt:
	return _validated_router_receipt(
		router.get_status(principal, handoff_ref=handoff_ref),
	)


def acknowledge_handoff(
	router: SafetyEscalationRouter,
	principal: TenantPrincipal,
	*,
	request_id: str,
	handoff_ref: str,
	acknowledgement_ref: str,
) -> HandoffReceipt:
	return _validated_router_receipt(router.acknowledge(
		principal,
		request_id=request_id,
		handoff_ref=handoff_ref,
		acknowledgement_ref=acknowledgement_ref,
	))


def serialize_handoff(receipt: HandoffReceipt) -> dict[str, object]:
	return {
		"handoff_ref": receipt.handoff_ref,
		"dispatch_status": receipt.dispatch_status,
		"acknowledgement_status": receipt.acknowledgement_status,
		"retry_count": receipt.retry_count,
	}


def _validated_router_receipt(receipt: object) -> HandoffReceipt:
	if not isinstance(receipt, HandoffReceipt):
		raise TypeError("Host escalation workflow returned an invalid receipt")
	return receipt


def _unavailable_handoff(response: RAGResponse) -> KnowledgeAnswerOutcome:
	return KnowledgeAnswerOutcome(
		response,
		"unavailable",
		"unavailable",
	)


__all__ = [
	"ANSWER_PURPOSE",
	"HandoffReceipt",
	"KnowledgeAnswerOutcome",
	"SafetyEscalationRouter",
	"acknowledge_handoff",
	"answer_with_handoff",
	"authorize_answer_context",
	"get_handoff_status",
	"retry_handoff",
	"serialize_handoff",
	"validate_escalation_router",
]
