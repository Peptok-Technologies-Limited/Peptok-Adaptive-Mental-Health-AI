from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Protocol


class ConsentStatus(str, Enum):
	ACTIVE = "active"
	REVOKED = "revoked"
	WITHDRAWN = "withdrawn"
	DENIED = "denied"


@dataclass(frozen=True)
class HostConsentRecord:
	"""A host-owned consent decision returned by the host integration adapter."""

	tenant_id: str
	subject_ref: str
	consent_ref: str
	purpose: str
	status: ConsentStatus
	granted_at: datetime
	expires_at: datetime
	revoked_at: datetime | None = None

	def __post_init__(self) -> None:
		for name in ("tenant_id", "subject_ref", "consent_ref", "purpose"):
			value = getattr(self, name)
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{name} must be a non-empty reference")
		if not isinstance(self.status, ConsentStatus):
			raise TypeError("status must be a ConsentStatus")
		for name in ("granted_at", "expires_at"):
			value = getattr(self, name)
			if (
				not isinstance(value, datetime)
				or value.tzinfo is None
				or value.utcoffset() is None
			):
				raise ValueError(f"{name} must be a timezone-aware timestamp")
		if self.expires_at <= self.granted_at:
			raise ValueError("expires_at must be later than granted_at")
		if self.revoked_at is not None and (
			not isinstance(self.revoked_at, datetime)
			or self.revoked_at.tzinfo is None
			or self.revoked_at.utcoffset() is None
		):
			raise ValueError("revoked_at must be timezone-aware when supplied")


class HostConsentProvider(Protocol):
	"""Adapter to the platform's authoritative consent service; no local UX/store."""

	def lookup(
		self, tenant_id: str, subject_ref: str, consent_ref: str, purpose: str,
	) -> HostConsentRecord | None:
		...


class PurposeConsentChecker(Protocol):
	def is_authorized(
		self, tenant_id: str, subject_ref: str, consent_ref: str, purpose: str,
	) -> bool:
		...


class ConsentVerificationUnavailable(RuntimeError):
	"""The host consent authority could not provide a trustworthy decision."""


def verify_purpose_consent(
	verifier: PurposeConsentChecker,
	tenant_id: str,
	subject_ref: str,
	consent_ref: str,
	purpose: str,
) -> bool:
	if not callable(getattr(verifier, "is_authorized", None)):
		raise ConsentVerificationUnavailable("A trusted consent verifier is required")
	if (
		os.environ.get("PAMHA_ENVIRONMENT") in {"staging", "production"}
		and getattr(verifier, "host_authoritative", False) is not True
	):
		raise ConsentVerificationUnavailable(
			"Hosted subject operations require the authoritative host consent verifier",
		)
	try:
		authorized = verifier.is_authorized(
			tenant_id, subject_ref, consent_ref, purpose,
		)
	except ConsentVerificationUnavailable:
		raise
	except Exception as error:
		raise ConsentVerificationUnavailable(
			"Purpose-specific consent status could not be verified",
		) from error
	if type(authorized) is not bool:
		raise ConsentVerificationUnavailable(
			"Consent verifier returned an invalid authorization result",
		)
	return authorized


class HostConsentVerifier:
	"""Verify a live, purpose-specific host consent decision on each operation."""

	host_authoritative = True

	def __init__(
		self,
		provider: HostConsentProvider,
		*,
		clock: Callable[[], datetime] | None = None,
	):
		if not callable(getattr(provider, "lookup", None)):
			raise TypeError("provider must implement lookup()")
		if clock is not None and not callable(clock):
			raise TypeError("clock must be callable")
		self.provider = provider
		self.clock = clock or (lambda: datetime.now(timezone.utc))

	def is_authorized(
		self, tenant_id: str, subject_ref: str, consent_ref: str, purpose: str,
	) -> bool:
		try:
			record = self.provider.lookup(
				tenant_id, subject_ref, consent_ref, purpose,
			)
		except Exception as error:
			raise ConsentVerificationUnavailable(
				"Host consent authority could not be reached",
			) from error
		if record is None:
			return False
		if not isinstance(record, HostConsentRecord):
			raise ConsentVerificationUnavailable(
				"Host consent authority returned an invalid decision",
			)
		if (
			record.tenant_id != tenant_id
			or record.subject_ref != subject_ref
			or record.consent_ref != consent_ref
			or record.purpose != purpose
		):
			raise ConsentVerificationUnavailable(
				"Host consent authority returned a decision for a different request",
			)
		if record.status is not ConsentStatus.ACTIVE or record.revoked_at is not None:
			return False
		try:
			now = self.clock()
		except Exception as error:
			raise ConsentVerificationUnavailable("Consent clock is unavailable") from error
		if (
			not isinstance(now, datetime)
			or now.tzinfo is None
			or now.utcoffset() is None
		):
			raise ConsentVerificationUnavailable("Consent clock returned an invalid time")
		now = now.astimezone(timezone.utc)
		return record.granted_at <= now < record.expires_at


__all__ = [
	"ConsentStatus",
	"ConsentVerificationUnavailable",
	"HostConsentProvider",
	"HostConsentRecord",
	"HostConsentVerifier",
	"PurposeConsentChecker",
	"verify_purpose_consent",
]
