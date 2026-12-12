from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from ...consent import ConsentVerificationUnavailable, verify_purpose_consent
from ...data.governance.retention import (
	DataRetentionPolicy,
	retention_expiry,
	validate_retention_policy,
)
from ...integration import TenantPrincipal, authorize_tenant
from ..intelligence.contracts import ConsentVerifier
from ..storage import RecommendationRepository

DATA_PURPOSE_WELLBEING_OUTCOMES = "pamha.recommendations.wellbeing_outcomes"
DATA_PURPOSE_USER_WELLBEING_GOALS = "pamha.recommendations.user_wellbeing_goals"
OUTCOME_WRITE_SCOPE = "recommendations:evaluation:outcomes:write"
OUTCOME_REPORT_READ_SCOPE = "recommendations:evaluation:outcomes:read"
OUTCOME_GOAL_WRITE_SCOPE = "recommendations:evaluation:goals:write"
OUTCOME_GOAL_READ_SCOPE = "recommendations:evaluation:goals:read"

_LOGGER = logging.getLogger(__name__)
_OPAQUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
_OUTCOME_RECORD = "recommendation_wellbeing_outcome"
_GOAL_RECORD = "user_wellbeing_goal"
_GOAL_CHECKIN_RECORD = "user_wellbeing_goal_checkin"
_RECOMMENDATION_RECORD = "recommendation"
_GOAL_UNITS = frozenset({
	"count", "days", "hours", "km", "miles", "minutes", "pages",
	"repetitions", "sessions", "steps", "cups",
})
_MAX_GOALS_PER_SUBJECT = 20
_MAX_CHECKINS_PER_GOAL = 100
_MAX_CHECKINS_PER_SUBJECT = 500
_MAX_GOAL_TARGET = 1_000_000


def _opaque(value: Any, name: str) -> str:
	if not isinstance(value, str) or not _OPAQUE.fullmatch(value):
		raise ValueError(f"{name} must be a non-empty opaque reference")
	return value


def _timestamp(value: Any, name: str) -> datetime:
	if isinstance(value, str):
		try:
			value = datetime.fromisoformat(value.replace("Z", "+00:00"))
		except ValueError as error:
			raise ValueError(f"{name} must be an ISO timezone-aware datetime") from error
	if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
		raise ValueError(f"{name} must be timezone-aware")
	return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class OutcomeMeasureDefinition:
	measure_id: str
	version: str
	minimum_score: float
	maximum_score: float
	higher_is_more_favourable: bool

	def __post_init__(self) -> None:
		for name in ("measure_id", "version"):
			if not isinstance(getattr(self, name), str) or not _CODE.fullmatch(getattr(self, name)):
				raise ValueError(f"{name} must be a short identifier code")
		for name, value in (
			("minimum_score", self.minimum_score),
			("maximum_score", self.maximum_score),
		):
			if (
				not isinstance(value, (int, float)) or isinstance(value, bool)
				or not math.isfinite(value)
			):
				raise ValueError(f"{name} must be a finite number")
		if self.minimum_score >= self.maximum_score:
			raise ValueError("minimum_score must be less than maximum_score")
		if not isinstance(self.higher_is_more_favourable, bool):
			raise ValueError("higher_is_more_favourable must be a boolean")


