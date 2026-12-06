import json
from datetime import datetime, timezone

import pytest

from pamha_core.integration import AssessmentRequest, AssessmentService, TenantPrincipal
from pamha_core.tenant_config import (
	TenantDeploymentProfile,
	TenantDeploymentSettingsProvider,
)


def test_profiles_are_tenant_scoped_and_limit_capabilities(tmp_path):
	config_path = tmp_path / "tenant-deployments.json"
	config_path.write_text(json.dumps({
		"version": "v1",
		"tenants": [
			{
				"tenant_id": "social-platform",
				"platform_type": "mental_health_social",
				"enabled_capabilities": ["wellbeing.signal"],
				"max_signal_bytes": 128,
			},
			{
				"tenant_id": "research-institute",
				"platform_type": "research_institution",
				"enabled_capabilities": [],
			},
		],
	}), encoding="utf-8")

	settings = TenantDeploymentSettingsProvider.from_file(config_path)
	social = settings.for_tenant("social-platform")
	assert social.enabled_capabilities == frozenset({"wellbeing.signal"})
	assert social.max_signal_bytes == 128
	assert settings.profile_for_tenant("research-institute").platform_type == "research_institution"
	with pytest.raises(KeyError, match="No deployment profile"):
		settings.profile_for_tenant("unknown")
	with pytest.raises(PermissionError, match="No deployment settings"):
		settings.for_tenant("unknown")


def test_profile_settings_gate_assessments_before_processing():
	provider = TenantDeploymentSettingsProvider({
		"tenant-a": TenantDeploymentProfile(
			"tenant-a", "employee_wellbeing", frozenset({"wellbeing.signal"}),
		),
	})
	class RejectingProcessor:
		def assess(self, _tenant_id, _request):
			del _tenant_id, _request
			pytest.fail("disabled capability reached processor")

	processor = RejectingProcessor()
	service = AssessmentService(processor, provider)
	principal = TenantPrincipal("tenant-a", "client", frozenset({"assessments:submit"}))
	request = AssessmentRequest(
		"subject", datetime.now(timezone.utc), {}, ("wellbeing.score",),
	)

	with pytest.raises(PermissionError, match="capability is disabled"):
		service.assess(principal, "tenant-a", request)


@pytest.mark.parametrize("platform_type", [
	"mental_health_social",
	"independent_therapist",
	"employee_wellbeing",
	"healthcare_wellbeing",
	"research_institution",
	"third_party_api",
])
def test_requested_platform_types_are_supported(platform_type):
	profile = TenantDeploymentProfile("tenant", platform_type, frozenset())
	assert profile.platform_type == platform_type


@pytest.mark.parametrize("profile", [
	{"tenant_id": "", "platform_type": "third_party_api", "enabled_capabilities": frozenset()},
	{"tenant_id": "tenant", "platform_type": "unknown", "enabled_capabilities": frozenset()},
	{"tenant_id": "tenant", "platform_type": "third_party_api",
	 "enabled_capabilities": frozenset(), "max_signal_bytes": 0},
])
def test_profile_rejects_invalid_values(profile):
	with pytest.raises(ValueError):
		TenantDeploymentProfile(**profile)


def test_loader_rejects_duplicate_tenants_and_unknown_fields(tmp_path):
	config_path = tmp_path / "tenant-deployments.json"
	config_path.write_text(json.dumps({
		"version": "v1",
		"tenants": [
			{"tenant_id": "same", "platform_type": "custom", "enabled_capabilities": []},
			{"tenant_id": "same", "platform_type": "custom", "enabled_capabilities": []},
		],
	}), encoding="utf-8")
	with pytest.raises(ValueError, match="duplicate tenant"):
		TenantDeploymentSettingsProvider.from_file(config_path)

	config_path.write_text(json.dumps({"version": "v1", "tenants": [], "unexpected": True}),
						   encoding="utf-8")
	with pytest.raises(ValueError, match="only version and tenants"):
		TenantDeploymentSettingsProvider.from_file(config_path)

	config_path.write_text(json.dumps({
		"version": "v1",
		"tenants": [{
			"tenant_id": "tenant",
			"platform_type": "custom",
			"enabled_capabilities": ["same", "same"],
		}],
	}), encoding="utf-8")
	with pytest.raises(ValueError, match="capabilities must not contain duplicates"):
		TenantDeploymentSettingsProvider.from_file(config_path)
