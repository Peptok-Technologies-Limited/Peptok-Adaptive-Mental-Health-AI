from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Protocol

import jwt
from jwt.exceptions import PyJWTError

from .integration import TenantPrincipal

_OPAQUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_KEY_ID = re.compile(r"^[A-Za-z0-9._-]{1,48}$")


class HostTokenVerifier(Protocol):
	def verify(self, token: str) -> Mapping[str, Any]:
		"""Verify a host-issued token and return trusted claims."""
		...


class SubjectPseudonymizer(Protocol):
	def pseudonymize(
		self, tenant_id: str, host_subject: str, *, namespace: str,
	) -> str:
		...


class PseudonymousSubjectMapper:
	"""Derive tenant- and purpose-scoped opaque references with HMAC-SHA256.

	The key is deployment-owned. Changing the active key changes generated
	references; rotate only with a coordinated reference migration.
	"""

	def __init__(self, keys: Mapping[str, str | bytes], *, active_key_id: str):
		if not isinstance(keys, Mapping) or not keys:
			raise ValueError("keys must map key IDs to secret key material")
		if not isinstance(active_key_id, str) or active_key_id not in keys:
			raise ValueError("active_key_id must identify a configured key")
		normalized: dict[str, bytes] = {}
		for key_id, value in keys.items():
			if not isinstance(key_id, str) or not _KEY_ID.fullmatch(key_id):
				raise ValueError("Pseudonym key IDs must be safe opaque identifiers")
			material = value.encode("utf-8") if isinstance(value, str) else value
			if not isinstance(material, bytes) or len(material) < 32:
				raise ValueError("Pseudonym keys must contain at least 32 bytes")
			normalized[key_id] = material
		self._keys = MappingProxyType(normalized)
		self.active_key_id = active_key_id

	def pseudonymize(
		self, tenant_id: str, host_subject: str, *, namespace: str,
	) -> str:
		for name, value in (
			("tenant_id", tenant_id), ("host_subject", host_subject),
			("namespace", namespace),
		):
			if not isinstance(value, str) or not _OPAQUE.fullmatch(value):
				raise ValueError(f"{name} must be a non-empty opaque reference")
		message = "\0".join(("pamha-subject-v1", tenant_id, namespace, host_subject))
		digest = hmac.new(
			self._keys[self.active_key_id],
			message.encode("utf-8"),
			hashlib.sha256,
		).hexdigest()
		return f"psn:v1:{self.active_key_id}:{digest}"