@dataclass(frozen=True)
class OutcomeStudyProtocol:
	protocol_ref: str
	protocol_version: str
	measure: OutcomeMeasureDefinition
	baseline_timepoint: str
	followup_timepoint: str
	arms: tuple[str, ...]
	design: str
	review_ref: str
	ethics_approval_ref: str
	intervention_arm: str | None = None
	comparator_arm: str | None = None
	closed: bool = False

	def __post_init__(self) -> None:
		_opaque(self.protocol_ref, "protocol_ref")
		if not isinstance(self.protocol_version, str) or not _CODE.fullmatch(self.protocol_version):
			raise ValueError("protocol_version must be a short identifier code")
		if not isinstance(self.measure, OutcomeMeasureDefinition):
			raise ValueError("measure must be an OutcomeMeasureDefinition")
		for name in ("baseline_timepoint", "followup_timepoint"):
			if not isinstance(getattr(self, name), str) or not _CODE.fullmatch(getattr(self, name)):
				raise ValueError(f"{name} must be a short identifier code")
		if self.baseline_timepoint == self.followup_timepoint:
			raise ValueError("baseline and follow-up timepoints must differ")
		if (
			not isinstance(self.arms, tuple) or not self.arms
			or any(not isinstance(arm, str) or not _CODE.fullmatch(arm) for arm in self.arms)
		):
			raise ValueError("arms must contain unique short identifier codes")
		if len(self.arms) != len(set(self.arms)):
			raise ValueError("arms must contain unique short identifier codes")
		_opaque(self.review_ref, "review_ref")
		_opaque(self.ethics_approval_ref, "ethics_approval_ref")
		if self.design == "single_arm":
			if len(self.arms) != 1 or self.intervention_arm is not None or self.comparator_arm is not None:
				raise ValueError("single_arm protocols require one arm and no comparison arms")
		elif self.design == "controlled":
			if (
				len(self.arms) != 2 or self.intervention_arm not in self.arms
				or self.comparator_arm not in self.arms
				or self.intervention_arm == self.comparator_arm
			):
				raise ValueError("controlled protocols require distinct intervention and comparator arms")
		else:
			raise ValueError("design must be single_arm or controlled")
		if not isinstance(self.closed, bool):
			raise ValueError("closed must be a boolean")


@dataclass(frozen=True)
class StudyAssignment:
	arm: str
	assignment_ref: str

	def __post_init__(self) -> None:
		if not isinstance(self.arm, str) or not _CODE.fullmatch(self.arm):
			raise ValueError("assignment arm must be a short identifier code")
		_opaque(self.assignment_ref, "assignment_ref")


class StudyAssignmentProvider(Protocol):
	def assignment_for(
		self, principal: TenantPrincipal, protocol: OutcomeStudyProtocol,
		subject_ref: str, episode_ref: str,
	) -> StudyAssignment: ...


