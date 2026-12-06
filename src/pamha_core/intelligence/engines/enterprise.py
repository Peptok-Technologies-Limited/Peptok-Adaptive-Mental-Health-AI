from __future__ import annotations

import math
import random
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from ..api import EngineOperation, EngineUnavailableError
from ..contracts import (
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
)

ENTERPRISE_AGGREGATE_SCOPE = "enterprise:aggregate"
ENTERPRISE_PRIVILEGED_ROLE = "enterprise_analytics_privileged"
ENTERPRISE_PURPOSE = "enterprise_aggregate_insights"
ENTERPRISE_ENGINE_ID = "enterprise_intelligence"
ENTERPRISE_OPERATION_PATH = "/v1/engines/enterprise_intelligence/insights"
_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,63}$")
_OPAQUE_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_MAX_METRICS = 20


@dataclass(frozen=True)
class EnterpriseAggregateRequest:
	metric_codes: tuple[str, ...]

	def __post_init__(self) -> None:
		if (
			not isinstance(self.metric_codes, tuple)
			or not self.metric_codes
			or len(self.metric_codes) > _MAX_METRICS
			or any(not isinstance(code, str) or not _CODE.fullmatch(code) for code in self.metric_codes)
			or len(set(self.metric_codes)) != len(self.metric_codes)
		):
			raise ValueError("metric_codes must contain 1 to 20 unique identifier codes")


@dataclass(frozen=True)
class TenantAggregate:
	"""Provider response restricted to tenant-bound numeric aggregates."""

	tenant_id: str
	cohort_size: int
	metrics: Mapping[str, int | float]
	evidence_refs: tuple[str, ...] = ()

	def __post_init__(self) -> None:
		if not isinstance(self.tenant_id, str) or not _OPAQUE_REFERENCE.fullmatch(self.tenant_id):
			raise ValueError("tenant_id must be an opaque reference")
		if (
			not isinstance(self.cohort_size, int)
			or isinstance(self.cohort_size, bool)
			or self.cohort_size < 0
		):
			raise ValueError("cohort_size must be a non-negative integer")
		if not isinstance(self.metrics, Mapping) or any(
			not isinstance(code, str)
			or not _CODE.fullmatch(code)
			or isinstance(value, bool)
			or not isinstance(value, (int, float))
			or not math.isfinite(value)
			for code, value in self.metrics.items()
		):
			raise ValueError("metrics must contain only finite numeric aggregates")
		if not isinstance(self.evidence_refs, tuple) or any(
			not isinstance(reference, str) or not _OPAQUE_REFERENCE.fullmatch(reference)
			for reference in self.evidence_refs
		):
			raise ValueError("evidence_refs must contain opaque references")


class EnterpriseAggregateProvider(Protocol):
	privacy_protected: bool
	durable_budget: bool

	def aggregate(
		self, tenant_id: str, request: EnterpriseAggregateRequest, *, release_id: str,
	) -> TenantAggregate: ...


@dataclass(frozen=True)
class EnterpriseContribution:
	"""Transient tenant-scoped metric values fetched from a trusted host source."""

	tenant_id: str
	subject_ref: str
	metrics: Mapping[str, int | float]

	def __post_init__(self) -> None:
		if not isinstance(self.tenant_id, str) or not _OPAQUE_REFERENCE.fullmatch(self.tenant_id):
			raise ValueError("tenant_id must be an opaque reference")
		if not isinstance(self.subject_ref, str) or not _OPAQUE_REFERENCE.fullmatch(self.subject_ref):
			raise ValueError("subject_ref must be an opaque reference")
		if not isinstance(self.metrics, Mapping) or any(
			not isinstance(code, str)
			or not _CODE.fullmatch(code)
			or isinstance(value, bool)
			or not isinstance(value, (int, float))
			or not math.isfinite(value)
			for code, value in self.metrics.items()
		):
			raise ValueError("metrics must contain only finite numeric values")


class EnterpriseContributionSource(Protocol):
	def contributions_for_tenant(
		self, tenant_id: str, metric_codes: tuple[str, ...],
	) -> tuple[EnterpriseContribution, ...]: ...


