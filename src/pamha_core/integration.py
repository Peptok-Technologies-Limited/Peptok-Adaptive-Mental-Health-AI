from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

ASSESSMENT_SUBMIT_SCOPE = "assessments:submit"
_ASSESSMENT_IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,63}$")
_ASSESSMENT_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")


@dataclass(frozen=True)
class TenantPrincipal:
	"""Identity and scopes produced by a trusted platform authentication adapter."""

	tenant_id: str
	subject: str
	scopes: frozenset[str]
	roles: frozenset[str] = frozenset()
	mfa_verified: bool = False

	def __post_init__(self) -> None:
		if (not isinstance(self.tenant_id, str) or not self.tenant_id.strip()
				or not isinstance(self.subject, str) or not self.subject.strip()):
			raise ValueError("tenant_id and subject are required")
		if not isinstance(self.scopes, frozenset) or any(
			not isinstance(scope, str) or not scope.strip() for scope in self.scopes
		):
			raise ValueError("scopes must be a set of non-empty strings")
		if not isinstance(self.roles, frozenset) or any(
			not isinstance(role, str) or not role.strip() for role in self.roles
		):
			raise ValueError("roles must be a set of non-empty strings")
		if not isinstance(self.mfa_verified, bool):
			raise TypeError("mfa_verified must be a boolean")


def authorize_tenant(principal: TenantPrincipal, tenant_id: str, scope: str) -> None:
	if tenant_id != principal.tenant_id:
		raise PermissionError("Tenant scope mismatch")
	if scope not in principal.scopes:
		raise PermissionError(f"Missing required scope: {scope}")


@dataclass(frozen=True)
class AssessmentRequest:
	"""Versioned, platform-neutral signals; tenant identity is carried separately."""

	subject_ref: str
	observed_at: datetime
	signals: Mapping[str, Any]
	capabilities: tuple[str, ...]
	contract_version: str = "v1"
	instrument_id: str | None = None
	instrument_version: str | None = None

	def __post_init__(self) -> None:
		if self.contract_version != "v1":
			raise ValueError("Unsupported assessment contract version")
		if not isinstance(self.subject_ref, str) or not self.subject_ref.strip():
			raise ValueError("subject_ref is required")
		if (not isinstance(self.capabilities, tuple) or not self.capabilities
				or any(not isinstance(item, str) or not item.strip()
											 for item in self.capabilities)
				or len(set(self.capabilities)) != len(self.capabilities)):
			raise ValueError("at least one requested capability is required")
		if (not isinstance(self.observed_at, datetime) or self.observed_at.tzinfo is None
				or self.observed_at.utcoffset() is None):
			raise ValueError("observed_at must include a timezone")
		if not isinstance(self.signals, Mapping):
			raise ValueError("signals must be a JSON object")
		if (self.instrument_id is None) != (self.instrument_version is None):
			raise ValueError("instrument_id and instrument_version must be supplied together")
		if self.instrument_id is not None and (
			not isinstance(self.instrument_id, str)
			or not _ASSESSMENT_IDENTIFIER.fullmatch(self.instrument_id)
		):
			raise ValueError("instrument_id must be a stable identifier")
		if self.instrument_version is not None and (
			not isinstance(self.instrument_version, str)
			or not _ASSESSMENT_VERSION.fullmatch(self.instrument_version)
		):
			raise ValueError("instrument_version must be a stable version identifier")
		try:
			json.dumps(dict(self.signals), allow_nan=False)
		except (TypeError, ValueError) as exc:
			raise ValueError("signals must contain finite JSON values") from exc


@dataclass(frozen=True)
class WellnessOutput:
	capability: str
	value: Any
	explanations: tuple[str, ...] = ()
	confidence: float | None = None
	safety_flags: tuple[str, ...] = ()

	def __post_init__(self) -> None:
		if not isinstance(self.capability, str) or not self.capability.strip():
			raise ValueError("capability is required")
		if self.confidence is not None and (
			isinstance(self.confidence, bool) or not isinstance(self.confidence, (int, float))
			or not math.isfinite(self.confidence) or not 0 <= self.confidence <= 1
		):
			raise ValueError("confidence must be finite and between 0 and 1")
		try:
			json.dumps(self.value, allow_nan=False)
		except (TypeError, ValueError) as exc:
			raise ValueError("value must be JSON serializable") from exc


@dataclass(frozen=True)
class AssessmentResponse:
	assessment_id: str
	subject_ref: str
	generated_at: datetime
	outputs: tuple[WellnessOutput, ...]
	contract_version: str = "v1"

	def __post_init__(self) -> None:
		if (not isinstance(self.assessment_id, str) or not self.assessment_id.strip()
				or not isinstance(self.subject_ref, str) or not self.subject_ref.strip()):
			raise ValueError("assessment_id and subject_ref are required")
		if self.contract_version != "v1":
			raise ValueError("Unsupported assessment contract version")
		if (not isinstance(self.generated_at, datetime) or self.generated_at.tzinfo is None
				or self.generated_at.utcoffset() is None):
			raise ValueError("generated_at must include a timezone")


@dataclass(frozen=True)
class TenantIntegrationSettings:
	tenant_id: str
	enabled_capabilities: frozenset[str]
	max_signal_bytes: int = 65536

	def __post_init__(self) -> None:
		if not isinstance(self.tenant_id, str) or not self.tenant_id.strip():
			raise ValueError("tenant_id is required")
		if not isinstance(self.enabled_capabilities, frozenset) or any(
			not isinstance(capability, str) or not capability.strip()
			for capability in self.enabled_capabilities
		):
			raise ValueError("enabled_capabilities must be a set of non-empty strings")
		if self.max_signal_bytes < 1:
			raise ValueError("max_signal_bytes must be positive")


class AssessmentProcessor(Protocol):
	def assess(self, tenant_id: str, request: AssessmentRequest) -> AssessmentResponse: ...


class TenantSettingsProvider(Protocol):
	def for_tenant(self, tenant_id: str) -> TenantIntegrationSettings: ...


class AssessmentService:
	"""Framework-neutral, tenant-authorized entry point for interchangeable capabilities."""

	def __init__(self, processor: AssessmentProcessor, settings: TenantSettingsProvider):
		self.processor = processor
		self.settings = settings

	def assess(self, principal: TenantPrincipal, tenant_id: str,
			   request: AssessmentRequest) -> AssessmentResponse:
		authorize_tenant(principal, tenant_id, ASSESSMENT_SUBMIT_SCOPE)
		settings = self.settings.for_tenant(principal.tenant_id)
		if settings.tenant_id != principal.tenant_id:
			raise RuntimeError("Settings provider returned a different tenant")
		if not set(request.capabilities).issubset(settings.enabled_capabilities):
			raise PermissionError("Requested capability is disabled for this tenant")
		payload_size = len(json.dumps(dict(request.signals), allow_nan=False).encode("utf-8"))
		if payload_size > settings.max_signal_bytes:
			raise ValueError("Assessment signals exceed the tenant's configured payload limit")
		response = self.processor.assess(principal.tenant_id, request)
		if response.subject_ref != request.subject_ref:
			raise RuntimeError("Assessment processor returned a different subject_ref")
		if any(output.capability not in request.capabilities for output in response.outputs):
			raise RuntimeError("Assessment processor returned an unrequested capability")
		return response