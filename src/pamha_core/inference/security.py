from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Any


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Tenant:
    tenant_id: str
    name: str
    status: str = "active"
    metadata: dict[str, Any] = field(default_factory=dict)
    permissions: frozenset[str] = field(default_factory=frozenset)
    model_access: frozenset[str] = field(default_factory=frozenset)
    quotas: dict[str, int | float] = field(default_factory=dict)
    role_permissions: Mapping[str, frozenset[str]] = field(default_factory=dict)

    def has_permission(self, permission: str) -> bool:
        return permission in self.permissions or "*" in self.permissions


@dataclass(frozen=True)
class AccessPolicy:
    model_id: str
    model_version: str | None = None
    allowed_tenants: frozenset[str] | None = None
    required_permissions: frozenset[str] = field(default_factory=frozenset)
    allow_internal: bool = False
    allow_all: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.model_id, str) or not self.model_id.strip():
            raise ValueError("model_id is required")
        if self.allow_all:
            raise ValueError("Unrestricted model policies are not permitted")
        if self.allowed_tenants is None and not self.required_permissions:
            raise ValueError("Model policies must constrain tenants or required permissions")
        if self.allowed_tenants is not None and any(
            not isinstance(item, str) or not item.strip() for item in self.allowed_tenants
        ):
            raise ValueError("allowed_tenants must contain non-empty tenant IDs")
        if any(not isinstance(item, str) or not item.strip() for item in self.required_permissions):
            raise ValueError("required_permissions must contain non-empty permissions")

    def authorizes(self, tenant_id: str, principal_permissions: Iterable[str]) -> bool:
        if self.allowed_tenants is not None and tenant_id not in self.allowed_tenants:
            return False
        if self.required_permissions and not set(principal_permissions).issuperset(self.required_permissions):
            return False
        return True


@dataclass(frozen=True)
class Principal:
    tenant_id: str
    subject: str
    roles: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()
    credentials_id: str | None = None
    scopes: tuple[str, ...] = ()
    mfa_verified: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.tenant_id, str) or not self.tenant_id.strip():
            raise ValueError("principal tenant_id is required")
        if not isinstance(self.subject, str) or not self.subject.strip():
            raise ValueError("principal subject is required")
        for field_name in ("roles", "permissions", "scopes"):
            values = getattr(self, field_name)
            if not isinstance(values, tuple) or any(
                not isinstance(value, str) or not value.strip() for value in values
            ):
                raise ValueError(f"principal {field_name} must be a tuple of non-empty strings")
        if not isinstance(self.mfa_verified, bool):
            raise ValueError("mfa_verified must be a boolean")

    def has_permission(self, permission: str) -> bool:
        return permission in self.permissions or "*" in self.permissions


@dataclass
class TenantCredential:
    credential_id: str
    tenant_id: str
    name: str
    hashed_secret: str
    roles: frozenset[str] = field(default_factory=frozenset)
    permissions: frozenset[str] = field(default_factory=frozenset)
    expires_at: datetime | None = None
    revoked: bool = False
    created_at: datetime = field(default_factory=_utc_now)
    last_used_at: datetime | None = None

    def is_valid(self, now: datetime | None = None) -> bool:
        now = now or _utc_now()
        if self.revoked:
            return False
        if self.expires_at is not None and now >= self.expires_at:
            return False
        return True

    def to_principal(self) -> Principal:
        return Principal(
            tenant_id=self.tenant_id,
            subject=self.credential_id,
            roles=tuple(sorted(self.roles)),
            permissions=tuple(sorted(self.permissions)),
            credentials_id=self.credential_id,
        )


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    reason: str = "ok"
    principal: Principal | None = None


@dataclass(frozen=True)
class TenantQuota:
    max_requests_per_minute: int = 120
    max_concurrent_requests: int = 4
    max_prompt_tokens: int = 4096
    max_generation_tokens: int = 256
    queue_capacity: int = 32
    timeout_seconds: float = 30.0

    def __post_init__(self) -> None:
        for value in (
            self.max_requests_per_minute,
            self.max_concurrent_requests,
            self.max_prompt_tokens,
            self.max_generation_tokens,
            self.queue_capacity,
        ):
            if value <= 0:
                raise ValueError("quota values must be positive")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")