class HostIdentityMapper:
	"""Map verified host claims to PAMHA tenant principals without owning accounts."""

	def __init__(
		self,
		subject_mapper: SubjectPseudonymizer,
		*,
		tenant_claim: str = "tenant_id",
		subject_claim: str = "sub",
		scopes_claim: str = "scope",
		roles_claim: str = "roles",
		tenant_mapping: Mapping[str, str] | None = None,
		scope_mapping: Mapping[str, str] | None = None,
		role_mapping: Mapping[str, str] | None = None,
	):
		if not callable(getattr(subject_mapper, "pseudonymize", None)):
			raise TypeError("subject_mapper must implement pseudonymize()")
		for name, claim in (
			("tenant_claim", tenant_claim), ("subject_claim", subject_claim),
			("scopes_claim", scopes_claim), ("roles_claim", roles_claim),
		):
			if not isinstance(claim, str) or not claim.strip():
				raise ValueError(f"{name} must be a non-empty claim name")
		self.subject_mapper = subject_mapper
		self.tenant_claim = tenant_claim
		self.subject_claim = subject_claim
		self.scopes_claim = scopes_claim
		self.roles_claim = roles_claim
		self.tenant_mapping = MappingProxyType(
			_validated_mapping(tenant_mapping, "tenant_mapping"),
		)
		self.scope_mapping = MappingProxyType(
			_validated_mapping(scope_mapping, "scope_mapping"),
		)
		self.role_mapping = MappingProxyType(
			_validated_mapping(role_mapping, "role_mapping"),
		)

	def map_verified_claims(
		self, claims: Mapping[str, Any], *, namespace: str,
	) -> TenantPrincipal:
		if not isinstance(claims, Mapping):
			raise PermissionError("Verified host identity claims are invalid")
		host_tenant = claims.get(self.tenant_claim)
		host_subject = claims.get(self.subject_claim)
		if not isinstance(host_tenant, str) or not _OPAQUE.fullmatch(host_tenant):
			raise PermissionError("Host identity has no valid tenant reference")
		if not isinstance(host_subject, str) or not _OPAQUE.fullmatch(host_subject):
			raise PermissionError("Host identity has no valid subject reference")
		if self.tenant_mapping:
			tenant_id = self.tenant_mapping.get(host_tenant)
			if tenant_id is None:
				raise PermissionError("Host tenant is not mapped to a PAMHA tenant")
		else:
			tenant_id = host_tenant
		scopes = _claim_values(claims.get(self.scopes_claim, ()), self.scope_mapping)
		roles = _claim_values(claims.get(self.roles_claim, ()), self.role_mapping)
		pseudonymous_subject = self.subject_mapper.pseudonymize(
			tenant_id, host_subject, namespace=namespace,
		)
		mfa_verified = claims.get("mfa_verified", False)
		if not isinstance(mfa_verified, bool):
			raise PermissionError("Host identity contains invalid MFA evidence")
		return TenantPrincipal(
			tenant_id=tenant_id,
			subject=pseudonymous_subject,
			scopes=scopes,
			roles=roles,
			mfa_verified=mfa_verified,
		)


class HostPlatformAuthenticator:
	"""Compose a host token verifier with the platform-neutral identity mapper."""

	def __init__(
		self,
		token_verifier: HostTokenVerifier,
		identity_mapper: HostIdentityMapper,
		*,
		namespace: str,
	):
		if not callable(getattr(token_verifier, "verify", None)):
			raise TypeError("token_verifier must implement verify(token)")
		if not isinstance(identity_mapper, HostIdentityMapper):
			raise TypeError("identity_mapper must be a HostIdentityMapper")
		if not isinstance(namespace, str) or not _OPAQUE.fullmatch(namespace):
			raise ValueError("namespace must be a non-empty opaque purpose")
		self.token_verifier = token_verifier
		self.identity_mapper = identity_mapper
		self.namespace = namespace

	def __call__(self, token: str) -> TenantPrincipal:
		claims = self.token_verifier.verify(token)
		return self.identity_mapper.map_verified_claims(
			claims, namespace=self.namespace,
		)


@dataclass(frozen=True)
class ServiceClientPolicy:
	client_id: str
	allowed_tenants: frozenset[str]
	allowed_scopes: frozenset[str]
	roles: frozenset[str] = frozenset()

	def __post_init__(self) -> None:
		if not isinstance(self.client_id, str) or not _OPAQUE.fullmatch(self.client_id):
			raise ValueError("client_id must be a non-empty opaque reference")
		for name, values in (
			("allowed_tenants", self.allowed_tenants),
			("allowed_scopes", self.allowed_scopes),
			("roles", self.roles),
		):
			if not isinstance(values, frozenset) or any(
				not isinstance(value, str) or not value.strip() for value in values
			):
				raise ValueError(f"{name} must be a set of non-empty strings")
		if not self.allowed_tenants or not self.allowed_scopes:
			raise ValueError("Service clients require tenant and scope allowlists")


class ServiceAuthenticationUnavailable(RuntimeError):
	"""A shared service-token authorization dependency is unavailable."""


