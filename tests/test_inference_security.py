from datetime import timedelta

import pytest

from pamha_core.inference.security import (
    AccessPolicy,
    AuthorizationService,
    Principal,
    RequestGuard,
    SecureGenerationRequest,
    SecureInferenceService,
    TenantManager,
    TenantQuota,
)


class DummyEngine:
    def generate(self, prompt, *, model_id, model_version, manager=None, options=None):
        return {"model_id": model_id, "model_version": model_version, "prompt": prompt}


def test_tenant_manager_issues_and_verifies_api_keys():
    manager = TenantManager()
    manager.register_tenant("tenant-a", name="Tenant A", permissions={"inference:generate"})
    raw_key, credential = manager.issue_api_key(
        "tenant-a",
        name="test-key",
        permissions={"inference:generate"},
        roles={"tenant_owner"},
        expires_in=timedelta(minutes=5),
    )

    principal = manager.verify_api_key(raw_key)
    assert principal.tenant_id == "tenant-a"
    assert principal.credentials_id == credential.credential_id
    manager.revoke_api_key(credential.credential_id)

    with pytest.raises(PermissionError):
        manager.verify_api_key(raw_key)


def test_cross_tenant_model_access_is_rejected():
    manager = TenantManager()
    manager.register_tenant("tenant-a", name="Tenant A", model_access={"pamha-core"})
    manager.register_tenant("tenant-b", name="Tenant B")
    manager.register_policy(
        "pamha-core",
        "0.1.0",
        AccessPolicy(
            model_id="pamha-core",
            model_version="0.1.0",
            allowed_tenants=frozenset({"tenant-a"}),
            required_permissions=frozenset({"inference:generate"}),
        ),
    )

    service = AuthorizationService(manager)
    principal = Principal(tenant_id="tenant-b", subject="bob", permissions=("inference:generate",))
    decision = service.authorize(principal, action="inference:generate", model_id="pamha-core", model_version="0.1.0", tenant_id="tenant-b")
    assert decision.allowed is False


def test_model_access_is_denied_without_explicit_grant_or_policy():
    manager = TenantManager()
    manager.register_tenant(
        "tenant-a",
        name="Tenant A",
        permissions={"inference:generate"},
    )

    service = AuthorizationService(manager)
    principal = Principal(
        tenant_id="tenant-a",
        subject="alice",
        permissions=("inference:generate",),
    )
    decision = service.authorize(
        principal,
        action="inference:generate",
        model_id="pamha-core",
        model_version="1.0.0",
    )

    assert decision.allowed is False


def test_secure_service_enforces_tenant_scope_and_quota():
    manager = TenantManager()
    manager.register_tenant("tenant-a", name="Tenant A", permissions={"inference:generate"}, model_access={"pamha-core"})
    service = SecureInferenceService(DummyEngine(), manager)
    principal = Principal(tenant_id="tenant-a", subject="alice", permissions=("inference:generate",))

    request = SecureGenerationRequest(
        model_id="pamha-core",
        model_version="0.1.0",
        prompt="hello world",
        tenant_id="tenant-a",
        principal=principal,
    )
    result = service.generate(principal, request)
    assert result["model_id"] == "pamha-core"

    guard = RequestGuard(manager, TenantQuota(max_requests_per_minute=1, max_concurrent_requests=1, max_prompt_tokens=100, max_generation_tokens=100, queue_capacity=2, timeout_seconds=5.0))
    guard.verify(principal, request)
    with pytest.raises(PermissionError):
        guard.verify(principal, request)
