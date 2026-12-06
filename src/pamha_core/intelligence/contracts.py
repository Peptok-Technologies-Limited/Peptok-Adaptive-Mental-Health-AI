from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol

from ..consent import verify_purpose_consent
from ..integration import TenantPrincipal
from ..timeouts import current_request_time

_OPAQUE_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_ENGINE_ID = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_PSEUDONYMOUS_SUBJECT = re.compile(
	r"^psn:v1:[A-Za-z0-9._-]{1,48}:[0-9a-f]{64}$",
)


def is_pseudonymous_subject_reference(value: object) -> bool:
	return isinstance(value, str) and bool(_PSEUDONYMOUS_SUBJECT.fullmatch(value))


class EngineConsentVerifier(Protocol):
	def is_authorized(
		self, tenant_id: str, subject_ref: str, consent_ref: str, purpose: str,
	) -> bool:
		...


class EngineResponseStatus(str, Enum):
	COMPLETED = "completed"
	INSUFFICIENT_EVIDENCE = "insufficient_evidence"
	ESCALATION_REQUIRED = "escalation_required"
	WITHHELD = "withheld"
	UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class EngineRequestContext:
	"""Trusted identity and purpose shared by internal engine calls.

	Tenant identity is derived from the verified principal and is never accepted
	as a separate request-body field.
	"""

	principal: TenantPrincipal
	request_id: str
	purpose: str
	subject_ref: str | None = None
	consent_ref: str | None = None
	contract_version: str = "v1"
	deadline_monotonic: float | None = None

	def __post_init__(self) -> None:
		if not isinstance(self.principal, TenantPrincipal):
			raise TypeError("principal must be a verified TenantPrincipal")
		if not isinstance(self.request_id, str) or not _REQUEST_ID.fullmatch(self.request_id):
			raise ValueError("request_id must be a valid opaque correlation reference")
		if not isinstance(self.purpose, str) or not _OPAQUE_REFERENCE.fullmatch(self.purpose):
			raise ValueError("purpose must be a non-empty purpose identifier")
		if (self.subject_ref is None) != (self.consent_ref is None):
			raise ValueError("subject_ref and consent_ref must be supplied together")
		for name in ("subject_ref", "consent_ref"):
			value = getattr(self, name)
			if value is not None and (
				not isinstance(value, str) or not _OPAQUE_REFERENCE.fullmatch(value)
			):
				raise ValueError(f"{name} must be a non-empty opaque reference")
		if (
			os.environ.get("PAMHA_ENVIRONMENT") in {"staging", "production"}
			and self.subject_ref is not None
			and not is_pseudonymous_subject_reference(self.subject_ref)
		):
			raise ValueError("Subject references must be pseudonymous in hosted environments")
		if self.contract_version != "v1":
			raise ValueError("Unsupported engine request contract version")
		if self.deadline_monotonic is not None and (
			isinstance(self.deadline_monotonic, bool)
			or not isinstance(self.deadline_monotonic, (int, float))
		):
			raise TypeError("deadline_monotonic must be a monotonic timestamp")

	@property
	def tenant_id(self) -> str:
		return self.principal.tenant_id

	def remaining_seconds(self, *, now: float | None = None) -> float | None:
		"""Return the remaining cooperative deadline, or None when not orchestrated."""
		if self.deadline_monotonic is None:
			return None
		current = current_request_time() if now is None else now
		return max(0.0, self.deadline_monotonic - current)


@dataclass(frozen=True)
class EngineResponse:
	"""Common internal response envelope; domain payloads remain engine-owned."""

	engine_id: str
	request_id: str
	status: EngineResponseStatus
	result: Mapping[str, Any]
	evidence_refs: tuple[str, ...] = ()
	uncertainty: str | None = None
	limitations: tuple[str, ...] = ()
	contract_version: str = "v1"

	def __post_init__(self) -> None:
		if not isinstance(self.engine_id, str) or not _ENGINE_ID.fullmatch(self.engine_id):
			raise ValueError("engine_id must be a stable snake_case identifier")
		if not isinstance(self.request_id, str) or not _REQUEST_ID.fullmatch(self.request_id):
			raise ValueError("request_id must be a valid opaque correlation reference")
		if not isinstance(self.status, EngineResponseStatus):
			raise TypeError("status must be an EngineResponseStatus")
		if not isinstance(self.result, Mapping):
			raise TypeError("result must be a JSON object")
		if any(not isinstance(key, str) for key in self.result):
			raise ValueError("result keys must be strings")
		try:
			json.dumps(dict(self.result), allow_nan=False)
		except (TypeError, ValueError) as error:
			raise ValueError("result must contain finite JSON values") from error
		if not isinstance(self.evidence_refs, tuple) or any(
			not isinstance(reference, str) or not _OPAQUE_REFERENCE.fullmatch(reference)
			for reference in self.evidence_refs
		):
			raise ValueError("evidence_refs must contain opaque references")
		if self.uncertainty is not None and (
			not isinstance(self.uncertainty, str) or not self.uncertainty.strip()
		):
			raise ValueError("uncertainty must be non-empty text when supplied")
		if not isinstance(self.limitations, tuple) or any(
			not isinstance(limitation, str) or not limitation.strip()
			for limitation in self.limitations
		):
			raise ValueError("limitations must contain non-empty text")
		if self.status in {
			EngineResponseStatus.WITHHELD, EngineResponseStatus.UNAVAILABLE,
		} and (self.result or self.evidence_refs):
			raise ValueError("withheld and unavailable responses must not expose result data")
		if self.contract_version != "v1":
			raise ValueError("Unsupported engine response contract version")


def authorize_engine_context(
	context: EngineRequestContext,
	required_scope: str,
	consent_verifier: EngineConsentVerifier | None = None,
) -> None:
	"""Enforce a service scope and, for subject data, trusted purpose consent."""
	if not isinstance(context, EngineRequestContext):
		raise TypeError("context must be an EngineRequestContext")
	if not isinstance(required_scope, str) or not required_scope.strip():
		raise ValueError("required_scope must be non-empty")
	if required_scope not in context.principal.scopes:
		raise PermissionError(f"Missing required scope: {required_scope}")
	subject_ref = context.subject_ref
	consent_ref = context.consent_ref
	if subject_ref is None:
		return
	if consent_ref is None or consent_verifier is None:
		raise RuntimeError("A trusted consent verifier is required for subject-level engine calls")
	authorized = verify_purpose_consent(
		consent_verifier,
		context.tenant_id,
		subject_ref,
		consent_ref,
		context.purpose,
	)
	if not authorized:
		raise PermissionError("Active purpose-specific consent is required")


def serialize_engine_response(response: EngineResponse) -> dict[str, Any]:
	if not isinstance(response, EngineResponse):
		raise TypeError("response must be an EngineResponse")
	return {
		"contract_version": response.contract_version,
		"engine_id": response.engine_id,
		"request_id": response.request_id,
		"status": response.status.value,
		"result": dict(response.result),
		"evidence_refs": list(response.evidence_refs),
		"uncertainty": response.uncertainty,
		"limitations": list(response.limitations),
	}