@dataclass
class QuotaTracker:
    window_seconds: int = 60
    _bucket: dict[str, list[datetime]] = field(default_factory=dict)
    _lock: Any = field(default_factory=threading.RLock, init=False, repr=False)

    def check(self, tenant_id: str, quota: TenantQuota) -> None:
        with self._lock:
            now = _utc_now()
            window = [
                timestamp for timestamp in self._bucket.get(tenant_id, [])
                if (now - timestamp).total_seconds() <= self.window_seconds
            ]
            if len(window) >= quota.max_requests_per_minute:
                raise PermissionError(f"tenant {tenant_id} exceeded request quota")
            window.append(now)
            self._bucket[tenant_id] = window


class TenantManager:
    def __init__(self):
        self.tenants: dict[str, Tenant] = {}
        self.credentials: dict[str, TenantCredential] = {}
        self.policies: dict[tuple[str, str], AccessPolicy] = {}

    def register_tenant(
        self,
        tenant_id: str,
        *,
        name: str,
        status: str = "active",
        permissions: Iterable[str] | None = None,
        model_access: Iterable[str] | None = None,
        quotas: dict[str, int | float] | None = None,
        metadata: dict[str, Any] | None = None,
        role_permissions: Mapping[str, Iterable[str]] | None = None,
    ) -> Tenant:
        if not tenant_id or not name:
            raise ValueError("tenant_id and name are required")
        if tenant_id in self.tenants:
            raise ValueError(f"tenant is already registered: {tenant_id}")
        if isinstance(permissions, (str, bytes)) or isinstance(model_access, (str, bytes)):
            raise ValueError("permissions and model_access must be collections, not strings")
        tenant_permissions = frozenset(permissions or ())
        if any(not isinstance(value, str) or not value.strip() for value in tenant_permissions):
            raise ValueError("tenant permissions must be non-empty strings")
        if role_permissions is not None and not isinstance(role_permissions, Mapping):
            raise ValueError("role_permissions must be a mapping")
        normalized_roles: dict[str, frozenset[str]] = {}
        for role, grants in (role_permissions or {}).items():
            if isinstance(grants, (str, bytes)):
                raise ValueError("role permission grants must be collections, not strings")
            role_grants = frozenset(grants)
            if not isinstance(role, str) or not role.strip() or any(
                not isinstance(value, str) or not value.strip() for value in role_grants
            ):
                raise ValueError("roles and role permissions must be non-empty strings")
            if "*" in role_grants:
                raise ValueError("Wildcard role grants are not permitted")
            if "*" not in tenant_permissions and not role_grants.issubset(tenant_permissions):
                raise ValueError("Role permissions must not exceed the tenant permission ceiling")
            normalized_roles[role] = role_grants
        tenant = Tenant(
            tenant_id=tenant_id,
            name=name,
            status=status,
            metadata=dict(metadata or {}),
            permissions=tenant_permissions,
            model_access=frozenset(model_access or ()),
            quotas=dict(quotas or {}),
            role_permissions=MappingProxyType(normalized_roles),
        )
        self.tenants[tenant_id] = tenant
        return tenant

    def set_tenant_status(self, tenant_id: str, status: str) -> Tenant:
        tenant = self.tenants[tenant_id]
        self.tenants[tenant_id] = Tenant(
            tenant_id=tenant.tenant_id,
            name=tenant.name,
            status=status,
            metadata=dict(tenant.metadata),
            permissions=tenant.permissions,
            model_access=tenant.model_access,
            quotas=dict(tenant.quotas),
            role_permissions=tenant.role_permissions,
        )
        return self.tenants[tenant_id]

    def register_policy(self, model_id: str, model_version: str | None, policy: AccessPolicy) -> None:
        self.policies[(model_id, model_version or "*")] = policy

    def issue_api_key(
        self,
        tenant_id: str,
        *,
        actor: Principal,
        name: str,
        permissions: Iterable[str] | None = None,
        roles: Iterable[str] | None = None,
        expires_in: timedelta,
    ) -> tuple[str, TenantCredential]:
        tenant = self.tenants.get(tenant_id)
        if tenant is None:
            raise KeyError(f"tenant not found: {tenant_id}")
        if tenant.status != "active":
            raise PermissionError(f"tenant {tenant_id} is not active")
        if not isinstance(actor, Principal) or actor.tenant_id != tenant_id:
            raise PermissionError("Credential issuer must belong to the target tenant")
        issuer_role_grants = set().union(*(
            tenant.role_permissions.get(role, frozenset()) for role in actor.roles
        ))
        if "credentials:issue" not in issuer_role_grants or not actor.has_permission("credentials:issue"):
            raise PermissionError("Credential issuance role and permission are required")
        if actor.mfa_verified is not True:
            raise PermissionError("MFA is required for credential issuance")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Credential name is required")
        if not isinstance(expires_in, timedelta) or not timedelta(0) < expires_in <= timedelta(days=90):
            raise ValueError("Credential expiry must be within 90 days")
        if roles is None or isinstance(roles, (str, bytes)):
            raise ValueError("At least one valid role is required for an API key")
        role_values = tuple(roles)
        if not role_values or any(not isinstance(role, str) or not role.strip() for role in role_values):
            raise ValueError("At least one valid role is required for an API key")
        role_set = set(role_values)
        if not role_set.issubset(tenant.role_permissions):
            raise PermissionError("Credential roles are not assigned to this tenant")
        role_grants = set().union(*(tenant.role_permissions[role] for role in role_set))
        if isinstance(permissions, (str, bytes)):
            raise ValueError("Credential permissions must be a collection, not a string")
        requested_permissions = role_grants if permissions is None else set(permissions)
        if any(not isinstance(item, str) or not item.strip() for item in requested_permissions):
            raise ValueError("Credential permissions must be non-empty strings")
        if "*" in requested_permissions or not requested_permissions.issubset(role_grants):
            raise PermissionError("Credential permissions exceed the selected roles")
        if "*" not in tenant.permissions and not requested_permissions.issubset(tenant.permissions):
            raise PermissionError("Credential permissions exceed the tenant permission ceiling")
        raw = secrets.token_urlsafe(32)
        credential_id = hashlib.sha256((tenant_id + ":" + raw).encode("utf-8")).hexdigest()[:16]
        expires_at = _utc_now() + expires_in
        credential = TenantCredential(
            credential_id=credential_id,
            tenant_id=tenant_id,
            name=name,
            hashed_secret=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            roles=frozenset(role_set),
            permissions=frozenset(requested_permissions),
            expires_at=expires_at,
        )
        self.credentials[credential_id] = credential
        return raw, credential

    def verify_api_key(self, raw_key: str) -> Principal:
        if not isinstance(raw_key, str) or not raw_key:
            raise PermissionError("API key is required")
        expected_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        matched: TenantCredential | None = None
        for credential in self.credentials.values():
            if secrets.compare_digest(credential.hashed_secret, expected_hash):
                matched = credential
        if matched is None:
            raise PermissionError("invalid API key")
        tenant = self.tenants.get(matched.tenant_id)
        if tenant is None or tenant.status != "active" or not matched.is_valid():
            raise PermissionError("credential is expired, revoked, or tenant is inactive")
        if not matched.roles.issubset(tenant.role_permissions):
            raise PermissionError("credential roles have been revoked")
        current_role_grants = set().union(*(
            tenant.role_permissions[role] for role in matched.roles
        ))
        if not matched.permissions.issubset(current_role_grants):
            raise PermissionError("credential permissions have been revoked")
        if "*" not in tenant.permissions and not matched.permissions.issubset(tenant.permissions):
            raise PermissionError("credential exceeds the current tenant permission ceiling")
        matched.last_used_at = _utc_now()
        return matched.to_principal()

    def revoke_api_key(self, credential_id: str) -> None:
        credential = self.credentials.get(credential_id)
        if credential is None:
            raise KeyError(f"unknown credential: {credential_id}")
        credential.revoked = True

    def tenant_model_allowed(self, tenant_id: str, model_id: str, model_version: str | None = None) -> bool:
        tenant = self.tenants.get(tenant_id)
        if tenant is None:
            return False
        version_key = (model_id, model_version or "*")
        exact = self.policies.get(version_key)
        if exact is not None:
            return exact.authorizes(tenant_id, tenant.permissions)
        if model_id in tenant.model_access:
            return True
        return False