class RecommendationOutcomeAnalytics:
	"""Consent-gated, instrument-agnostic outcome capture and descriptive study summaries."""

	def __init__(
		self,
		repository: RecommendationRepository,
		consent_verifier: ConsentVerifier,
		*,
		subject_fingerprint_key: bytes,
		protocols: tuple[OutcomeStudyProtocol, ...],
		assignment_provider: StudyAssignmentProvider | None = None,
		retention_days: int | None = None,
		retention_policy: DataRetentionPolicy | None = None,
		minimum_cohort_size: int = 5,
		maximum_records: int = 500,
	):
		if not isinstance(subject_fingerprint_key, bytes) or len(subject_fingerprint_key) < 32:
			raise ValueError("subject_fingerprint_key must contain at least 32 secret bytes")
		if not isinstance(protocols, tuple) or any(
			not isinstance(protocol, OutcomeStudyProtocol) for protocol in protocols
		):
			raise ValueError("protocols must contain OutcomeStudyProtocol values")
		if len({protocol.protocol_ref for protocol in protocols}) != len(protocols):
			raise ValueError("protocol references must be unique")
		if any(
			protocol.design == "controlled" and not protocol.closed
			for protocol in protocols
		) and assignment_provider is None:
			raise ValueError("Open controlled protocols require a trusted assignment provider")
		if assignment_provider is not None and not callable(
			getattr(assignment_provider, "assignment_for", None),
		):
			raise TypeError("assignment_provider must implement assignment_for()")
		if retention_days is not None and (
			not isinstance(retention_days, int) or isinstance(retention_days, bool)
			or retention_days < 1
		):
			raise ValueError("retention_days must be a positive integer")
		if (
			not isinstance(minimum_cohort_size, int) or isinstance(minimum_cohort_size, bool)
			or not 2 <= minimum_cohort_size <= 1000
		):
			raise ValueError("minimum_cohort_size must be between 2 and 1000")
		if (
			not isinstance(maximum_records, int) or isinstance(maximum_records, bool)
			or not 1 <= maximum_records <= 500
		):
			raise ValueError("maximum_records must be between 1 and 500")
		validate_retention_policy(retention_policy)
		self.repository = repository
		self.consent_verifier = consent_verifier
		self.subject_fingerprint_key = subject_fingerprint_key
		self.protocols = {protocol.protocol_ref: protocol for protocol in protocols}
		self.assignment_provider = assignment_provider
		self.retention_days = retention_days
		self.retention_policy = retention_policy
		self.minimum_cohort_size = minimum_cohort_size
		self.maximum_records = maximum_records

	def create_goal(
		self, principal: TenantPrincipal, payload: dict[str, Any],
	) -> dict[str, Any]:
		"""Create a short user-defined goal, without collecting journal text."""
		authorize_tenant(principal, principal.tenant_id, OUTCOME_GOAL_WRITE_SCOPE)
		allowed = {
			"goal_ref", "subject_ref", "consent_ref", "title", "target_value", "unit",
		}
		if not isinstance(payload, dict) or set(payload).difference(allowed):
			raise ValueError("Wellbeing goal contains unsupported fields")
		if not allowed.issubset(payload):
			raise ValueError("Wellbeing goal is missing required fields")

		goal_ref = _opaque(payload["goal_ref"], "goal_ref")
		subject_ref = _opaque(payload["subject_ref"], "subject_ref")
		consent_ref = _opaque(payload["consent_ref"], "consent_ref")
		title = payload["title"]
		if (
			not isinstance(title, str) or not title.strip() or len(title) > 120
			or any(unicodedata.category(character).startswith("C") for character in title)
		):
			raise ValueError("title must be a short plain-text goal label of at most 120 characters")
		title = title.strip()
		target = payload["target_value"]
		if (
			not isinstance(target, (int, float)) or isinstance(target, bool)
			or not math.isfinite(target) or not 0 < target <= _MAX_GOAL_TARGET
		):
			raise ValueError("target_value must be finite, positive, and at most 1000000")
		unit = payload["unit"]
		if not isinstance(unit, str) or unit not in _GOAL_UNITS:
			raise ValueError("unit must be a supported non-clinical progress unit")
		self._verify_goal_consent(principal.tenant_id, subject_ref, consent_ref)

		record_id = "goal:" + self._fingerprint(principal.tenant_id, subject_ref, goal_ref)
		data = {
			"goal_ref": goal_ref,
			"subject_ref": subject_ref,
			"consent_ref": consent_ref,
			"title": title,
			"target_value": target,
			"unit": unit,
			"self_reported": True,
			"created_at": datetime.now(timezone.utc).isoformat(),
		}
		existing = self.repository.get(
			principal.tenant_id, _GOAL_RECORD, record_id, owner_ref=subject_ref,
		)
		if existing is not None:
			if _goal_data(existing) != _goal_data(data):
				raise ValueError("Duplicate goal reference has a different payload")
			return {"goal_ref": goal_ref, "accepted": True, "duplicate": True}
		if len(self.repository.list(
			principal.tenant_id, _GOAL_RECORD, owner_ref=subject_ref,
			limit=_MAX_GOALS_PER_SUBJECT + 1,
		)) >= _MAX_GOALS_PER_SUBJECT:
			raise ValueError("Subject has reached the maximum of 20 active goals")
		try:
			self.repository.create(
				principal.tenant_id, _GOAL_RECORD, record_id, subject_ref, data,
				actor_ref=principal.subject,
				expires_at=retention_expiry(
					self.retention_policy, "recommendation_analytics",
					override_days=self.retention_days,
				),
			)
		except ValueError:
			existing = self.repository.get(
				principal.tenant_id, _GOAL_RECORD, record_id, owner_ref=subject_ref,
			)
			if existing is None or _goal_data(existing) != _goal_data(data):
				raise
			return {"goal_ref": goal_ref, "accepted": True, "duplicate": True}
		return {"goal_ref": goal_ref, "accepted": True, "duplicate": False}

	def record_goal_checkin(
		self, principal: TenantPrincipal, goal_ref: str,
		payload: dict[str, Any],
	) -> dict[str, Any]:
		"""Record a bounded numeric self-report for a user's own goal."""
		authorize_tenant(principal, principal.tenant_id, OUTCOME_GOAL_WRITE_SCOPE)
		allowed = {"checkin_ref", "subject_ref", "consent_ref", "value"}
		if not isinstance(payload, dict) or set(payload).difference(allowed):
			raise ValueError("Goal check-in contains unsupported fields")
		if not allowed.issubset(payload):
			raise ValueError("Goal check-in is missing required fields")

		goal_ref = _opaque(goal_ref, "goal_ref")
		checkin_ref = _opaque(payload["checkin_ref"], "checkin_ref")
		subject_ref = _opaque(payload["subject_ref"], "subject_ref")
		consent_ref = _opaque(payload["consent_ref"], "consent_ref")
		self._verify_goal_consent(principal.tenant_id, subject_ref, consent_ref)
		goal_id = "goal:" + self._fingerprint(principal.tenant_id, subject_ref, goal_ref)
		goal = self.repository.get(
			principal.tenant_id, _GOAL_RECORD, goal_id, owner_ref=subject_ref,
		)
		if goal is None or goal.get("goal_ref") != goal_ref:
			raise ValueError("Wellbeing goal not found for the authorized subject")
		if goal.get("consent_ref") != consent_ref:
			raise PermissionError("The goal's current wellbeing-outcomes consent is required")
		value = payload["value"]
		if (
			not isinstance(value, (int, float)) or isinstance(value, bool)
			or not math.isfinite(value) or not 0 <= value <= goal["target_value"]
		):
			raise ValueError("value must be finite and between zero and the goal target")

		record_id = "goal-checkin:" + self._fingerprint(
			principal.tenant_id, subject_ref, goal_ref, checkin_ref,
		)
		data = {
			"goal_ref": goal_ref,
			"checkin_ref": checkin_ref,
			"subject_ref": subject_ref,
			"consent_ref": consent_ref,
			"value": value,
			"self_reported": True,
			"recorded_at": datetime.now(timezone.utc).isoformat(),
		}
		existing = self.repository.get(
			principal.tenant_id, _GOAL_CHECKIN_RECORD, record_id, owner_ref=subject_ref,
		)
		if existing is not None:
			if _goal_checkin_data(existing) != _goal_checkin_data(data):
				raise ValueError("Duplicate goal check-in reference has a different payload")
			return {"checkin_ref": checkin_ref, "accepted": True, "duplicate": True}
		checkins = self.repository.list(
			principal.tenant_id, _GOAL_CHECKIN_RECORD,
			owner_ref=subject_ref, limit=_MAX_CHECKINS_PER_SUBJECT,
		)
		if len(checkins) >= _MAX_CHECKINS_PER_SUBJECT:
			raise ValueError("Subject has reached the maximum of 500 goal check-ins")
		if sum(item.get("goal_ref") == goal_ref for item in checkins) >= _MAX_CHECKINS_PER_GOAL:
			raise ValueError("Goal has reached the maximum of 100 check-ins")
		try:
			self.repository.create(
				principal.tenant_id, _GOAL_CHECKIN_RECORD, record_id, subject_ref, data,
				actor_ref=principal.subject,
				expires_at=retention_expiry(
					self.retention_policy, "recommendation_analytics",
					override_days=self.retention_days,
				),
			)
		except ValueError:
			existing = self.repository.get(
				principal.tenant_id, _GOAL_CHECKIN_RECORD, record_id,
				owner_ref=subject_ref,
			)
			if existing is None or _goal_checkin_data(existing) != _goal_checkin_data(data):
				raise
			return {"checkin_ref": checkin_ref, "accepted": True, "duplicate": True}
		return {"checkin_ref": checkin_ref, "accepted": True, "duplicate": False}

	def goal_progress(
		self, principal: TenantPrincipal, subject_ref: str, consent_ref: str,
	) -> dict[str, Any]:
		"""Return only this subject's current, descriptive self-reported goal progress."""
		authorize_tenant(principal, principal.tenant_id, OUTCOME_GOAL_READ_SCOPE)
		subject_ref = _opaque(subject_ref, "subject_ref")
		consent_ref = _opaque(consent_ref, "consent_ref")
		self._verify_goal_consent(principal.tenant_id, subject_ref, consent_ref)
		goals = self.repository.list(
			principal.tenant_id, _GOAL_RECORD, owner_ref=subject_ref,
			limit=_MAX_GOALS_PER_SUBJECT + 1,
		)
		if len(goals) > _MAX_GOALS_PER_SUBJECT:
			raise RuntimeError("Persisted wellbeing goals exceed the configured limit")
		checkins = self.repository.list(
			principal.tenant_id, _GOAL_CHECKIN_RECORD,
			owner_ref=subject_ref, limit=_MAX_CHECKINS_PER_SUBJECT,
		)
		by_goal: dict[str, list[dict[str, Any]]] = {}
		for checkin in checkins:
			if checkin.get("consent_ref") != consent_ref:
				continue
			by_goal.setdefault(checkin.get("goal_ref"), []).append(checkin)

		items = []
		for goal in goals:
			if goal.get("consent_ref") != consent_ref:
				continue
			goal_ref = goal.get("goal_ref")
			points = sorted(
				by_goal.get(goal_ref, []),
				key=lambda item: item.get("recorded_at", ""),
			)
			latest = points[-1] if points else None
			target = goal["target_value"]
			value = latest["value"] if latest is not None else None
			items.append({
				"goal_ref": goal_ref,
				"title": goal["title"],
				"target_value": target,
				"unit": goal["unit"],
				"self_reported": True,
				"created_at": goal["created_at"],
				"latest_value": value,
				"latest_checkin_at": latest["recorded_at"] if latest else None,
				"progress_fraction": value / target if value is not None else None,
				"check_in_count": len(points),
				"check_ins": [
					{
						"checkin_ref": point["checkin_ref"],
						"value": point["value"],
						"recorded_at": point["recorded_at"],
						"self_reported": True,
					}
					for point in points
				],
			})
		return {
			"self_reported": True,
			"interpretation": "Descriptive user-reported goal progress; it does not establish cause or clinical benefit.",
			"goals": items,
		}

	def _verify_goal_consent(
		self, tenant_id: str, subject_ref: str, consent_ref: str,
	) -> None:
		try:
			authorized = verify_purpose_consent(
				self.consent_verifier, tenant_id, subject_ref, consent_ref,
				DATA_PURPOSE_USER_WELLBEING_GOALS,
			)
		except ConsentVerificationUnavailable as error:
			_LOGGER.exception("User wellbeing-goal consent verification failed")
			raise RuntimeError("User wellbeing-goal consent status could not be verified") from error
		if not authorized:
			raise PermissionError("Current user-wellbeing-goals consent is required")

	def record_outcome(
		self, principal: TenantPrincipal, payload: dict[str, Any],
	) -> dict[str, Any]:
		authorize_tenant(principal, principal.tenant_id, OUTCOME_WRITE_SCOPE)
		allowed = {
			"assessment_ref", "subject_ref", "consent_ref", "protocol_ref",
			"episode_ref", "timepoint", "score", "measured_at", "recommendation_id",
		}
		required = allowed.difference({"recommendation_id"})
		if not isinstance(payload, dict) or set(payload).difference(allowed):
			raise ValueError("Outcome assessment contains unsupported fields")
		if not required.issubset(payload):
			raise ValueError("Outcome assessment is missing required fields")

		assessment_ref = _opaque(payload["assessment_ref"], "assessment_ref")
		subject_ref = _opaque(payload["subject_ref"], "subject_ref")
		consent_ref = _opaque(payload["consent_ref"], "consent_ref")
		protocol_ref = _opaque(payload["protocol_ref"], "protocol_ref")
		episode_ref = _opaque(payload["episode_ref"], "episode_ref")
		protocol = self.protocols.get(protocol_ref)
		if protocol is None:
			raise ValueError("Outcome protocol not found")
		if protocol.closed:
			raise ValueError("Outcome protocol is closed")
		timepoint = payload["timepoint"]
		if not isinstance(timepoint, str):
			raise ValueError("timepoint must be a configured identifier")
		if timepoint not in {protocol.baseline_timepoint, protocol.followup_timepoint}:
			raise ValueError("timepoint is not configured by the outcome protocol")
		score = payload["score"]
		if (
			not isinstance(score, (int, float)) or isinstance(score, bool)
			or not math.isfinite(score)
			or not protocol.measure.minimum_score <= score <= protocol.measure.maximum_score
		):
			raise ValueError("score must be finite and within the configured measure range")
		measured_at = _timestamp(payload["measured_at"], "measured_at")
		now = datetime.now(timezone.utc)
		if measured_at > now + timedelta(minutes=5):
			raise ValueError("measured_at cannot be in the future")
		if measured_at < now - timedelta(days=365):
			raise ValueError("measured_at is outside the accepted one-year ingestion window")

		try:
			consent = verify_purpose_consent(
				self.consent_verifier, principal.tenant_id, subject_ref,
				consent_ref, DATA_PURPOSE_WELLBEING_OUTCOMES,
			)
		except Exception as error:
			_LOGGER.exception("Wellbeing outcome consent verification failed")
			raise RuntimeError("Wellbeing outcome consent status could not be verified") from error
		if not consent:
			raise PermissionError("Current wellbeing-outcomes consent is required")

		recommendation_id = payload.get("recommendation_id")
		if recommendation_id is not None:
			recommendation_id = _opaque(recommendation_id, "recommendation_id")
			if self.repository.get(
				principal.tenant_id, _RECOMMENDATION_RECORD,
				recommendation_id, owner_ref=subject_ref,
			) is None:
				raise ValueError("Recommendation not found for the authorized subject")

		assignment = self._assignment(principal, protocol, subject_ref, episode_ref)
		episode_fingerprint = self._fingerprint(
			principal.tenant_id, subject_ref, protocol_ref, episode_ref,
		)
		record_id = "outcome:" + self._fingerprint(
			principal.tenant_id, subject_ref, protocol_ref,
			episode_ref, timepoint, protocol.measure.measure_id, protocol.measure.version,
		)
		data = {
			"assessment_ref": assessment_ref,
			"subject_ref": subject_ref,
			"consent_ref": consent_ref,
			"protocol_ref": protocol.protocol_ref,
			"protocol_version": protocol.protocol_version,
			"measure_id": protocol.measure.measure_id,
			"measure_version": protocol.measure.version,
			"episode_fingerprint": episode_fingerprint,
			"timepoint": timepoint,
			"study_arm": assignment.arm,
			"assignment_ref": assignment.assignment_ref,
			"score": score,
			"measured_at": measured_at.isoformat(),
			"recommendation_id": recommendation_id,
			"review_ref": protocol.review_ref,
			"ethics_approval_ref": protocol.ethics_approval_ref,
		}
		existing = self.repository.get(
			principal.tenant_id, _OUTCOME_RECORD, record_id, owner_ref=subject_ref,
		)
		if existing is not None:
			if _outcome_data(existing) != data:
				raise ValueError("Duplicate outcome timepoint has a different payload")
			return {"assessment_ref": assessment_ref, "accepted": True, "duplicate": True}
		try:
			self.repository.create(
				principal.tenant_id, _OUTCOME_RECORD, record_id, subject_ref, data,
				actor_ref=principal.subject,
				expires_at=retention_expiry(
					self.retention_policy, "recommendation_analytics",
					override_days=self.retention_days, created_at=now,
				),
			)
		except ValueError as error:
			existing = self.repository.get(
				principal.tenant_id, _OUTCOME_RECORD, record_id, owner_ref=subject_ref,
			)
			if existing is None or _outcome_data(existing) != data:
				raise error
			return {"assessment_ref": assessment_ref, "accepted": True, "duplicate": True}
		return {"assessment_ref": assessment_ref, "accepted": True, "duplicate": False}

	def report(
		self, principal: TenantPrincipal, protocol_ref: str,
	) -> dict[str, Any]:
		authorize_tenant(principal, principal.tenant_id, OUTCOME_REPORT_READ_SCOPE)
		protocol_ref = _opaque(protocol_ref, "protocol_ref")
		protocol = self.protocols.get(protocol_ref)
		if protocol is None:
			raise ValueError("Outcome protocol not found")
		if not protocol.closed:
			raise ValueError("Outcome summaries are available only after protocol closure")

		rows = self.repository.list(
			principal.tenant_id, _OUTCOME_RECORD, include_all_owners=True,
			limit=self.maximum_records,
		)
		if len(rows) == self.maximum_records:
			return self._suppressed_report(protocol, "record_limit_reached")
		by_episode: dict[str, dict[str, dict[str, Any]]] = {}
		for record in rows:
			if record.get("protocol_ref") != protocol.protocol_ref:
				continue
			owner_ref = record.get("subject_ref")
			consent_ref = record.get("consent_ref")
			if not isinstance(owner_ref, str) or not isinstance(consent_ref, str):
				raise RuntimeError("Persisted outcome record is missing consent provenance")
			try:
				authorized = verify_purpose_consent(
					self.consent_verifier, principal.tenant_id, owner_ref,
					consent_ref, DATA_PURPOSE_WELLBEING_OUTCOMES,
				)
			except Exception as error:
				_LOGGER.exception("Wellbeing outcome report consent verification failed")
				raise RuntimeError("Wellbeing outcome consent status could not be verified") from error
			if not authorized:
				continue
			if (
				record.get("measure_id") != protocol.measure.measure_id
				or record.get("measure_version") != protocol.measure.version
			):
				continue
			episode = record.get("episode_fingerprint")
			timepoint = record.get("timepoint")
			if (
				not isinstance(episode, str) or not isinstance(timepoint, str)
				or timepoint not in {
					protocol.baseline_timepoint, protocol.followup_timepoint,
				}
			):
				continue
			points = by_episode.setdefault(episode, {})
			if timepoint in points:
				raise RuntimeError("Outcome protocol contains duplicate timepoint records")
			points[timepoint] = record

		changes: dict[str, list[float]] = {arm: [] for arm in protocol.arms}
		for points in by_episode.values():
			baseline = points.get(protocol.baseline_timepoint)
			followup = points.get(protocol.followup_timepoint)
			if baseline is None or followup is None:
				continue
			if (
				baseline.get("study_arm") != followup.get("study_arm")
				or baseline.get("assignment_ref") != followup.get("assignment_ref")
			):
				raise RuntimeError("Outcome assignment changed within a participant episode")
			if _timestamp(followup.get("measured_at"), "follow-up measured_at") <= _timestamp(
				baseline.get("measured_at"), "baseline measured_at",
			):
				continue
			arm = baseline.get("study_arm")
			if arm not in changes:
				raise RuntimeError("Outcome record contains an unconfigured study arm")
			direction = 1 if protocol.measure.higher_is_more_favourable else -1
			changes[arm].append(
				direction * (float(followup["score"]) - float(baseline["score"])),
			)

		if any(len(values) < self.minimum_cohort_size for values in changes.values()):
			return self._suppressed_report(protocol, "cohort_below_minimum")
		by_arm = {
			arm: {
				"paired_participants": len(values),
				"mean_favourable_direction_change": sum(values) / len(values),
			}
			for arm, values in sorted(changes.items())
		}
		report: dict[str, Any] = {
			"protocol_ref": protocol.protocol_ref,
			"protocol_version": protocol.protocol_version,
			"measure_id": protocol.measure.measure_id,
			"measure_version": protocol.measure.version,
			"design": protocol.design,
			"timepoints": {
				"baseline": protocol.baseline_timepoint,
				"follow_up": protocol.followup_timepoint,
			},
			"score_direction": "positive_change_is_more_favourable_self_reported",
			"minimum_cohort_size": self.minimum_cohort_size,
			"suppressed": False,
			"by_arm": by_arm,
			"interpretation": (
				"Descriptive self-reported change; it does not establish that a recommendation caused benefit."
			),
			"statistical_inference": "not_performed",
		}
		if protocol.design == "controlled":
			if protocol.intervention_arm is None or protocol.comparator_arm is None:
				raise RuntimeError("Controlled outcome protocol is missing comparison arms")
			report["descriptive_between_arm_change_difference"] = (
				by_arm[protocol.intervention_arm]["mean_favourable_direction_change"]
				- by_arm[protocol.comparator_arm]["mean_favourable_direction_change"]
			)
		return report

	@staticmethod
	def _suppressed_report(
		protocol: OutcomeStudyProtocol, reason: str,
	) -> dict[str, Any]:
		return {
			"protocol_ref": protocol.protocol_ref,
			"protocol_version": protocol.protocol_version,
			"measure_id": protocol.measure.measure_id,
			"measure_version": protocol.measure.version,
			"suppressed": True,
			"reason": reason,
			"minimum_cohort_size": None,
			"by_arm": None,
		}

	def _assignment(
		self, principal: TenantPrincipal, protocol: OutcomeStudyProtocol,
		subject_ref: str, episode_ref: str,
	) -> StudyAssignment:
		if protocol.design == "single_arm":
			return StudyAssignment(protocol.arms[0], "assignment:single-arm")
		if self.assignment_provider is None:
			raise RuntimeError("A trusted assignment provider is required for controlled protocols")
		try:
			assignment = self.assignment_provider.assignment_for(
				principal, protocol, subject_ref, episode_ref,
			)
		except Exception as error:
			_LOGGER.exception("Outcome study assignment lookup failed")
			raise RuntimeError("Outcome study assignment is unavailable") from error
		if not isinstance(assignment, StudyAssignment) or assignment.arm not in protocol.arms:
			raise RuntimeError("Outcome study assignment provider returned an invalid assignment")
		return assignment

	def _fingerprint(self, *parts: str) -> str:
		return hmac.new(
			self.subject_fingerprint_key,
			json.dumps(parts, separators=(",", ":"), ensure_ascii=True).encode("utf-8"),
			hashlib.sha256,
		).hexdigest()


