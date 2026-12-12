from __future__ import annotations

from ..commercial import EMPLOYER_INSIGHTS_ENTITLEMENT
from ..commercial_enforcement import CommercialRoutePolicy

EMPLOYER_INSIGHTS_COMMERCIAL_POLICIES = (
	CommercialRoutePolicy(
		"/v1/enterprise-insights/observations",
		EMPLOYER_INSIGHTS_ENTITLEMENT,
		"employer_insights_observation_write",
	),
	CommercialRoutePolicy(
		"/v1/enterprise-insights/subjects/delete",
		EMPLOYER_INSIGHTS_ENTITLEMENT,
		"employer_insights_subject_delete",
	),
	CommercialRoutePolicy(
		"/v1/enterprise-insights",
		EMPLOYER_INSIGHTS_ENTITLEMENT,
		"employer_insights_report_read",
	),
)

__all__ = ["EMPLOYER_INSIGHTS_COMMERCIAL_POLICIES"]