class EnterprisePrivacyBudgetStore(Protocol):
	"""Atomic durable ledger for cumulative tenant epsilon reservations.

	Implementations must reject duplicate release IDs and atomically reject
	reservations that would exceed the tenant's configured lifetime budget.
	The first reservation fixes the tenant's maximum; later policy mismatches
	must fail rather than implicitly changing the cap. Backend failures must
	raise, never return an approval-shaped result.
	"""

	durable: bool

	def reserve(
		self,
		tenant_id: str,
		release_id: str,
		epsilon: float,
		maximum_epsilon: float,
	) -> bool: ...


class EnterprisePrivacyBudgetExhausted(RuntimeError):
	"""No privacy budget remains for this tenant's aggregate release."""


class EnterprisePrivacyBudgetUnavailable(RuntimeError):
	"""The durable privacy budget ledger could not verify a reservation."""


class PrivacyPreservingEnterpriseAggregateProvider:
	"""Release fixed-cohort mean metrics with Laplace noise and a durable budget.

	The source and budget ledger remain host-owned. The ledger must atomically
	reserve epsilon and reject duplicate release IDs. Subject references are
	never included in a release.
	"""

	def __init__(
		self,
		source: EnterpriseContributionSource,
		metric_ranges: Mapping[str, tuple[float, float]],
		*,
		budget_store: EnterprisePrivacyBudgetStore,
		epsilon_per_metric: float,
		maximum_epsilon_per_tenant: float,
		maximum_cohort_size: int = 100_000,
	) -> None:
		if not callable(getattr(source, "contributions_for_tenant", None)):
			raise TypeError("source must implement contributions_for_tenant")
		if (
			not callable(getattr(budget_store, "reserve", None))
			or getattr(budget_store, "durable", False) is not True
		):
			raise ValueError("A durable privacy budget store is required")
		if not isinstance(metric_ranges, Mapping) or not metric_ranges:
			raise ValueError("metric_ranges must define at least one approved metric")
		if (
			isinstance(maximum_cohort_size, bool)
			or not isinstance(maximum_cohort_size, int)
			or maximum_cohort_size < 1
		):
			raise ValueError("maximum_cohort_size must be positive")
		for name, value in (
			("epsilon_per_metric", epsilon_per_metric),
			("maximum_epsilon_per_tenant", maximum_epsilon_per_tenant),
		):
			if (
				isinstance(value, bool)
				or not isinstance(value, (int, float))
				or not math.isfinite(value)
				or value <= 0
			):
				raise ValueError(f"{name} must be a positive finite number")
		validated_ranges: dict[str, tuple[float, float]] = {}
		for code, bounds in metric_ranges.items():
			if not isinstance(code, str) or not _CODE.fullmatch(code):
				raise ValueError("metric_ranges keys must be metric identifier codes")
			if (
				not isinstance(bounds, tuple)
				or len(bounds) != 2
				or any(
					isinstance(bound, bool)
					or not isinstance(bound, (int, float))
					or not math.isfinite(bound)
					for bound in bounds
				)
				or bounds[0] >= bounds[1]
			):
				raise ValueError(f"{code} must have finite, increasing numeric bounds")
			validated_ranges[code] = (float(bounds[0]), float(bounds[1]))
		self.source = source
		self.budget_store = budget_store
		self.epsilon_per_metric = float(epsilon_per_metric)
		self.maximum_epsilon_per_tenant = float(maximum_epsilon_per_tenant)
		self.metric_ranges = validated_ranges
		self.maximum_cohort_size = maximum_cohort_size
		self.privacy_protected = True
		self.durable_budget = True

	def aggregate(
		self,
		tenant_id: str,
		request: EnterpriseAggregateRequest,
		*,
		release_id: str,
	) -> TenantAggregate:
		if not isinstance(tenant_id, str) or not _OPAQUE_REFERENCE.fullmatch(tenant_id):
			raise ValueError("tenant_id must be an opaque reference")
		if not isinstance(release_id, str) or not _OPAQUE_REFERENCE.fullmatch(release_id):
			raise ValueError("release_id must be an opaque reference")
		if not isinstance(request, EnterpriseAggregateRequest):
			raise TypeError("request must be an EnterpriseAggregateRequest")
		if not set(request.metric_codes).issubset(self.metric_ranges):
			raise ValueError("Request contains a metric that is not approved")
		contributions = self.source.contributions_for_tenant(
			tenant_id, request.metric_codes,
		)
		if (
			not isinstance(contributions, tuple)
			or len(contributions) > self.maximum_cohort_size
		):
			raise ValueError("Contribution source returned an invalid or oversized cohort")
		if any(not isinstance(item, EnterpriseContribution) for item in contributions):
			raise TypeError("Contribution source returned an invalid record")
		if any(item.tenant_id != tenant_id for item in contributions):
			raise ValueError("Contribution source returned a different tenant")
		subject_refs = [item.subject_ref for item in contributions]
		if len(subject_refs) != len(set(subject_refs)):
			raise ValueError("Contribution source returned duplicate subjects")
		metric_values: dict[str, list[float]] = {
			code: [] for code in request.metric_codes
		}
		for item in contributions:
			if set(item.metrics) != set(request.metric_codes):
				raise ValueError(
					"Every cohort member must contribute to every requested metric"
				)
			for code in request.metric_codes:
				value = item.metrics[code]
				minimum, maximum = self.metric_ranges[code]
				if not minimum <= value <= maximum:
					raise ValueError(f"{code} contribution is outside its approved bounds")
				metric_values[code].append(float(value))
		epsilon = self.epsilon_per_metric * len(request.metric_codes)
		if not math.isfinite(epsilon) or epsilon > self.maximum_epsilon_per_tenant:
			raise EnterprisePrivacyBudgetExhausted
		reserved = self.budget_store.reserve(
			tenant_id,
			release_id,
			epsilon,
			self.maximum_epsilon_per_tenant,
		)
		if type(reserved) is not bool:
			raise TypeError("Privacy budget store returned an invalid reservation result")
		if not reserved:
			raise EnterprisePrivacyBudgetExhausted

		aggregates = {}
		for code, values in metric_values.items():
			minimum, maximum = self.metric_ranges[code]
			scale = (maximum - minimum) / self.epsilon_per_metric
			if not math.isfinite(scale):
				raise ValueError("epsilon_per_metric is too small for a finite release")
			centered = random.SystemRandom().random() - 0.5
			noise = (
				-scale * math.copysign(1.0, centered)
				* math.log1p(-2 * abs(centered))
			)
			mean = (
				math.fsum(values) / len(values)
				if values else (minimum + maximum) / 2
			)
			aggregates[code] = round(min(maximum, max(minimum, mean + noise)), 2)
		return TenantAggregate(tenant_id, len(contributions), aggregates)