class AuthorizationService:
    def __init__(self, tenant_manager: TenantManager):
        self.tenant_manager = tenant_manager

    def authorize(
        self,
        principal: Principal,
        *,
        action: str,
        model_id: str | None = None,
        model_version: str | None = None,
        tenant_id: str | None = None,
    ) -> AuthorizationDecision:
        target_tenant = tenant_id or principal.tenant_id
        if principal.tenant_id != target_tenant:
            return AuthorizationDecision(False, "tenant mismatch")
        tenant = self.tenant_manager.tenants.get(target_tenant)
        if tenant is None:
            return AuthorizationDecision(False, "unknown tenant")
        if tenant.status != "active":
            return AuthorizationDecision(False, f"tenant {target_tenant} is not active")
        if model_id is not None and not self.tenant_manager.tenant_model_allowed(target_tenant, model_id, model_version):
            return AuthorizationDecision(False, f"tenant {target_tenant} is not allowed to use model {model_id}")
        required = f"{action}:allow"
        tenant_grants = tenant.has_permission(action) or tenant.has_permission(required)
        principal_grants = principal.has_permission(action) or principal.has_permission(required)
        granted = tenant_grants and principal_grants
        if not granted:
            return AuthorizationDecision(False, f"permission required: {action}")
        return AuthorizationDecision(True, "ok", principal=principal)


