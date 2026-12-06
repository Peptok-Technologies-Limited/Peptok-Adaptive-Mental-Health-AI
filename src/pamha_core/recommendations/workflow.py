from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from typing import Any, ClassVar

from ..integration import TenantPrincipal, authorize_tenant
from .models import Recommendation, RecommendationStatus
from .storage import RecommendationRepository
from .validation import RecommendationBundle, RecommendationValidationService


class ApprovalRole(str, Enum):
	EDITOR = "recommendation_editor"
	REVIEWER = "recommendation_reviewer"
	CLINICAL_REVIEWER = "clinical_reviewer"
	SAFETY_REVIEWER = "safety_reviewer"
	PUBLISHER = "recommendation_publisher"
	ADMIN = "recommendation_admin"


class ApprovalDecision(str, Enum):
	SUBMITTED = "submitted"
	APPROVED = "approved"
	ACTIVATED = "activated"
	CHANGES_REQUESTED = "changes_requested"
	SUSPENDED = "suspended"
	ARCHIVED = "archived"


@dataclass(frozen=True)
class ApprovalActor:
	reviewer_ref: str
	role: ApprovalRole

	def __post_init__(self) -> None:
		if not isinstance(self.reviewer_ref, str) or not self.reviewer_ref.strip():
			raise ValueError("reviewer_ref must be a non-empty pseudonymous reference")
		if not isinstance(self.role, ApprovalRole):
			raise ValueError("role must be a supported ApprovalRole")


@dataclass(frozen=True)
class ApprovalEvent:
	event_id: str
	recommendation_id: str
	from_status: RecommendationStatus
	to_status: RecommendationStatus
	decision: ApprovalDecision
	reviewer_ref: str
	reviewer_role: ApprovalRole
	occurred_at: datetime
	reason: str
	change_refs: tuple[str, ...] = ()

	def __post_init__(self) -> None:
		for field_name in ("event_id", "recommendation_id", "reviewer_ref", "reason"):
			value = getattr(self, field_name)
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{field_name} must be a non-empty string")
		if not isinstance(self.from_status, RecommendationStatus) or not isinstance(
			self.to_status, RecommendationStatus
		):
			raise ValueError("from_status and to_status must be supported recommendation statuses")
		if not isinstance(self.decision, ApprovalDecision):
			raise ValueError("decision must be a supported ApprovalDecision")
		if not isinstance(self.reviewer_role, ApprovalRole):
			raise ValueError("reviewer_role must be a supported ApprovalRole")
		if not isinstance(self.occurred_at, datetime) or self.occurred_at.tzinfo is None or self.occurred_at.utcoffset() is None:
			raise ValueError("occurred_at must include a timezone")
		if not isinstance(self.change_refs, tuple) or any(
			not isinstance(value, str) or not value.strip() for value in self.change_refs
		):
			raise ValueError("change_refs must contain non-empty references")
		if len(self.change_refs) != len(set(self.change_refs)):
			raise ValueError("change_refs must not contain duplicates")

	def to_dict(self) -> dict[str, object]:
		return {
			"event_id": self.event_id,
			"recommendation_id": self.recommendation_id,
			"from_status": self.from_status.value,
			"to_status": self.to_status.value,
			"decision": self.decision.value,
			"reviewer_ref": self.reviewer_ref,
			"reviewer_role": self.reviewer_role.value,
			"occurred_at": self.occurred_at.isoformat().replace("+00:00", "Z"),
			"reason": self.reason,
			"change_refs": list(self.change_refs),
		}


