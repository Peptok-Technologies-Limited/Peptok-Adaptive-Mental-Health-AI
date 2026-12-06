from __future__ import annotations

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.api import EngineUnavailableError
from pamha_core.intelligence.contracts import EngineRequestContext, EngineResponseStatus
from pamha_core.intelligence.engines.enterprise import (
	ENTERPRISE_AGGREGATE_SCOPE,
	ENTERPRISE_ENGINE_ID,
	ENTERPRISE_OPERATION_PATH,
	ENTERPRISE_PRIVILEGED_ROLE,
	ENTERPRISE_PURPOSE,
	EnterpriseAggregateRequest,
	EnterpriseContribution,
	EnterpriseEngine,
	EnterprisePrivacyBudgetUnavailable,
	PrivacyPreservingEnterpriseAggregateProvider,
	TenantAggregate,
)


class AggregateProvider:
	privacy_protected = True
	durable_budget = True

	def __init__(self, result=None, error=None):
		self.result = result or TenantAggregate("tenant-a", 25, {"engagement_rate": 0.6})
		self.error = error
		self.calls = []

	def aggregate(self, tenant_id, request, *, release_id):
		self.calls.append((tenant_id, request))
		if self.error:
			raise self.error
		return self.result


class BudgetStore:
	durable = True

	def __init__(self, allowed=True):
		self.allowed = allowed
		self.reservations = []

	def reserve(self, tenant_id, release_id, epsilon, maximum_epsilon):
		self.reservations.append(
			(tenant_id, release_id, epsilon, maximum_epsilon),
		)
		return self.allowed


def _privacy_provider(contributions, *, budget_store=None, **options):
	return PrivacyPreservingEnterpriseAggregateProvider(
		ContributionSource(contributions),
		{
			"engagement_rate": (0.0, 1.0),
			"wellbeing_average": (1.0, 5.0),
		},
		budget_store=budget_store or BudgetStore(),
		epsilon_per_metric=0.5,
		maximum_epsilon_per_tenant=5.0,
		**options,
	)


def _context(
	*, purpose=ENTERPRISE_PURPOSE, roles=None, scopes=None, subject_ref=None, consent_ref=None,
):
	return EngineRequestContext(
		TenantPrincipal(
			"tenant-a", "analyst-1",
			frozenset(scopes or {ENTERPRISE_AGGREGATE_SCOPE}),
			frozenset(roles or {ENTERPRISE_PRIVILEGED_ROLE}),
		),
		"request-1", purpose,
		subject_ref=subject_ref, consent_ref=consent_ref,
	)


def _request():
	return EnterpriseAggregateRequest(("engagement_rate",))


def test_enterprise_returns_only_tenant_scoped_aggregate_metrics():
	provider = AggregateProvider()

	response = EnterpriseEngine(provider).aggregate(
		_context(), _request(),
	)

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.result == {"metrics": {"engagement_rate": 0.6}}
	assert response.evidence_refs == ()
	assert provider.calls == [("tenant-a", _request())]
	assert "analyst-1" not in repr(response.result)


def test_enterprise_fails_closed_when_durable_budget_is_unavailable():
	response = EnterpriseEngine(
		AggregateProvider(error=EnterprisePrivacyBudgetUnavailable()),
	).aggregate(_context(), _request())

	assert response.status is EngineResponseStatus.UNAVAILABLE
	assert response.result == {}


@pytest.mark.parametrize(
	("context",),
	[
		(_context(roles={"member"}),),
		(_context(scopes={"enterprise:read"}),),
		(_context(subject_ref="subject-1", consent_ref="consent-1"),),
	],
)
def test_enterprise_privilege_scope_and_aggregate_only_boundaries(context):
	provider = AggregateProvider()

	response = EnterpriseEngine(provider).aggregate(context, _request())

	assert response.status is EngineResponseStatus.WITHHELD
	assert response.result == {}
	assert response.evidence_refs == ()
	assert provider.calls == []


def test_enterprise_rejects_wrong_purpose_before_provider_access():
	provider = AggregateProvider()

	response = EnterpriseEngine(provider).aggregate(
		_context(purpose="individual_monitoring"), _request(),
	)

	assert response.status is EngineResponseStatus.WITHHELD
	assert response.result == {}
	assert provider.calls == []