def _outcome_data(record: dict[str, Any]) -> dict[str, Any]:
	fields = (
		"assessment_ref", "subject_ref", "consent_ref", "protocol_ref",
		"protocol_version", "measure_id",
		"measure_version", "episode_fingerprint", "timepoint", "study_arm",
		"assignment_ref", "score", "measured_at", "recommendation_id",
		"review_ref", "ethics_approval_ref",
	)
	return {name: record.get(name) for name in fields}


def _goal_data(record: dict[str, Any]) -> dict[str, Any]:
	fields = (
		"goal_ref", "subject_ref", "consent_ref", "title",
		"target_value", "unit", "self_reported",
	)
	return {name: record.get(name) for name in fields}


def _goal_checkin_data(record: dict[str, Any]) -> dict[str, Any]:
	fields = (
		"goal_ref", "checkin_ref", "subject_ref", "consent_ref",
		"value", "self_reported",
	)
	return {name: record.get(name) for name in fields}


__all__ = [
	"DATA_PURPOSE_USER_WELLBEING_GOALS",
	"DATA_PURPOSE_WELLBEING_OUTCOMES",
	"OUTCOME_GOAL_READ_SCOPE",
	"OUTCOME_GOAL_WRITE_SCOPE",
	"OUTCOME_REPORT_READ_SCOPE",
	"OUTCOME_WRITE_SCOPE",
	"OutcomeMeasureDefinition",
	"OutcomeStudyProtocol",
	"RecommendationOutcomeAnalytics",
	"StudyAssignment",
	"StudyAssignmentProvider",
]