class RecommendationApprovalWorkflow:
	"""In-memory approval state machine; persist exported events in deployment storage."""

	_ALLOWED_TRANSITIONS: ClassVar[dict[RecommendationStatus, set[RecommendationStatus]]] = {
		RecommendationStatus.DRAFT: {RecommendationStatus.PENDING_REVIEW, RecommendationStatus.ARCHIVED},
		RecommendationStatus.PENDING_REVIEW: {
			RecommendationStatus.APPROVED, RecommendationStatus.DRAFT, RecommendationStatus.ARCHIVED,
		},
		RecommendationStatus.APPROVED: {
			RecommendationStatus.ACTIVE, RecommendationStatus.SUSPENDED, RecommendationStatus.ARCHIVED,
		},
		RecommendationStatus.ACTIVE: {RecommendationStatus.SUSPENDED, RecommendationStatus.ARCHIVED},
		RecommendationStatus.SUSPENDED: {RecommendationStatus.APPROVED, RecommendationStatus.ARCHIVED},
		RecommendationStatus.ARCHIVED: set(),
	}

	def __init__(self, validator: RecommendationValidationService) -> None:
		self._validator = validator
		self._bundles: dict[str, RecommendationBundle] = {}
		self._events: list[ApprovalEvent] = []

	@property
	def events(self) -> tuple[ApprovalEvent, ...]:
		return tuple(self._events)

	def get(self, recommendation_id: str) -> RecommendationBundle:
		if not isinstance(recommendation_id, str) or not recommendation_id.strip():
			raise ValueError("recommendation_id must be a non-empty string")
		try:
			return self._bundles[recommendation_id]
		except KeyError as error:
			raise ValueError(f"Unknown recommendation_id: {recommendation_id}") from error

	def register(self, bundle: RecommendationBundle) -> None:
		if not isinstance(bundle, RecommendationBundle):
			raise ValueError("bundle must be a RecommendationBundle")
		if not isinstance(bundle.recommendation, Recommendation):
			raise ValueError("bundle.recommendation must be a Recommendation")
		recommendation_id = bundle.recommendation.recommendation_id
		if recommendation_id in self._bundles:
			raise ValueError(f"Duplicate recommendation_id: {recommendation_id}")
		if bundle.recommendation.status is not RecommendationStatus.DRAFT:
			raise ValueError("New recommendations must start in draft")
		self._validator.validate(bundle)
		self._bundles[recommendation_id] = bundle

	def submit_for_review(
		self, recommendation_id: str, actor: ApprovalActor, occurred_at: datetime,
		*, reason: str, change_refs: tuple[str, ...] = (),
	) -> RecommendationBundle:
		self._require_actor(actor)
		if actor.role not in {ApprovalRole.EDITOR, ApprovalRole.ADMIN}:
			raise PermissionError("Only an editor or administrator may submit a recommendation for review")
		return self._transition(
			recommendation_id, actor, occurred_at, RecommendationStatus.PENDING_REVIEW,
			ApprovalDecision.SUBMITTED, reason, change_refs,
		)

	def approve(
		self, recommendation_id: str, actor: ApprovalActor, occurred_at: datetime,
		*, reason: str, change_refs: tuple[str, ...] = (),
	) -> RecommendationBundle:
		self._require_actor(actor)
		if actor.role not in {
			ApprovalRole.REVIEWER, ApprovalRole.CLINICAL_REVIEWER,
			ApprovalRole.SAFETY_REVIEWER, ApprovalRole.ADMIN,
		}:
			raise PermissionError("Actor is not authorized to approve recommendations")
		bundle = self.get(recommendation_id)
		if bundle.recommendation.status not in {RecommendationStatus.PENDING_REVIEW, RecommendationStatus.SUSPENDED}:
			raise ValueError("Only pending or suspended recommendations can be approved")
		self._validator.validate(
			bundle, existing_recommendation_ids=(),
			require_approval_ready=True,
		)
		safety = bundle.safety_metadata or bundle.recommendation.safety_metadata
		if safety is not None and safety.professional_review_required and actor.role not in {
			ApprovalRole.CLINICAL_REVIEWER, ApprovalRole.SAFETY_REVIEWER, ApprovalRole.ADMIN,
		}:
			raise PermissionError("Clinical or safety reviewer approval is required")
		return self._transition(
			recommendation_id, actor, occurred_at, RecommendationStatus.APPROVED,
			ApprovalDecision.APPROVED, reason, change_refs,
		)

	def activate(
		self, recommendation_id: str, actor: ApprovalActor, occurred_at: datetime,
		*, reason: str, change_refs: tuple[str, ...] = (),
	) -> RecommendationBundle:
		self._require_actor(actor)
		if actor.role not in {ApprovalRole.PUBLISHER, ApprovalRole.ADMIN}:
			raise PermissionError("Only a publisher or administrator may activate recommendations")
		bundle = self.get(recommendation_id)
		if bundle.recommendation.status is not RecommendationStatus.APPROVED:
			raise ValueError("Only approved recommendations can be activated")
		self._validator.validate(bundle, require_approval_ready=True)
		safety = bundle.safety_metadata or bundle.recommendation.safety_metadata
		if safety is not None and safety.safety_level.value == "restricted":
			raise ValueError("Restricted recommendations cannot be activated")
		return self._transition(
			recommendation_id, actor, occurred_at, RecommendationStatus.ACTIVE,
			ApprovalDecision.ACTIVATED, reason, change_refs,
		)

	def request_changes(
		self, recommendation_id: str, actor: ApprovalActor, occurred_at: datetime,
		*, reason: str, change_refs: tuple[str, ...],
	) -> RecommendationBundle:
		self._require_actor(actor)
		if actor.role not in {
			ApprovalRole.REVIEWER, ApprovalRole.CLINICAL_REVIEWER,
			ApprovalRole.SAFETY_REVIEWER, ApprovalRole.ADMIN,
		}:
			raise PermissionError("Only an authorized reviewer may request changes")
		if not change_refs:
			raise ValueError("change_refs are required when requesting changes")
		return self._transition(
			recommendation_id, actor, occurred_at, RecommendationStatus.DRAFT,
			ApprovalDecision.CHANGES_REQUESTED, reason, change_refs,
		)

	def suspend(
		self, recommendation_id: str, actor: ApprovalActor, occurred_at: datetime,
		*, reason: str, change_refs: tuple[str, ...] = (),
	) -> RecommendationBundle:
		self._require_actor(actor)
		if actor.role not in {ApprovalRole.SAFETY_REVIEWER, ApprovalRole.ADMIN}:
			raise PermissionError("Only a Safety reviewer or administrator may suspend a recommendation")
		return self._transition(
			recommendation_id, actor, occurred_at, RecommendationStatus.SUSPENDED,
			ApprovalDecision.SUSPENDED, reason, change_refs,
		)

	def archive(
		self, recommendation_id: str, actor: ApprovalActor, occurred_at: datetime,
		*, reason: str, change_refs: tuple[str, ...] = (),
	) -> RecommendationBundle:
		self._require_actor(actor)
		if actor.role is not ApprovalRole.ADMIN:
			raise PermissionError("Only an administrator may archive recommendations")
		return self._transition(
			recommendation_id, actor, occurred_at, RecommendationStatus.ARCHIVED,
			ApprovalDecision.ARCHIVED, reason, change_refs,
		)

	def export_events_json(self) -> str:
		return json.dumps(
			[event.to_dict() for event in self._events],
			sort_keys=True,
			separators=(",", ":"),
		)

	@staticmethod
	def _require_actor(actor: ApprovalActor) -> None:
		if not isinstance(actor, ApprovalActor):
			raise ValueError("actor must be an ApprovalActor")

	def _transition(
		self,
		recommendation_id: str,
		actor: ApprovalActor,
		occurred_at: datetime,
		target: RecommendationStatus,
		decision: ApprovalDecision,
		reason: str,
		change_refs: tuple[str, ...],
	) -> RecommendationBundle:
		if not isinstance(occurred_at, datetime) or occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
			raise ValueError("occurred_at must include a timezone")
		if not isinstance(reason, str) or not reason.strip():
			raise ValueError("reason is required for every lifecycle transition")
		if not isinstance(change_refs, tuple) or any(
			not isinstance(value, str) or not value.strip() for value in change_refs
		):
			raise ValueError("change_refs must be a tuple of non-empty references")
		bundle = self.get(recommendation_id)
		current = bundle.recommendation.status
		if target not in self._ALLOWED_TRANSITIONS[current]:
			raise ValueError(f"Transition {current.value} -> {target.value} is not allowed")
		updated_recommendation = replace(bundle.recommendation, status=target, updated_at=occurred_at)
		updated_bundle = replace(bundle, recommendation=updated_recommendation)
		self._validator.validate(updated_bundle)
		event = ApprovalEvent(
			event_id=str(uuid.uuid4()),
			recommendation_id=recommendation_id,
			from_status=current,
			to_status=target,
			decision=decision,
			reviewer_ref=actor.reviewer_ref,
			reviewer_role=actor.role,
			occurred_at=occurred_at,
			reason=reason,
			change_refs=change_refs,
		)
		self._events.append(event)
		self._bundles[recommendation_id] = updated_bundle
		return updated_bundle