def test_enterprise_never_returns_cohort_size_and_handles_unavailable_providers():
	small = EnterpriseEngine(
		AggregateProvider(TenantAggregate("tenant-a", 9, {"engagement_rate": 0.2})),
	).aggregate(_context(), _request())
	outage = EnterpriseEngine(AggregateProvider(error=EngineUnavailableError())).aggregate(
		_context(), _request(),
	)
	no_provider = EnterpriseEngine(None).aggregate(_context(), _request())

	assert small.status is EngineResponseStatus.COMPLETED
	assert small.result == {"metrics": {"engagement_rate": 0.2}}
	assert "cohort_size" not in small.result
	assert all(response.status is EngineResponseStatus.UNAVAILABLE for response in (
		outage, no_provider,
	))
	assert outage.result == no_provider.result == {}


def test_enterprise_rejects_cross_tenant_or_unrequested_provider_output():
	cross_tenant = EnterpriseEngine(
		AggregateProvider(TenantAggregate("tenant-b", 25, {"engagement_rate": 0.5})),
	).aggregate(_context(), _request())
	unrequested = EnterpriseEngine(
		AggregateProvider(TenantAggregate("tenant-a", 25, {"other_metric": 1})),
	).aggregate(_context(), _request())

	assert cross_tenant.status is unrequested.status is EngineResponseStatus.UNAVAILABLE
	assert cross_tenant.result == unrequested.result == {}
	with pytest.raises(ValueError, match="numeric aggregates"):
		TenantAggregate("tenant-a", 25, {"individual_record": "member-1"})


def test_enterprise_requires_privacy_provider_and_withholds_on_budget_exhaustion():
	class UnprotectedProvider:
		called = False

		def aggregate(self, *_args, **_kwargs):
			self.called = True
			return TenantAggregate("tenant-a", 25, {"engagement_rate": 0.6})

	unprotected = UnprotectedProvider()
	unavailable = EnterpriseEngine(unprotected).aggregate(_context(), _request())
	assert unavailable.status is EngineResponseStatus.UNAVAILABLE
	assert not unprotected.called

	provider = _privacy_provider(
		_contributions(10),
		budget_store=BudgetStore(allowed=False),
	)
	exhausted = EnterpriseEngine(provider).aggregate(
		_context(), EnterpriseAggregateRequest((
			"engagement_rate", "wellbeing_average",
		)),
	)
	assert exhausted.status is EngineResponseStatus.WITHHELD
	assert exhausted.result == {}


def test_enterprise_request_validation_is_bounded_and_typed():
	with pytest.raises(TypeError, match="EnterpriseAggregateRequest"):
		EnterpriseEngine(AggregateProvider()).aggregate(_context(), {})
	with pytest.raises(ValueError, match="1 to 20"):
		EnterpriseAggregateRequest(())


def test_enterprise_operations_mount_exact_privileged_aggregate_only_route():
	from pamha_core.intelligence.api import EngineOperation

	operation, = EnterpriseEngine(AggregateProvider()).operations()

	assert isinstance(operation, EngineOperation)
	assert operation.path == ENTERPRISE_OPERATION_PATH == (
		"/v1/engines/enterprise_intelligence/insights"
	)
	assert operation.engine_id == ENTERPRISE_ENGINE_ID == "enterprise_intelligence"
	assert operation.required_scope == ENTERPRISE_AGGREGATE_SCOPE
	assert operation.purpose == ENTERPRISE_PURPOSE
	assert operation.subject_scoped is False
	assert operation.consent_verifier is None
	response = operation.handler(_context(), {"metric_codes": ["engagement_rate"]})
	assert response.engine_id == operation.engine_id
	with pytest.raises(PermissionError, match="privileged enterprise"):
		operation.handler(
			_context(roles={"member"}), {"metric_codes": ["engagement_rate"]},
		)
	with pytest.raises(ValueError, match="only metric_codes"):
		operation.handler(
			_context(), {"metric_codes": ["engagement_rate"], "subject_ref": "person-1"},
		)