class EnterpriseEngine:
	"""Tenant-scoped aggregate access with privileged authorization and cohort suppression."""

	def __init__(
		self,
		provider: EnterpriseAggregateProvider | None,
	) -> None:
		self.provider = provider

	def aggregate(
		self, context: EngineRequestContext, request: EnterpriseAggregateRequest,
	) -> EngineResponse:
		if not isinstance(context, EngineRequestContext):
			raise TypeError("context must be an EngineRequestContext")
		if not isinstance(request, EnterpriseAggregateRequest):
			raise TypeError("request must be an EnterpriseAggregateRequest")
		if context.purpose != ENTERPRISE_PURPOSE:
			return self._withheld(context, "Enterprise aggregation requires its purpose-specific authorization.")
		if context.subject_ref is not None:
			return self._withheld(context, "Enterprise aggregation does not accept subject-level context.")
		if ENTERPRISE_PRIVILEGED_ROLE not in context.principal.roles:
			return self._withheld(context, "A privileged enterprise analytics role is required.")
		try:
			authorize_engine_context(context, ENTERPRISE_AGGREGATE_SCOPE)
		except PermissionError:
			return self._withheld(context, "Enterprise aggregate authorization was not satisfied.")
		if self.provider is None:
			return self._unavailable(context, "No enterprise aggregation provider is configured.")
		if (
			getattr(self.provider, "privacy_protected", False) is not True
			or getattr(self.provider, "durable_budget", False) is not True
		):
			return self._unavailable(
				context,
				"A differential-privacy provider with a durable release budget is required.",
			)
		try:
			aggregate = self.provider.aggregate(
				context.tenant_id, request, release_id=context.request_id,
			)
			if not isinstance(aggregate, TenantAggregate):
				raise TypeError("Provider returned an unsupported aggregate")
			if aggregate.tenant_id != context.tenant_id:
				raise ValueError("Provider returned data for a different tenant")
			if not set(aggregate.metrics).issubset(request.metric_codes):
				raise ValueError("Provider returned unrequested metrics")
		except EnterprisePrivacyBudgetExhausted:
			return self._withheld(context, "The tenant's privacy release budget is exhausted.")
		except (
			EngineUnavailableError,
			EnterprisePrivacyBudgetUnavailable,
			ConnectionError,
			OSError,
			TimeoutError,
			TypeError,
			ValueError,
		):
			return self._unavailable(context, "Tenant-scoped aggregate data could not be verified.")
		return EngineResponse(
			engine_id=ENTERPRISE_ENGINE_ID,
			request_id=context.request_id,
			status=EngineResponseStatus.COMPLETED,
			result={
				"metrics": dict(aggregate.metrics),
			},
			limitations=(
				"Metrics use Laplace noise under the configured cumulative tenant privacy budget.",
				"Exact cohort size and individual records are not returned; small or empty cohorts may produce uninformative estimates.",
			),
		)

	def operations(self) -> tuple[EngineOperation, ...]:
		def handle(
			context: EngineRequestContext, data: Mapping[str, Any],
		) -> EngineResponse:
			if ENTERPRISE_PRIVILEGED_ROLE not in context.principal.roles:
				raise PermissionError("A privileged enterprise analytics role is required")
			return self.aggregate(context, _enterprise_request(data))

		return (EngineOperation(
			path=ENTERPRISE_OPERATION_PATH,
			engine_id=ENTERPRISE_ENGINE_ID,
			required_scope=ENTERPRISE_AGGREGATE_SCOPE,
			purpose=ENTERPRISE_PURPOSE,
			handler=handle,
			subject_scoped=False,
			request_data_schema={
				"type": "object",
				"required": ["metric_codes"],
				"properties": {
					"metric_codes": {
						"type": "array",
						"minItems": 1,
						"maxItems": _MAX_METRICS,
						"uniqueItems": True,
						"items": {
							"type": "string",
							"pattern": "^[A-Za-z][A-Za-z0-9_.:-]{0,63}$",
						},
					},
				},
				"additionalProperties": False,
			},
		),)

	@staticmethod
	def _withheld(context: EngineRequestContext, reason: str) -> EngineResponse:
		return EngineResponse(
			ENTERPRISE_ENGINE_ID, context.request_id, EngineResponseStatus.WITHHELD, {},
			uncertainty=reason,
			limitations=("Aggregate data is withheld when release policy is not satisfied.",),
		)

	@staticmethod
	def _unavailable(context: EngineRequestContext, reason: str) -> EngineResponse:
		return EngineResponse(
			ENTERPRISE_ENGINE_ID, context.request_id, EngineResponseStatus.UNAVAILABLE, {},
			uncertainty=reason,
			limitations=("No individual records or unverified aggregate data are returned.",),
		)


def _enterprise_request(data: Mapping[str, Any]) -> EnterpriseAggregateRequest:
	if not isinstance(data, Mapping):
		raise TypeError("data must be an object")
	if set(data) != {"metric_codes"}:
		raise ValueError("Enterprise data must contain only metric_codes")
	metric_codes = data["metric_codes"]
	if not isinstance(metric_codes, list):
		raise TypeError("metric_codes must be an array")
	return EnterpriseAggregateRequest(tuple(metric_codes))
