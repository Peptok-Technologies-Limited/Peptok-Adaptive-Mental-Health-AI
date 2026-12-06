from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from ...consent import ConsentVerificationUnavailable
from ...integration import TenantPrincipal
from ...recommendations.services import GROUP_READ_SCOPE, SupportGroupsService
from ..api import EngineOperation, EngineUnavailableError
from ..contracts import (
	EngineConsentVerifier,
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
)

_OPAQUE_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
SOCIAL_SUPPORT_PURPOSE = "social_support_resource_discovery"
SOCIAL_SUPPORT_ENGINE_ID = "social_support"
SOCIAL_SUPPORT_OPERATION_PATH = "/v1/engines/social_support/matches"


@dataclass(frozen=True)
class SocialSupportRequest:
	topic: str | None = None
	language: str | None = None
	geography: str | None = None
	age: int | None = None
	group_format: str | None = None
	limit: int = 20

	def __post_init__(self) -> None:
		for field in ("topic", "language", "geography"):
			value = getattr(self, field)
			if value is not None and (
				not isinstance(value, str) or not _OPAQUE_REFERENCE.fullmatch(value)
			):
				raise ValueError(f"{field} must be an opaque code when supplied")
		if self.age is not None and (
			not isinstance(self.age, int) or isinstance(self.age, bool) or not 0 <= self.age <= 120
		):
			raise ValueError("age must be an integer between 0 and 120")
		if self.group_format is not None and (
			not isinstance(self.group_format, str)
			or self.group_format not in {"online", "in_person", "hybrid"}
		):
			raise ValueError("group_format is unsupported")
		if (
			not isinstance(self.limit, int)
			or isinstance(self.limit, bool)
			or not 1 <= self.limit <= 50
		):
			raise ValueError("limit must be an integer between 1 and 50")


class SupportGroupCatalog(Protocol):
	def search(
		self, principal: TenantPrincipal, tenant_id: str, *, topic: str | None = None,
		language: str | None = None, geography: str | None = None,
		age: int | None = None, group_format: str | None = None, limit: int = 100,
	) -> tuple[dict[str, Any], ...]: ...


class SocialSupportEngine:
	"""Adapts the existing support-group catalog and emits eligible references only."""

	def __init__(
		self,
		catalog: SupportGroupCatalog | SupportGroupsService | None,
		consent_verifier: EngineConsentVerifier | None,
	) -> None:
		self.catalog = catalog
		self.consent_verifier = consent_verifier

	def discover(
		self, context: EngineRequestContext, request: SocialSupportRequest,
	) -> EngineResponse:
		if not isinstance(context, EngineRequestContext):
			raise TypeError("context must be an EngineRequestContext")
		if not isinstance(request, SocialSupportRequest):
			raise TypeError("request must be a SocialSupportRequest")
		if context.purpose != SOCIAL_SUPPORT_PURPOSE:
			return self._withheld(context, "Support discovery requires its purpose-specific consent.")
		if context.subject_ref is None or context.consent_ref is None:
			return self._withheld(context, "Subject consent is required for support discovery.")
		if self.consent_verifier is None:
			return self._unavailable(context, "No trusted consent verifier is configured.")
		try:
			authorize_engine_context(context, GROUP_READ_SCOPE, self.consent_verifier)
		except PermissionError:
			return self._withheld(context, "Support discovery authorization was not satisfied.")
		except ConsentVerificationUnavailable:
			return self._unavailable(context, "Support discovery authorization could not be verified.")
		if self.catalog is None:
			return self._unavailable(context, "No support-resource catalog is configured.")
		return self._search_eligible(context, request)

	def operations(self) -> tuple[EngineOperation, ...]:
		if self.consent_verifier is None:
			raise ValueError("Social support operations require a consent verifier")

		def handle(
			context: EngineRequestContext, data: Mapping[str, Any],
		) -> EngineResponse:
			return self.discover(context, _social_support_request(data))

		return (EngineOperation(
			path=SOCIAL_SUPPORT_OPERATION_PATH,
			engine_id=SOCIAL_SUPPORT_ENGINE_ID,
			required_scope=GROUP_READ_SCOPE,
			purpose=SOCIAL_SUPPORT_PURPOSE,
			handler=handle,
			consent_verifier=self.consent_verifier,
			request_data_schema={
				"type": "object",
				"properties": {
					"topic": {"type": "string"},
					"language": {"type": "string"},
					"geography": {"type": "string"},
					"age": {"type": "integer", "minimum": 0, "maximum": 120},
					"group_format": {
						"type": "string",
						"enum": ["online", "in_person", "hybrid"],
					},
					"limit": {"type": "integer", "minimum": 1, "maximum": 50},
				},
				"additionalProperties": False,
			},
		),)

	def _search_eligible(
		self, context: EngineRequestContext, request: SocialSupportRequest,
	) -> EngineResponse:
		if self.catalog is None:
			return self._unavailable(context, "No support-resource catalog is configured.")
		try:
			records = self.catalog.search(
				context.principal,
				context.tenant_id,
				topic=request.topic,
				language=request.language,
				geography=request.geography,
				age=request.age,
				group_format=request.group_format,
				limit=request.limit,
			)
			if not isinstance(records, (tuple, list)):
				raise TypeError("Catalog returned an unsupported response")
			if len(records) > request.limit:
				raise ValueError("Catalog returned more resources than requested")
			references = []
			for record in records:
				if not isinstance(record, dict):
					raise TypeError("Catalog returned an unsupported resource")
				reference = record.get("group_id")
				if not isinstance(reference, str):
					raise TypeError("Catalog returned an invalid resource reference")
				if not _OPAQUE_REFERENCE.fullmatch(reference):
					raise ValueError("Catalog returned an invalid resource reference")
				if reference not in references:
					references.append(reference)
		except (EngineUnavailableError, ConnectionError, OSError, TimeoutError, TypeError, ValueError):
			return self._unavailable(context, "The eligible-resource catalog could not be queried safely.")
		return EngineResponse(
			engine_id=SOCIAL_SUPPORT_ENGINE_ID,
			request_id=context.request_id,
			status=EngineResponseStatus.COMPLETED,
			result={
				"resource_kind": "support_group",
				"eligible_resource_refs": references,
			},
			limitations=("Only eligible support-resource references are returned.",),
		)

	@staticmethod
	def _withheld(context: EngineRequestContext, reason: str) -> EngineResponse:
		return EngineResponse(
			SOCIAL_SUPPORT_ENGINE_ID, context.request_id, EngineResponseStatus.WITHHELD, {},
			uncertainty=reason,
			limitations=("No resource references are returned without valid authorization.",),
		)

	@staticmethod
	def _unavailable(context: EngineRequestContext, reason: str) -> EngineResponse:
		return EngineResponse(
			SOCIAL_SUPPORT_ENGINE_ID, context.request_id, EngineResponseStatus.UNAVAILABLE, {},
			uncertainty=reason,
			limitations=("Resource eligibility could not be verified.",),
		)


def _social_support_request(data: Mapping[str, Any]) -> SocialSupportRequest:
	if not isinstance(data, Mapping):
		raise TypeError("data must be an object")
	allowed = {"topic", "language", "geography", "age", "group_format", "limit"}
	if set(data).difference(allowed):
		raise ValueError("Social support data contains unsupported fields")
	return SocialSupportRequest(**dict(data))