class ContributionSource:
	def __init__(self, contributions):
		self.contributions = contributions
		self.calls = []

	def contributions_for_tenant(self, tenant_id, metric_codes):
		self.calls.append((tenant_id, metric_codes))
		return self.contributions


def _contributions(count=10, *, tenant_id="tenant-a", complete=True):
	return tuple(
		EnterpriseContribution(
			tenant_id,
			f"subject-{index}",
			{
				"engagement_rate": index / 10,
				**({"wellbeing_average": 4.0} if complete else {}),
			},
		)
		for index in range(count)
	)


def test_concrete_enterprise_provider_aggregates_only_complete_approved_cohorts():
	source = ContributionSource(_contributions())
	budget_store = BudgetStore()
	provider = PrivacyPreservingEnterpriseAggregateProvider(
		source,
		{
			"engagement_rate": (0.0, 1.0),
			"wellbeing_average": (1.0, 5.0),
		},
		budget_store=budget_store,
		epsilon_per_metric=0.5,
		maximum_epsilon_per_tenant=5.0,
	)

	result = provider.aggregate(
		"tenant-a",
		EnterpriseAggregateRequest(("engagement_rate", "wellbeing_average")),
		release_id="release-1",
	)

	assert result.tenant_id == "tenant-a"
	assert result.cohort_size == 10
	assert set(result.metrics) == {"engagement_rate", "wellbeing_average"}
	assert all(0 <= value <= 1 for value in (result.metrics["engagement_rate"],))
	assert 1 <= result.metrics["wellbeing_average"] <= 5
	assert result.evidence_refs == ()
	assert source.calls == [
		("tenant-a", ("engagement_rate", "wellbeing_average")),
	]
	assert budget_store.reservations[0][0:2] == ("tenant-a", "release-1")
	assert budget_store.reservations[0][2:] == (1.0, 5.0)
	assert all(subject not in repr(result) for subject in ("subject-0", "subject-9"))


def test_concrete_enterprise_provider_noise_and_budget_cover_empty_cohorts():
	budget_store = BudgetStore()
	provider = _privacy_provider((), budget_store=budget_store)
	empty_cohort = provider.aggregate(
		"tenant-a", EnterpriseAggregateRequest(("engagement_rate",)),
		release_id="release-empty",
	)
	assert empty_cohort.cohort_size == 0
	assert 0 <= empty_cohort.metrics["engagement_rate"] <= 1
	assert budget_store.reservations[0][0:2] == ("tenant-a", "release-empty")
	assert budget_store.reservations[0][2:] == (0.5, 5.0)

def test_concrete_enterprise_provider_rejects_bad_sources():
	wrong_tenant = _privacy_provider(
		_contributions(10, tenant_id="tenant-b"),
	)
	incomplete = _privacy_provider(
		_contributions(10, complete=False),
	)
	out_of_range = _privacy_provider(
		tuple(
			EnterpriseContribution("tenant-a", f"subject-{index}", {
				"engagement_rate": 2.0,
			}) for index in range(10)
		),
	)

	request = EnterpriseAggregateRequest(("engagement_rate",))
	invalid_cases = (
		(wrong_tenant, request),
		(incomplete, EnterpriseAggregateRequest((
			"engagement_rate", "wellbeing_average",
		))),
		(out_of_range, request),
	)
	for invalid_provider, invalid_request in invalid_cases:
		response = EnterpriseEngine(invalid_provider).aggregate(
			_context(), invalid_request,
		)
		assert response.status is EngineResponseStatus.UNAVAILABLE
		assert response.result == {}

	with pytest.raises(ValueError, match="not approved"):
		PrivacyPreservingEnterpriseAggregateProvider(
			ContributionSource(_contributions()),
			{"engagement_rate": (0.0, 1.0)},
			budget_store=BudgetStore(),
			epsilon_per_metric=0.5,
			maximum_epsilon_per_tenant=5.0,
		).aggregate(
			"tenant-a", EnterpriseAggregateRequest(("unapproved_metric",)),
			release_id="release-2",
		)
