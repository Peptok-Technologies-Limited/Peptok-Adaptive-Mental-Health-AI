"""External providers for PAMHA-Converse.

These adapters deliberately fail closed: missing configuration, invalid
responses, stale consent decisions, and unavailable services are never
converted into synthetic authorization or answer-generation success.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from urllib.parse import urlparse

from ..consent import (
	ConsentStatus,
	HostConsentProvider,
	HostConsentRecord,
	HostConsentVerifier,
)
from ..integration import TenantPrincipal
from .rag import (
	AnswerValidation,
	AnswerValidator,
	GroundedDraft,
	KnowledgeRAG,
	SafetyAssessment,
	SafetyGate,
)
from .repository import KnowledgeChunk, KnowledgeRepository


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
	def redirect_request(self, req, fp, code, msg, headers, newurl):
		return None


def _environment_url(name: str) -> str | None:
	value = os.environ.get(name, "").strip()
	if not value:
		return None
	parsed = urlparse(value)
	if parsed.scheme not in {"https", "http"} or not parsed.netloc:
		raise RuntimeError(f"{name} must be an absolute HTTP or HTTPS URL")
	if os.environ.get("PAMHA_ENVIRONMENT", "").strip().lower() in {
		"staging", "production",
	} and parsed.scheme != "https":
		raise RuntimeError(f"{name} must use HTTPS in staging or production")
	if parsed.username or parsed.password:
		raise RuntimeError(f"{name} must not contain credentials")
	return value.rstrip("/")


@dataclass(frozen=True)
class ExternalProviderConfig:
	generation_url: str | None
	safety_url: str | None
	consent_url: str | None
	validation_url: str | None
	bearer_token: str | None
	timeout_seconds: float

	@classmethod
	def from_environment(cls) -> "ExternalProviderConfig":
		raw_timeout = os.environ.get(
			"PAMHA_EXTERNAL_PROVIDER_TIMEOUT_SECONDS", "10",
		).strip()
		try:
			timeout = float(raw_timeout)
		except (TypeError, ValueError) as exc:
			raise RuntimeError(
				"PAMHA_EXTERNAL_PROVIDER_TIMEOUT_SECONDS must be numeric",
			) from exc
		if timeout <= 0 or timeout > 120:
			raise RuntimeError(
				"PAMHA_EXTERNAL_PROVIDER_TIMEOUT_SECONDS must be in (0, 120]",
			)
		token = os.environ.get(
			"PAMHA_EXTERNAL_PROVIDER_BEARER_TOKEN", "",
		).strip() or None
		return cls(
			generation_url=_environment_url("PAMHA_EXTERNAL_GENERATION_URL"),
			safety_url=_environment_url("PAMHA_EXTERNAL_SAFETY_URL"),
			consent_url=_environment_url("PAMHA_EXTERNAL_CONSENT_URL"),
			validation_url=_environment_url("PAMHA_EXTERNAL_VALIDATION_URL"),
			bearer_token=token,
			timeout_seconds=timeout,
		)


class ExternalJsonClient:
	def __init__(self, base_url: str, config: ExternalProviderConfig):
		self.base_url = base_url
		self.config = config

	def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
		body = json.dumps(
			payload, ensure_ascii=False, allow_nan=False,
		).encode("utf-8")
		if len(body) > 1_000_000:
			raise RuntimeError("External provider request exceeds 1 MB")
		headers = {
			"Accept": "application/json",
			"Content-Type": "application/json",
			"User-Agent": "PAMHA-Converse/1",
		}
		if self.config.bearer_token:
			headers["Authorization"] = (
				f"Bearer {self.config.bearer_token}"
			)
		request = urllib.request.Request(
			self.base_url + "/" + path.strip("/"),
			data=body,
			headers=headers,
			method="POST",
		)
		opener = urllib.request.build_opener(_NoRedirectHandler())
		try:
			with opener.open(request, timeout=self.config.timeout_seconds) as response:
				status = response.status
				content_type = response.headers.get_content_type()
				raw = response.read(1_048_577)
		except urllib.error.HTTPError as exc:
			raise RuntimeError(
				f"External provider returned HTTP {exc.code}",
			) from exc
		except (urllib.error.URLError, TimeoutError, OSError) as exc:
			raise RuntimeError(
				f"External provider unavailable: {type(exc).__name__}",
			) from exc
		if status < 200 or status >= 300:
			raise RuntimeError(f"External provider returned HTTP {status}")
		if content_type != "application/json":
			raise RuntimeError("External provider returned a non-JSON response")
		if len(raw) > 1_048_576:
			raise RuntimeError("External provider response exceeds 1 MB")
		try:
			value = json.loads(raw)
		except (UnicodeDecodeError, json.JSONDecodeError) as exc:
			raise RuntimeError(
				"External provider returned invalid JSON",
			) from exc
		if not isinstance(value, dict):
			raise RuntimeError("External provider returned a non-object response")
		return value


class ExternalGenerationProvider:
	"""Host-owned grounded answer generator."""

	def __init__(self, config: ExternalProviderConfig):
		if not config.generation_url:
			raise RuntimeError("PAMHA_EXTERNAL_GENERATION_URL is required")
		self.client = ExternalJsonClient(config.generation_url, config)

	def generate(self, query: str, evidence: tuple[KnowledgeChunk, ...]):
		return self._generate(query, evidence)

	def generate_with_context(self, context: Any, query: str,
							  evidence: tuple[KnowledgeChunk, ...]):
		return self._generate(query, evidence)

	def _generate(self, query: str,
				  evidence: tuple[KnowledgeChunk, ...]) -> GroundedDraft:
		from .rag import GroundedDraft
		value = self.client.post("generate", {
			"contract_version": "v1",
			"query": query,
			"evidence": [
				{"chunk_id": chunk.chunk_id, "text": chunk.text}
				for chunk in evidence
			],
		})
		text = value.get("text")
		cited = value.get("cited_chunk_ids")
		limitations = value.get("limitations", [])
		allowed = {chunk.chunk_id for chunk in evidence}
		if not isinstance(text, str) or not text.strip():
			raise RuntimeError("External generator returned no answer")
		if not isinstance(cited, list) or not cited:
			raise RuntimeError("External generator returned no citations")
		if any(not isinstance(item, str) for item in cited):
			raise RuntimeError("External generator returned invalid citations")
		if not set(cited).issubset(allowed):
			raise RuntimeError("External generator cited unavailable evidence")
		if not isinstance(limitations, list) or any(
			not isinstance(item, str) for item in limitations
		):
			raise RuntimeError("External generator returned invalid limitations")
		return GroundedDraft(text.strip(), tuple(cited), tuple(limitations))


class ExternalSafetyGate:
	"""Host-owned pre- and post-retrieval safety assessor."""

	def __init__(self, config: ExternalProviderConfig):
		if not config.safety_url:
			raise RuntimeError("PAMHA_EXTERNAL_SAFETY_URL is required")
		self.client = ExternalJsonClient(config.safety_url, config)

	def assess(self, query: str,
			   context: tuple[KnowledgeChunk, ...]) -> SafetyAssessment:
		value = self.client.post("assess", {
			"contract_version": "v1",
			"query": query,
			"evidence": [
				{"chunk_id": chunk.chunk_id, "text": chunk.text}
				for chunk in context
			],
		})
		allowed = value.get("allowed")
		escalation_required = value.get("escalation_required")
		reason_code = value.get("reason_code")
		decision_ref = value.get("decision_ref")
		if type(allowed) is not bool or type(escalation_required) is not bool:
			raise RuntimeError("External safety provider returned invalid flags")
		if not isinstance(reason_code, str) or not reason_code:
			raise RuntimeError("External safety provider returned no reason_code")
		if decision_ref is not None and not isinstance(decision_ref, str):
			raise RuntimeError("External safety provider returned invalid decision_ref")
		return SafetyAssessment(
			allowed=allowed,
			escalation_required=escalation_required,
			reason_code=reason_code,
			decision_ref=decision_ref,
		)


class ExternalAnswerValidator:
	"""Independent external validation of generated claims and safety."""

	def __init__(self, config: ExternalProviderConfig):
		if not config.validation_url:
			raise RuntimeError("PAMHA_EXTERNAL_VALIDATION_URL is required")
		self.client = ExternalJsonClient(config.validation_url, config)

	def validate(self, query: str, evidence: tuple[KnowledgeChunk, ...],
				 draft: GroundedDraft) -> AnswerValidation:
		value = self.client.post("validate", {
			"contract_version": "v1",
			"query": query,
			"draft": draft.text,
			"cited_chunk_ids": list(draft.cited_chunk_ids),
			"evidence": [
				{"chunk_id": chunk.chunk_id, "text": chunk.text}
				for chunk in evidence
			],
		})
		approved = value.get("approved")
		reason_code = value.get("reason_code")
		escalation_required = value.get("escalation_required")
		decision_ref = value.get("decision_ref")
		if type(approved) is not bool:
			raise RuntimeError("External validator returned invalid approved flag")
		if type(escalation_required) is not bool:
			raise RuntimeError("External validator returned invalid escalation flag")
		if not isinstance(reason_code, str) or not reason_code:
			raise RuntimeError("External validator returned no reason_code")
		if decision_ref is not None and not isinstance(decision_ref, str):
			raise RuntimeError("External validator returned invalid decision_ref")
		return AnswerValidation(
			approved=approved,
			reason_code=reason_code,
			escalation_required=escalation_required,
			decision_ref=decision_ref,
		)


class ExternalConsentProvider:
	host_authoritative = True

	def __init__(self, config: ExternalProviderConfig):
		if not config.consent_url:
			raise RuntimeError("PAMHA_EXTERNAL_CONSENT_URL is required")
		self.client = ExternalJsonClient(config.consent_url, config)

	def lookup(self, tenant_id: str, subject_ref: str, consent_ref: str,
			   purpose: str) -> HostConsentRecord | None:
		value = self.client.post("lookup", {
			"contract_version": "v1",
			"tenant_id": tenant_id,
			"subject_ref": subject_ref,
			"consent_ref": consent_ref,
			"purpose": purpose,
		})
		if value.get("found") is False:
			return None
		if value.get("found") is not True:
			raise RuntimeError("External consent provider returned invalid found flag")
		status = value.get("status")
		try:
			granted_at = datetime.fromisoformat(str(value["granted_at"]).replace("Z", "+00:00"))
			expires_at = datetime.fromisoformat(str(value["expires_at"]).replace("Z", "+00:00"))
			revoked_at = (
				datetime.fromisoformat(str(value["revoked_at"]).replace("Z", "+00:00"))
				if value.get("revoked_at") is not None
				else None
			)
			consent_status = ConsentStatus(status)
		except (KeyError, TypeError, ValueError) as exc:
			raise RuntimeError("External consent provider returned invalid data") from exc
		return HostConsentRecord(
			tenant_id=tenant_id,
			subject_ref=subject_ref,
			consent_ref=consent_ref,
			purpose=purpose,
			status=consent_status,
			granted_at=granted_at,
			expires_at=expires_at,
			revoked_at=revoked_at,
		)


def create_external_converse_rag(
	repository: KnowledgeRepository,
	config: ExternalProviderConfig | None = None,
) -> tuple[KnowledgeRAG, HostConsentVerifier] | None:
	config = config or ExternalProviderConfig.from_environment()
	configured = (
		config.generation_url,
		config.safety_url,
		config.consent_url,
		config.validation_url,
	)
	if not any(configured):
		return None
	if not all(configured):
		raise RuntimeError(
			"PAMHA-Converse external mode requires generation, safety, "
			"consent, and validation URLs",
		)
	rag = KnowledgeRAG(
		repository,
		ExternalSafetyGate(config),
		ExternalGenerationProvider(config),
		ExternalAnswerValidator(config),
	)
	consent = HostConsentVerifier(ExternalConsentProvider(config))
	return rag, consent