class ServiceTokenAuthenticator:
	"""Issue and verify short-lived, audience-bound service JWTs.

	Use TLS/mTLS at the service boundary as well. This bearer authenticator does
	not replace transport security or host-platform user authentication.
	"""

	def __init__(
		self,
		*,
		issuer: str,
		audience: str,
		keys: Mapping[str, str | bytes],
		active_key_id: str,
		clients: Mapping[str, ServiceClientPolicy],
		max_lifetime_seconds: int = 300,
		revocation_checker: Callable[[Mapping[str, Any]], bool] | None = None,
	):
		if not isinstance(issuer, str) or not issuer.strip():
			raise ValueError("issuer is required")
		if not isinstance(audience, str) or not audience.strip():
			raise ValueError("audience is required")
		if (
			isinstance(max_lifetime_seconds, bool)
			or not isinstance(max_lifetime_seconds, int)
			or not 1 <= max_lifetime_seconds <= 300
		):
			raise ValueError("max_lifetime_seconds must be between 1 and 300")
		if not isinstance(keys, Mapping) or not keys:
			raise ValueError("keys must map key IDs to HMAC secrets")
		if active_key_id not in keys:
			raise ValueError("active_key_id must identify a configured signing key")
		normalized_keys: dict[str, bytes] = {}
		for key_id, key in keys.items():
			if not isinstance(key_id, str) or not _KEY_ID.fullmatch(key_id):
				raise ValueError("Service-token key IDs must be safe identifiers")
			value = key.encode("utf-8") if isinstance(key, str) else key
			if not isinstance(value, bytes) or len(value) < 32:
				raise ValueError("Service-token keys must contain at least 32 bytes")
			normalized_keys[key_id] = value
		if not isinstance(clients, Mapping) or not clients or any(
			not isinstance(policy, ServiceClientPolicy) or client_id != policy.client_id
			for client_id, policy in clients.items()
		):
			raise ValueError("clients must map client IDs to matching policies")
		if revocation_checker is not None and not callable(revocation_checker):
			raise TypeError("revocation_checker must be callable")
		if os.environ.get("PAMHA_ENVIRONMENT") == "production" and revocation_checker is None:
			raise ValueError("Production service tokens require a shared revocation checker")
		self.issuer = issuer
		self.audience = audience
		self.active_key_id = active_key_id
		self.keys = MappingProxyType(normalized_keys)
		self.clients = MappingProxyType(dict(clients))
		self.max_lifetime_seconds = max_lifetime_seconds
		self.revocation_checker = revocation_checker

	def issue_token(
		self,
		client_id: str,
		tenant_id: str,
		scopes: frozenset[str],
		*,
		lifetime_seconds: int = 120,
	) -> str:
		policy = self.clients.get(client_id)
		if policy is None or tenant_id not in policy.allowed_tenants:
			raise PermissionError("Service client is not authorized for this tenant")
		if not isinstance(scopes, frozenset) or not scopes or not scopes.issubset(
			policy.allowed_scopes,
		):
			raise PermissionError("Requested service scopes exceed the client policy")
		if (
			isinstance(lifetime_seconds, bool)
			or not isinstance(lifetime_seconds, int)
			or not 1 <= lifetime_seconds <= self.max_lifetime_seconds
		):
			raise ValueError("lifetime_seconds is outside the configured limit")
		now = int(time.time())
		return jwt.encode(
			{
				"iss": self.issuer,
				"aud": self.audience,
				"sub": client_id,
				"client_id": client_id,
				"tenant_id": tenant_id,
				"scope": " ".join(sorted(scopes)),
				"roles": sorted(policy.roles),
				"token_use": "service",
				"jti": os.urandom(16).hex(),
				"iat": now,
				"exp": now + lifetime_seconds,
			},
			self.keys[self.active_key_id],
			algorithm="HS256",
			headers={"kid": self.active_key_id},
		)

	def authenticate(self, token: str) -> TenantPrincipal:
		if not isinstance(token, str) or not token:
			raise PermissionError("Invalid service bearer token")
		try:
			header = jwt.get_unverified_header(token)
			key_id = header.get("kid")
			if (
				header.get("alg") != "HS256"
				or not isinstance(key_id, str)
				or key_id not in self.keys
			):
				raise PermissionError("Service token uses an untrusted signing key")
			claims = jwt.decode(
				token,
				self.keys[key_id],
				algorithms=["HS256"],
				issuer=self.issuer,
				audience=self.audience,
				leeway=30,
				options={"require": [
					"iss", "aud", "sub", "client_id", "tenant_id",
					"scope", "roles", "token_use", "jti", "iat", "exp",
				]},
			)
		except PermissionError:
			raise
		except PyJWTError as error:
			raise PermissionError("Invalid service bearer token") from error
		client_id = claims.get("client_id")
		policy = self.clients.get(client_id)
		tenant_id = claims.get("tenant_id")
		issued_at, expires_at = claims.get("iat"), claims.get("exp")
		if (
			policy is None
			or claims.get("sub") != client_id
			or claims.get("token_use") != "service"
			or not isinstance(tenant_id, str)
			or tenant_id not in policy.allowed_tenants
			or isinstance(issued_at, bool)
			or not isinstance(issued_at, int)
			or isinstance(expires_at, bool)
			or not isinstance(expires_at, int)
			or expires_at <= issued_at
			or expires_at - issued_at > self.max_lifetime_seconds
		):
			raise PermissionError("Service token claims violate the client policy")
		raw_scopes = claims.get("scope")
		if not isinstance(raw_scopes, str):
			raise PermissionError("Service token scopes are invalid")
		scopes = frozenset(item for item in raw_scopes.split() if item)
		if not scopes or not scopes.issubset(policy.allowed_scopes):
			raise PermissionError("Service token scopes violate the client policy")
		raw_roles = claims.get("roles")
		if not isinstance(raw_roles, list) or not all(
			isinstance(role, str) and role in policy.roles for role in raw_roles
		):
			raise PermissionError("Service token roles violate the client policy")
		if self.revocation_checker is not None:
			try:
				revoked = self.revocation_checker(claims)
			except Exception as error:
				raise ServiceAuthenticationUnavailable(
					"Service token revocation could not be checked",
				) from error
			if type(revoked) is not bool or revoked:
				if type(revoked) is not bool:
					raise ServiceAuthenticationUnavailable(
						"Service token revocation checker returned an invalid result",
					)
				raise PermissionError("Service token is revoked")
		return TenantPrincipal(
			tenant_id=tenant_id,
			subject=f"service:{client_id}",
			scopes=scopes,
			roles=frozenset(raw_roles),
		)

	def __call__(self, token: str) -> TenantPrincipal:
		return self.authenticate(token)


