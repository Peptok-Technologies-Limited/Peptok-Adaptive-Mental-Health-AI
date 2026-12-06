import pytest

from pamha_core.data.enterprise_budget import PostgresEnterprisePrivacyBudgetStore


class UnusedDatabase:
	def connection_for_tenant(self, _tenant_id):
		raise AssertionError(
			"Invalid reservations must be rejected before database access",
		)


@pytest.mark.parametrize(
	("tenant_id", "release_id", "epsilon", "maximum_epsilon", "error"),
	[
		("", "release-1", 0.1, 1.0, ValueError),
		("tenant-a", "not a reference", 0.1, 1.0, ValueError),
		("tenant-a", "release-1", True, 1.0, TypeError),
		("tenant-a", "release-1", float("nan"), 1.0, ValueError),
		("tenant-a", "release-1", 0.1, float("inf"), ValueError),
		("tenant-a", "release-1", 0.0, 1.0, ValueError),
	],
)
def test_postgres_privacy_budget_rejects_invalid_values_before_database_access(
	tenant_id, release_id, epsilon, maximum_epsilon, error,
):
	store = PostgresEnterprisePrivacyBudgetStore(UnusedDatabase())

	with pytest.raises(error):
		store.reserve(tenant_id, release_id, epsilon, maximum_epsilon)


def test_postgres_privacy_budget_rejects_overspend_without_database():
	store = PostgresEnterprisePrivacyBudgetStore(UnusedDatabase())

	assert not store.reserve("tenant-a", "release-1", 1.1, 1.0)
