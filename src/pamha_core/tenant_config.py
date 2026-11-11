from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Mapping

from .integration import TenantIntegrationSettings

PLATFORM_TYPES = frozenset({
	"mental_health_social",
	"independent_therapist",
	"employee_wellbeing",
	"healthcare_wellbeing",
	"research_institution",
	"third_party_api",
	"custom",
})


@dataclass(frozen=True)
class TenantDeploymentProfile:
	"""Non-secret, tenant-specific deployment and capability configuration."""

	tenant_id: str
	platform_type: str
	enabled_capabilities: frozenset[str]
	max_signal_bytes: int = 65_536

	def __post_init__(self) -> None:
		if not isinstance(self.tenant_id, str) or not self.tenant_id.strip():
			raise ValueError("tenant_id is required")
		if not isinstance(self.platform_type, str) or self.platform_type not in PLATFORM_TYPES:
			raise ValueError("platform_type is not supported")
		if not isinstance(self.enabled_capabilities, frozenset) or any(
			not isinstance(capability, str) or not capability.strip()
			for capability in self.enabled_capabilities
		):
			raise ValueError("enabled_capabilities must be a set of non-empty strings")
		if (not isinstance(self.max_signal_bytes, int) or isinstance(self.max_signal_bytes, bool)
				or self.max_signal_bytes < 1):
			raise ValueError("max_signal_bytes must be a positive integer")


class TenantDeploymentSettingsProvider:
	"""Immutable tenant settings loaded from a versioned, non-secret JSON file."""

	def __init__(self, profiles: Mapping[str, TenantDeploymentProfile]):
		if not isinstance(profiles, Mapping) or not profiles:
			raise ValueError("at least one tenant deployment profile is required")
		normalized: dict[str, TenantDeploymentProfile] = {}
		for tenant_id, profile in profiles.items():
			if not isinstance(profile, TenantDeploymentProfile) or tenant_id != profile.tenant_id:
				raise ValueError("profile keys must match their tenant IDs")
			if tenant_id in normalized:
				raise ValueError(f"duplicate tenant deployment profile: {tenant_id}")
			normalized[tenant_id] = profile
		self._profiles = normalized

	@classmethod
	def from_file(cls, path: str | Path) -> TenantDeploymentSettingsProvider:
		try:
			with Path(path).open(encoding="utf-8") as file:
				document = json.load(file)
		except (OSError, json.JSONDecodeError) as exc:
			raise ValueError(f"Could not load tenant deployment settings: {exc}") from exc
		if not isinstance(document, dict) or set(document) != {"version", "tenants"}:
			raise ValueError("Tenant deployment settings must contain only version and tenants")
		if document["version"] != "v1" or not isinstance(document["tenants"], list):
			raise ValueError("Tenant deployment settings must use version v1 and a tenants array")

		profiles: dict[str, TenantDeploymentProfile] = {}
		for item in document["tenants"]:
			if not isinstance(item, dict) or not {
				"tenant_id", "platform_type", "enabled_capabilities",
			}.issubset(item) or set(item) - {
				"tenant_id", "platform_type", "enabled_capabilities", "max_signal_bytes",
			}:
				raise ValueError("Each tenant profile has invalid fields")
			tenant_id = item["tenant_id"]
			platform_type = item["platform_type"]
			capabilities = item["enabled_capabilities"]
			if (not isinstance(tenant_id, str) or not isinstance(platform_type, str)
					or not isinstance(capabilities, list)):
				raise ValueError(
					"tenant_id and platform_type must be strings and enabled_capabilities an array"
				)
			if any(not isinstance(capability, str) for capability in capabilities):
				raise ValueError("enabled_capabilities entries must be strings")
			if len(set(capabilities)) != len(capabilities):
				raise ValueError("enabled_capabilities must not contain duplicates")
			profile = TenantDeploymentProfile(
				tenant_id=tenant_id,
				platform_type=platform_type,
				enabled_capabilities=frozenset(capabilities),
				max_signal_bytes=item.get("max_signal_bytes", 65_536),
			)
			if tenant_id in profiles:
				raise ValueError(f"duplicate tenant deployment profile: {tenant_id}")
			profiles[tenant_id] = profile
		return cls(profiles)

	def profile_for_tenant(self, tenant_id: str) -> TenantDeploymentProfile:
		try:
			return self._profiles[tenant_id]
		except KeyError:
			raise KeyError(f"No deployment profile configured for tenant: {tenant_id}") from None

	def for_tenant(self, tenant_id: str) -> TenantIntegrationSettings:
		try:
			profile = self.profile_for_tenant(tenant_id)
		except KeyError:
			raise PermissionError("No deployment settings configured for tenant") from None
		return TenantIntegrationSettings(
			profile.tenant_id,
			profile.enabled_capabilities,
			profile.max_signal_bytes,
		)
