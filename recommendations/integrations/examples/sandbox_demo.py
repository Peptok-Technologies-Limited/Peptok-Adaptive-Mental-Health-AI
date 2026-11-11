"""Local-only API/SDK demonstration using synthetic records and providers."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from typing import Any
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from pamha_core.integration import TenantPrincipal
from pamha_core.recommendations import (
	ContentCatalogService,
	CopingToolsService,
	PAMHAAPIError,
	PAMHAClient,
	ProfessionalHelpService,
	RankingConfiguration,
	RecommendationFeedbackService,
	RecommendationIntelligenceService,
	RecommendationPolicy,
	RecommendationRegistry,
	RequestMetrics,
	SafetyAction,
	SafetyDirective,
	SQLiteRecommendationRepository,
	SupportGroupsService,
	create_wsgi_app,
)
from pamha_core.recommendations.intelligence import CandidateGenerator

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEMO_TENANT = "sandbox:demo"
_OTHER_TENANT = "sandbox:other"
_SUBJECT = "sandbox:user:001"
_CONSENT = "sandbox:consent:001"
_PILLARS = ("REC-001", "REC-002", "REC-003", "REC-004")
_SCOPES = frozenset({
	"recommendations:intelligence:generate",
	"recommendations:intelligence:read",
	"recommendations:intelligence:history",
	"recommendations:intelligence:preferences:read",
	"recommendations:intelligence:preferences:write",
	"recommendations:intelligence:dismiss",
	"recommendations:intelligence:explain",
	"recommendations:feedback:write",
	"recommendations:operations:metrics:read",
	"recommendations:content:read",
	"recommendations:content:write",
	"recommendations:content:review",
	"recommendations:content:rights:review",
	"recommendations:content:source:verify",
	"recommendations:coping:read",
	"recommendations:coping:write",
	"recommendations:professionals:read",
	"recommendations:professionals:write",
	"recommendations:referrals:write",
	"recommendations:professionals:verification:import",
	"recommendations:groups:read",
	"recommendations:groups:write",
	"recommendations:groups:moderate",
})


class _DemoConsent:
	def is_authorized(
		self, tenant_id: str, subject_ref: str, consent_ref: str, purpose: str,
	) -> bool:
		return (
			tenant_id in {_DEMO_TENANT, _OTHER_TENANT}
			and subject_ref == _SUBJECT
			and consent_ref == _CONSENT
			and purpose.startswith("pamha.recommendations.")
		)


class _DemoSafety:
	action = SafetyAction.ALLOW

	def evaluate(
		self, principal: TenantPrincipal, subject_ref: str, facts: tuple[Any, ...],
	) -> SafetyDirective:
		return SafetyDirective(
			action=self.action,
			decision_ref="sandbox:safety:decision",
			policy_version="sandbox:safety-policy",
			checked_at=datetime.now(timezone.utc),
		)


class _DemoVerification:
	def status_for(self, tenant_id: str, professional_ref: str, jurisdiction: str) -> dict[str, str]:
		return {
			"status": "verified",
			"verification_source": "authorized_external_verifier",
			"checked_at": datetime.now(timezone.utc).isoformat(),
			"expires_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
			"verified_qualifications": ["Synthetic verifier fixture"],
			"verified_specialisations": ["stress"],
			"registration_required": False,
		}


class _DemoBookingAvailability:
	def availability(self, tenant_id: str, professional_ref: str) -> tuple[dict[str, str], ...]:
		return ({
			"slot_ref": "sandbox:slot:fixture",
			"starts_at": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat(),
		},)


class _DemoFacilitator:
	def is_eligible(
		self, tenant_id: str, facilitator_ref: str, *, leadership_type: str,
	) -> bool:
		return True


class _DemoCommunitySafety:
	def status_for(
		self, tenant_id: str, group_ref: str, *, leadership_type: str,
	) -> dict[str, str]:
		now = datetime.now(timezone.utc)
		return {
			"status": "approved",
			"decision_ref": "sandbox:community-review:fixture",
			"moderation_policy_ref": "sandbox:moderation-policy:fixture",
			"checked_at": now.isoformat(),
			"expires_at": (now + timedelta(days=1)).isoformat(),
		}


class _DemoPolicies:
	def __init__(self, registry: RecommendationRegistry):
		self._categories = frozenset(registry.categories)

	def for_tenant(self, tenant_id: str) -> RecommendationPolicy:
		return RecommendationPolicy(
			tenant_id=tenant_id,
			enabled_pillars=frozenset(_PILLARS),
			enabled_categories=self._categories,
			coping_tool_populations=(("breathing", ("adults",)),),
			max_recommendations=10,
			max_per_pillar=3,
			context_max_age_days=30,
		)


class _QuietHandler(WSGIRequestHandler):
	def log_message(self, _format: str, *_args: Any) -> None:
		pass


def _seed_demo_data(
	principal: TenantPrincipal,
	content: ContentCatalogService,
	professionals: ProfessionalHelpService,
	groups: SupportGroupsService,
) -> None:
	tenant_id = principal.tenant_id
	record = content.create(principal, tenant_id, {
		"content_id": "sandbox:content:stress",
		"title": "SIMULATED: Everyday stress education",
		"description": "Synthetic catalogue item for integration testing only.",
		"category": "anxiety_stress",
		"format": "article",
		"author_or_organisation": "PAMHA Sandbox Fixture",
		"source_ref": "sandbox:source:synthetic",
		"source_verification_status": "pending",
		"resource_ref": "sandbox:resource:stress",
		"language": "en",
		"age_suitability": ["adults"],
		"geographic_relevance": ["GB"],
		"tags": ["stress"],
		"licence": {"name": "Synthetic demonstration fixture; not a content licence"},
		"permissions": {"commercial_use": True, "platform_delivery": True},
		"editorial_review_status": "approved",
		"accessibility": {"captions": True},
	})
	record = content.set_rights(
		principal, tenant_id, "sandbox:content:stress",
		{
			"commercial_use": True, "redistribution": False,
			"platform_delivery": True, "training": False,
		},
		"sandbox:rights:fixture", datetime.now(timezone.utc).isoformat(),
		record["record_version"],
	)
	record = content.set_source_verification(
		principal, tenant_id, "sandbox:content:stress", "verified",
		"sandbox:source-check:fixture", datetime.now(timezone.utc).isoformat(),
		record["record_version"],
	)
	record = content.set_status(
		principal, tenant_id, "sandbox:content:stress", "approved",
		record["record_version"],
	)
	content.set_status(
		principal, tenant_id, "sandbox:content:stress", "active",
		record["record_version"],
	)

	professionals.add_professional(principal, tenant_id, {
		"professional_ref": "sandbox:professional:fixture",
		"display_name": "SIMULATED professional - not a real person",
		"category": "therapist",
		"specialisations": ["stress"],
		"qualifications": ["Synthetic fixture - no credential claim"],
		"jurisdiction": "GB",
		"verification_status": "pending_verification",
		"verification_source": "pending",
		"verification_checked_at": None,
		"service_modes": ["online"],
		"languages": ["en"],
		"services": ["consultation"],
		"directory_status": "active",
		"supported_populations": ["adults"],
		"location_ref": "GB",
	})

	group = groups.create_group(principal, tenant_id, {
		"group_id": "sandbox:group:fixture",
		"name": "SIMULATED moderated stress group",
		"description": "Synthetic listing; no real group, facilitator, or moderation exists.",
		"topic": "stress",
		"category": "anxiety_stress",
		"format": "online",
		"language": "en",
		"geographic_coverage": ["GB"],
		"minimum_age": 18,
		"maximum_age": 65,
		"membership_requirements": ["Synthetic fixture rules"],
		"facilitator_ref": "sandbox:facilitator:fixture",
		"leadership_type": "peer_led",
		"moderation_status": "moderated",
		"availability_status": "available",
		"accessibility": {"captions": True},
		"safeguarding": {"rules_ref": "sandbox:rules:fixture"},
	})
	groups.set_group_status(
		principal, tenant_id, "sandbox:group:fixture", "active",
		group["record_version"],
	)


def run_demo() -> dict[str, Any]:
	"""Exercise the actual local WSGI API and HTTP SDK with synthetic fixtures."""
	with TemporaryDirectory(prefix="pamha-commercial-demo-") as directory:
		repository = SQLiteRecommendationRepository(Path(directory) / "sandbox.sqlite")
		consent = _DemoConsent()
		registry = RecommendationRegistry.load(_REPO_ROOT / "recommendations")
		content = ContentCatalogService(repository)
		coping = CopingToolsService(repository, consent)
		professionals = ProfessionalHelpService(
			repository, consent, verification_lookup=_DemoVerification(),
			booking_provider=_DemoBookingAvailability(),
		)
		groups = SupportGroupsService(
			repository, consent, _DemoFacilitator(), _DemoCommunitySafety(),
		)
		feedback = RecommendationFeedbackService(repository, consent)
		safety = _DemoSafety()
		principal = TenantPrincipal(
			_DEMO_TENANT, "sandbox:integration", _SCOPES,
		)
		other_principal = TenantPrincipal(
			_OTHER_TENANT, "sandbox:other-integration", _SCOPES,
		)
		_seed_demo_data(principal, content, professionals, groups)
		service = RecommendationIntelligenceService(
			repository, consent, safety,
			CandidateGenerator(registry, content, coping, professionals, groups),
			_DemoPolicies(registry),
			RankingConfiguration(
				version="sandbox-unweighted-v1",
				factors=("need", "interest", "goal", "language", "geography", "format"),
			),
			feedback,
		)
		metrics = RequestMetrics(max_samples_per_tenant=100)
		app = create_wsgi_app(
			content, coping, professionals, groups, feedback,
			lambda token: {
				"sandbox-demo-token": principal,
				"sandbox-other-token": other_principal,
			}.get(token),
			intelligence=service,
			request_metrics=metrics,
		)
		server: WSGIServer = make_server(
			"127.0.0.1", 0, app, handler_class=_QuietHandler,
		)
		thread = Thread(target=server.serve_forever, daemon=True)
		thread.start()
		try:
			base_url = f"http://127.0.0.1:{server.server_port}"
			client = PAMHAClient(
				base_url, "sandbox-demo-token", allow_insecure_http=True,
				max_retries=0,
			)
			other_client = PAMHAClient(
				base_url, "sandbox-other-token", allow_insecure_http=True,
				max_retries=0,
			)
			tenant_configuration = client.status()
			if set(tenant_configuration.get("enabled_pillars", [])) != set(_PILLARS):
				raise RuntimeError("Demo tenant policy did not enable all four pillars")
			request = {
				"subject_ref": _SUBJECT,
				"consent_ref": _CONSENT,
				"focus_pillars": list(_PILLARS),
				"facts": [
					{
						"fact_id": "sandbox:fact:need",
						"key": "need",
						"values": ["stress"],
						"source_module": "user",
						"classification": "direct_report",
						"source_ref": "sandbox:user-input",
						"observed_at": datetime.now(timezone.utc).isoformat(),
						"consent_ref": _CONSENT,
					},
					{
						"fact_id": "sandbox:fact:age",
						"key": "age",
						"values": ["30"],
						"source_module": "platform",
						"classification": "direct_report",
						"source_ref": "sandbox:age-fixture",
						"observed_at": datetime.now(timezone.utc).isoformat(),
						"consent_ref": _CONSENT,
					},
					{
						"fact_id": "sandbox:fact:language",
						"key": "language",
						"values": ["en"],
						"source_module": "platform",
						"classification": "user_preference",
						"source_ref": "sandbox:preference-fixture",
						"observed_at": datetime.now(timezone.utc).isoformat(),
						"consent_ref": _CONSENT,
					},
					{
						"fact_id": "sandbox:fact:geography",
						"key": "geography",
						"values": ["GB"],
						"source_module": "platform",
						"classification": "user_preference",
						"source_ref": "sandbox:region-fixture",
						"observed_at": datetime.now(timezone.utc).isoformat(),
						"consent_ref": _CONSENT,
					},
				],
			}
			generated = client.generate(request)
			recommendations = generated.get("recommendations", [])
			observed_pillars = {
				item["recommendation"]["pillar_id"] for item in recommendations
			}
			if set(_PILLARS) != observed_pillars:
				raise RuntimeError(
					f"Demo fixture did not exercise all pillars: {sorted(observed_pillars)}",
				)

			first = recommendations[0]["recommendation"]
			explanation = client.explanation(
				first["recommendation_id"], _SUBJECT,
			)
			feedback_result = client.feedback(
				first["recommendation_id"], _SUBJECT, _CONSENT,
				{"feedback_type": "helpful"},
			)
			preferences = client.update_preferences(
				_SUBJECT, _CONSENT, {"disabled_pillars": ["REC-004"]},
			)
			try:
				other_client.get_recommendation(
					first["recommendation_id"], _SUBJECT,
				)
			except PAMHAAPIError as error:
				if error.status_code != 404:
					raise
				cross_tenant_isolated = True
			else:
				raise RuntimeError("Cross-tenant lookup unexpectedly returned a record")

			safety.action = SafetyAction.WITHHOLD
			restricted = client.generate(request)
			if restricted.get("recommendations") or restricted.get("status") != "safety_withheld":
				raise RuntimeError("Safety-withhold demonstration did not fail closed")

			usage = client.operations_report()
			return {
				"notice": (
					"LOCAL SYNTHETIC DEMO ONLY. Consent, Safety, credential verification, "
					"professional, group, and content providers are fixtures; no real users "
					"or services are connected."
				),
				"tenant": _DEMO_TENANT,
				"tenant_configuration": {
					"enabled_pillars": tenant_configuration["enabled_pillars"],
					"configuration_source": "in-process synthetic policy fixture",
				},
				"request_subject": _SUBJECT,
				"consent": "synthetic consent fixture; not valid for real users",
				"generation_status": generated.get("status"),
				"recommendations": [
					{
						"pillar_id": item["recommendation"]["pillar_id"],
						"title": item["recommendation"]["title"],
						"recommendation_id": item["recommendation"]["recommendation_id"],
					}
					for item in recommendations
				],
				"explanation_available": bool(explanation.get("explanation")),
				"feedback_recorded": bool(feedback_result),
				"preference_version": preferences.get("record_version"),
				"cross_tenant_lookup_hidden_as_not_found": cross_tenant_isolated,
				"safety_withhold": {
					"status": restricted.get("status"),
					"recommendation_count": len(restricted.get("recommendations", [])),
				},
				"observed_tenant_requests": usage["requests_total"],
				"usage_is_durable_or_billable": False,
				"server": "loopback-only; ephemeral; temporary SQLite database",
			}
		finally:
			server.shutdown()
			thread.join(timeout=5)
			server.server_close()


def main() -> None:
	print(json.dumps(run_demo(), indent=2, ensure_ascii=True))


if __name__ == "__main__":
	main()