@dataclass
class SecureGenerationRequest:
    model_id: str
    model_version: str
    prompt: str
    tenant_id: str
    principal: Principal
    max_new_tokens: int = 32
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.model_id or not self.prompt:
            raise ValueError("model_id and prompt are required")
        if self.tenant_id != self.principal.tenant_id:
            raise ValueError("principal tenant must match request tenant")


class SecureInferenceService:
    def __init__(self, engine: Any, tenant_manager: TenantManager, authorization: AuthorizationService | None = None):
        self.engine = engine
        self.tenant_manager = tenant_manager
        self.authorization = authorization or AuthorizationService(tenant_manager)

    def generate(self, principal: Principal, request: SecureGenerationRequest, *, manager: Any | None = None) -> Any:
        decision = self.authorization.authorize(
            principal,
            action="inference:generate",
            model_id=request.model_id,
            model_version=request.model_version,
            tenant_id=request.tenant_id,
        )
        if not decision.allowed:
            raise PermissionError(decision.reason)
        if manager is None:
            return self.engine.generate(
                request.prompt,
                model_id=request.model_id,
                model_version=request.model_version,
                options=getattr(self.engine, "GenerationOptions", None) or None,
            )
        return self.engine.generate(
            request.prompt,
            model_id=request.model_id,
            model_version=request.model_version,
            manager=manager,
        )


class RequestGuard:
    def __init__(self, tenant_manager: TenantManager, quota: TenantQuota | None = None):
        self.tenant_manager = tenant_manager
        self.quota = quota or TenantQuota()
        self.tracker = QuotaTracker()
        self._condition = threading.Condition()
        self._active: dict[str, int] = {}
        self._waiting: dict[str, int] = {}

    def verify(self, principal: Principal, request: SecureGenerationRequest) -> None:
        tenant = self.tenant_manager.tenants.get(principal.tenant_id)
        if tenant is None:
            raise PermissionError("principal tenant is not registered")
        if tenant.status != "active":
            raise PermissionError("tenant is not active")
        if request.tenant_id != principal.tenant_id:
            raise PermissionError("tenant mismatch in request")
        if not self.tenant_manager.tenant_model_allowed(principal.tenant_id, request.model_id, request.model_version):
            raise PermissionError(f"tenant {principal.tenant_id} cannot access model {request.model_id}")
        self.tracker.check(principal.tenant_id, self.quota)

    @contextmanager
    def admit(
        self, principal: Principal, request: SecureGenerationRequest,
    ) -> Iterator[None]:
        """Verify policy and hold one bounded per-tenant execution slot."""
        self.verify(principal, request)
        tenant_id = principal.tenant_id
        deadline = time.monotonic() + self.quota.timeout_seconds
        with self._condition:
            if self._active.get(tenant_id, 0) >= self.quota.max_concurrent_requests:
                if self._waiting.get(tenant_id, 0) >= self.quota.queue_capacity:
                    raise InferenceCapacityError("tenant inference queue is full")
                self._waiting[tenant_id] = self._waiting.get(tenant_id, 0) + 1
                try:
                    while self._active.get(tenant_id, 0) >= self.quota.max_concurrent_requests:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise InferenceCapacityError("tenant inference queue wait timed out")
                        self._condition.wait(remaining)
                finally:
                    waiting = self._waiting[tenant_id] - 1
                    if waiting:
                        self._waiting[tenant_id] = waiting
                    else:
                        self._waiting.pop(tenant_id, None)
            self._active[tenant_id] = self._active.get(tenant_id, 0) + 1
        try:
            yield
        finally:
            with self._condition:
                active = self._active[tenant_id] - 1
                if active:
                    self._active[tenant_id] = active
                else:
                    self._active.pop(tenant_id, None)
                self._condition.notify_all()


class InferenceCapacityError(RuntimeError):
	"""The bounded per-tenant inference admission queue cannot accept the request."""


__all__ = [
    "AccessPolicy",
    "AuthorizationDecision",
    "AuthorizationService",
    "InferenceCapacityError",
    "Principal",
    "QuotaTracker",
    "RequestGuard",
    "SecureGenerationRequest",
    "SecureInferenceService",
    "Tenant",
    "TenantCredential",
    "TenantManager",
    "TenantQuota",
]
