from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from .data.postgres import PostgresDatabase
from .inference.observability import configure_structured_logging

_OPAQUE_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_EVENT = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


@dataclass(frozen=True)
class SecurityAuditEvent:
	event_id: str
	request_id: str
	tenant_id: str
	actor_ref: str
	engine_id: str
	purpose: str
	action: str
	decision: str
	occurred_at: datetime
	subject_ref: str | None = None

	def __post_init__(self) -> None:
		try:
			uuid.UUID(self.event_id)
		except (AttributeError, TypeError, ValueError) as error:
			raise ValueError("event_id must be a UUID") from error
		for name in ("request_id", "tenant_id", "actor_ref", "purpose"):
			value = getattr(self, name)
			if not isinstance(value, str) or not _OPAQUE_REFERENCE.fullmatch(value):
				raise ValueError(f"{name} must be a non-empty opaque reference")
		if self.subject_ref is not None and (
			not isinstance(self.subject_ref, str)
			or not _OPAQUE_REFERENCE.fullmatch(self.subject_ref)
		):
			raise ValueError("subject_ref must be a non-empty opaque reference")
		if not isinstance(self.engine_id, str) or not _EVENT.fullmatch(self.engine_id):
			raise ValueError("engine_id must be a stable identifier")
		for name in ("action", "decision"):
			value = getattr(self, name)
			if not isinstance(value, str) or not _EVENT.fullmatch(value):
				raise ValueError(f"{name} must be a stable audit identifier")
		if (
			not isinstance(self.occurred_at, datetime)
			or self.occurred_at.tzinfo is None
			or self.occurred_at.utcoffset() is None
		):
			raise ValueError("occurred_at must be timezone-aware")


class SecurityAuditSink(Protocol):
	durable: bool

	def record(self, event: SecurityAuditEvent) -> None:
		...


class AuditUnavailableError(RuntimeError):
	"""The configured audit sink did not accept a required security record."""


class LoggingSecurityAuditSink:
	"""Emit payload-free security events to the configured structured log stream."""

	durable = False

	def __init__(self, logger: logging.Logger | None = None):
		self.logger = logger or configure_structured_logging(
			logger_name="pamha_core.security.audit",
		)

	def record(self, event: SecurityAuditEvent) -> None:
		if not isinstance(event, SecurityAuditEvent):
			raise TypeError("event must be a SecurityAuditEvent")
		self.logger.info(
			"security_audit",
			extra={
				"event": "security_audit",
				"event_id": event.event_id,
				"component": "authorization",
				"request_id": event.request_id,
				"tenant_id": event.tenant_id,
				"actor_ref": event.actor_ref,
				"engine_id": event.engine_id,
				"purpose": event.purpose,
				"action": event.action,
				"decision": event.decision,
				"occurred_at": event.occurred_at.astimezone(timezone.utc).isoformat(),
			},
		)


class PostgresSecurityAuditSink:
	"""Persist append-only tenant-scoped access and processing audit records."""

	durable = True

	def __init__(self, database: PostgresDatabase):
		if not callable(getattr(database, "connection_for_tenant", None)):
			raise TypeError("database must implement connection_for_tenant()")
		self.database = database

	def record(self, event: SecurityAuditEvent) -> None:
		if not isinstance(event, SecurityAuditEvent):
			raise TypeError("event must be a SecurityAuditEvent")
		with self.database.connection_for_tenant(event.tenant_id) as connection:
			connection.execute(
				"""
				INSERT INTO pamha.security_audit_events (
					event_id, tenant_id, request_id, actor_ref, subject_ref, engine_id,
					purpose, action, decision, occurred_at
				) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
				""",
				(
					event.event_id, event.tenant_id, event.request_id,
					event.actor_ref, event.subject_ref, event.engine_id, event.purpose,
					event.action, event.decision,
					event.occurred_at.astimezone(timezone.utc),
				),
			)


class CompositeSecurityAuditSink:
	"""Write each event to every configured sink; any failure fails closed."""

	def __init__(self, sinks: tuple[SecurityAuditSink, ...]):
		if not isinstance(sinks, tuple) or not sinks or any(
			not callable(getattr(sink, "record", None)) for sink in sinks
		):
			raise ValueError("sinks must be a non-empty tuple of audit sinks")
		self.sinks = sinks
		self.durable = any(getattr(sink, "durable", False) for sink in sinks)

	def record(self, event: SecurityAuditEvent) -> None:
		for sink in self.sinks:
			sink.record(event)


__all__ = [
	"AuditUnavailableError",
	"CompositeSecurityAuditSink",
	"LoggingSecurityAuditSink",
	"PostgresSecurityAuditSink",
	"SecurityAuditEvent",
	"SecurityAuditSink",
]