class DurableRecommendationApprovalService:
	"""Tenant-scoped approval authority backed by a versioned recommendation repository."""

	_RECORD_TYPE = "recommendation_approval_workflow"
	_SCOPES: ClassVar[dict[str, str]] = {
		"register": "recommendations:approval:register",
		"submit": "recommendations:approval:submit",
		"approve": "recommendations:approval:approve",
		"activate": "recommendations:approval:activate",
		"suspend": "recommendations:approval:suspend",
		"archive": "recommendations:approval:archive",
		"read": "recommendations:approval:read",
	}

	def __init__(
		self, repository: RecommendationRepository,
		validator: RecommendationValidationService,
	) -> None:
		self._repository = repository
		self._validator = validator

	def register(
		self, principal: TenantPrincipal, bundle: RecommendationBundle,
	) -> dict[str, Any]:
		self._authorize(principal, "register", {ApprovalRole.EDITOR, ApprovalRole.ADMIN})
		if not isinstance(bundle, RecommendationBundle):
			raise TypeError("bundle must be a RecommendationBundle")
		if bundle.recommendation.status is not RecommendationStatus.DRAFT:
			raise ValueError("New recommendations must start in draft")
		self._validator.validate(bundle)
		return self._repository.create(
			principal.tenant_id, self._RECORD_TYPE,
			bundle.recommendation.recommendation_id, None,
			{"bundle": bundle.to_dict(), "events": []},
			actor_ref=principal.subject, retain_history=True,
		)

	def get(
		self, principal: TenantPrincipal, recommendation_id: str,
	) -> dict[str, Any]:
		self._authorize(principal, "read", {ApprovalRole.EDITOR, ApprovalRole.REVIEWER,
			ApprovalRole.CLINICAL_REVIEWER, ApprovalRole.SAFETY_REVIEWER,
			ApprovalRole.PUBLISHER, ApprovalRole.ADMIN})
		record = self._repository.get(
			principal.tenant_id, self._RECORD_TYPE, recommendation_id,
		)
		if record is None:
			raise ValueError("Approval workflow not found")
		return record

	def submit_for_review(
		self, principal: TenantPrincipal, recommendation_id: str, *,
		reason: str, change_refs: tuple[str, ...] = (),
	) -> dict[str, Any]:
		role = self._authorize(principal, "submit", {ApprovalRole.EDITOR, ApprovalRole.ADMIN})
		return self._transition(
			principal, role, recommendation_id, RecommendationStatus.PENDING_REVIEW,
			ApprovalDecision.SUBMITTED, reason, change_refs,
		)

	def approve(
		self, principal: TenantPrincipal, recommendation_id: str, *,
		reason: str, change_refs: tuple[str, ...] = (),
	) -> dict[str, Any]:
		role = self._authorize(principal, "approve", {
			ApprovalRole.REVIEWER, ApprovalRole.CLINICAL_REVIEWER,
			ApprovalRole.SAFETY_REVIEWER, ApprovalRole.ADMIN,
		})
		record, bundle = self._load(principal.tenant_id, recommendation_id)
		if bundle.recommendation.status not in {
			RecommendationStatus.PENDING_REVIEW, RecommendationStatus.SUSPENDED,
		}:
			raise ValueError("Only pending or suspended recommendations can be approved")
		latest_submission = next(
			(
				event for event in reversed(record["events"])
				if isinstance(event, dict) and event.get("decision") == ApprovalDecision.SUBMITTED.value
			),
			None,
		)
		if latest_submission is None or latest_submission.get("reviewer_ref") == principal.subject:
			raise PermissionError("Recommendation approval requires a reviewer other than its submitter")
		self._validator.validate(bundle, require_approval_ready=True)
		safety = bundle.safety_metadata or bundle.recommendation.safety_metadata
		if safety is not None and safety.professional_review_required and role not in {
			ApprovalRole.CLINICAL_REVIEWER, ApprovalRole.SAFETY_REVIEWER, ApprovalRole.ADMIN,
		}:
			raise PermissionError("Clinical or safety reviewer approval is required")
		return self._save_transition(
			principal, record, bundle, role, RecommendationStatus.APPROVED,
			ApprovalDecision.APPROVED, reason, change_refs,
		)

	def activate(
		self, principal: TenantPrincipal, recommendation_id: str, *,
		reason: str, change_refs: tuple[str, ...] = (),
	) -> dict[str, Any]:
		role = self._authorize(principal, "activate", {ApprovalRole.PUBLISHER, ApprovalRole.ADMIN})
		record, bundle = self._load(principal.tenant_id, recommendation_id)
		if bundle.recommendation.status is not RecommendationStatus.APPROVED:
			raise ValueError("Only approved recommendations can be activated")
		self._validator.validate(bundle, require_approval_ready=True)
		safety = bundle.safety_metadata or bundle.recommendation.safety_metadata
		if safety is not None and safety.safety_level.value == "restricted":
			raise ValueError("Restricted recommendations cannot be activated")
		return self._save_transition(
			principal, record, bundle, role, RecommendationStatus.ACTIVE,
			ApprovalDecision.ACTIVATED, reason, change_refs,
		)

	def suspend(
		self, principal: TenantPrincipal, recommendation_id: str, *,
		reason: str, change_refs: tuple[str, ...] = (),
	) -> dict[str, Any]:
		role = self._authorize(principal, "suspend", {ApprovalRole.SAFETY_REVIEWER, ApprovalRole.ADMIN})
		return self._transition(
			principal, role, recommendation_id, RecommendationStatus.SUSPENDED,
			ApprovalDecision.SUSPENDED, reason, change_refs,
		)

	def archive(
		self, principal: TenantPrincipal, recommendation_id: str, *,
		reason: str, change_refs: tuple[str, ...] = (),
	) -> dict[str, Any]:
		role = self._authorize(principal, "archive", {ApprovalRole.ADMIN})
		return self._transition(
			principal, role, recommendation_id, RecommendationStatus.ARCHIVED,
			ApprovalDecision.ARCHIVED, reason, change_refs,
		)

	def request_changes(
		self, principal: TenantPrincipal, recommendation_id: str, *,
		reason: str, change_refs: tuple[str, ...],
	) -> dict[str, Any]:
		role = self._authorize(principal, "approve", {
			ApprovalRole.REVIEWER, ApprovalRole.CLINICAL_REVIEWER,
			ApprovalRole.SAFETY_REVIEWER, ApprovalRole.ADMIN,
		})
		if not change_refs:
			raise ValueError("change_refs are required when requesting changes")
		return self._transition(
			principal, role, recommendation_id, RecommendationStatus.DRAFT,
			ApprovalDecision.CHANGES_REQUESTED, reason, change_refs,
		)

	def _transition(
		self, principal: TenantPrincipal, role: ApprovalRole,
		recommendation_id: str, target: RecommendationStatus,
		decision: ApprovalDecision, reason: str, change_refs: tuple[str, ...],
	) -> dict[str, Any]:
		record, bundle = self._load(principal.tenant_id, recommendation_id)
		return self._save_transition(
			principal, record, bundle, role, target, decision, reason, change_refs,
		)

	def _save_transition(
		self, principal: TenantPrincipal, record: dict[str, Any],
		bundle: RecommendationBundle, role: ApprovalRole,
		target: RecommendationStatus, decision: ApprovalDecision,
		reason: str, change_refs: tuple[str, ...],
	) -> dict[str, Any]:
		if not isinstance(reason, str) or not reason.strip():
			raise ValueError("reason is required for every lifecycle transition")
		if not isinstance(change_refs, tuple) or any(
			not isinstance(value, str) or not value.strip() for value in change_refs
		):
			raise ValueError("change_refs must be a tuple of non-empty references")
		if len(change_refs) != len(set(change_refs)):
			raise ValueError("change_refs must not contain duplicates")
		current = bundle.recommendation.status
		if target not in RecommendationApprovalWorkflow._ALLOWED_TRANSITIONS[current]:
			raise ValueError(f"Transition {current.value} -> {target.value} is not allowed")
		now = datetime.now(timezone.utc)
		updated_bundle = replace(
			bundle,
			recommendation=replace(bundle.recommendation, status=target, updated_at=now),
		)
		self._validator.validate(updated_bundle)
		event = ApprovalEvent(
			event_id=str(uuid.uuid4()),
			recommendation_id=bundle.recommendation.recommendation_id,
			from_status=current, to_status=target, decision=decision,
			reviewer_ref=principal.subject, reviewer_role=role,
			occurred_at=now, reason=reason, change_refs=change_refs,
		)
		data = {
			"bundle": updated_bundle.to_dict(),
			"events": [*record["events"], event.to_dict()],
		}
		return self._repository.update(
			principal.tenant_id, self._RECORD_TYPE,
			bundle.recommendation.recommendation_id, data,
			expected_version=record["record_version"], actor_ref=principal.subject,
			retain_history=True,
		)

	def _load(
		self, tenant_id: str, recommendation_id: str,
	) -> tuple[dict[str, Any], RecommendationBundle]:
		record = self._repository.get(tenant_id, self._RECORD_TYPE, recommendation_id)
		if record is None:
			raise ValueError("Approval workflow not found")
		bundle = RecommendationBundle.from_dict(record["bundle"])
		if not isinstance(record.get("events"), list):
			raise RuntimeError("Approval workflow event history is invalid")
		return record, bundle

	@classmethod
	def _authorize(
		cls, principal: TenantPrincipal, action: str,
		roles: set[ApprovalRole],
	) -> ApprovalRole:
		if not isinstance(principal, TenantPrincipal):
			raise TypeError("principal must be a trusted TenantPrincipal")
		authorize_tenant(principal, principal.tenant_id, cls._SCOPES[action])
		matching = [
			role for role in ApprovalRole
			if role in roles and role.value in principal.roles
		]
		if not matching:
			raise PermissionError("Authenticated recommendation approval role is required")
		return ApprovalRole.ADMIN if ApprovalRole.ADMIN in matching else matching[0]