def _validated_mapping(
	value: Mapping[str, str] | None,
	name: str,
) -> dict[str, str]:
	if value is None:
		return {}
	if not isinstance(value, Mapping) or any(
		not isinstance(key, str) or not key.strip()
		or not isinstance(item, str) or not item.strip()
		for key, item in value.items()
	):
		raise ValueError(f"{name} must map non-empty strings to non-empty strings")
	return dict(value)


def _claim_values(value: Any, mapping: Mapping[str, str]) -> frozenset[str]:
	if isinstance(value, str):
		items = value.split()
	elif isinstance(value, (list, tuple, set, frozenset)) and all(
		isinstance(item, str) and item.strip() for item in value
	):
		items = list(value)
	else:
		raise PermissionError("Host identity contains invalid authorization claims")
	if any(not isinstance(item, str) or not item.strip() for item in items):
		raise PermissionError("Host identity contains invalid authorization claims")
	mapped = frozenset(mapping.get(item, item) for item in items if not mapping or item in mapping)
	return mapped


__all__ = [
	"HostIdentityMapper",
	"HostPlatformAuthenticator",
	"HostTokenVerifier",
	"PseudonymousSubjectMapper",
	"ServiceClientPolicy",
	"ServiceAuthenticationUnavailable",
	"ServiceTokenAuthenticator",
	"SubjectPseudonymizer",
]
