from __future__ import annotations

import importlib
import json
import os
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import jwt
from jwt import PyJWKClient
from jwt.exceptions import PyJWTError

from ..timeouts import current_request_deadline, remaining_timeout

if TYPE_CHECKING:
	from ..inference.security import Principal
	from ..integration import TenantPrincipal


TokenRevocationChecker = Callable[[Mapping[str, Any]], bool]
TOKEN_REVOCATION_CHECKER_FACTORY_ENV = "PAMHA_TOKEN_REVOCATION_CHECKER_FACTORY"


def load_shared_token_revocation_checker() -> TokenRevocationChecker:
	"""Load the deployment's shared revocation checker factory from trusted config."""
	factory_path = os.environ.get(TOKEN_REVOCATION_CHECKER_FACTORY_ENV, "")
	module_name, separator, factory_name = factory_path.partition(":")
	if not separator or not module_name.strip() or not factory_name.strip():
		raise RuntimeError(
			f"{TOKEN_REVOCATION_CHECKER_FACTORY_ENV} must be set to module:factory")
	try:
		module = importlib.import_module(module_name)
	except ImportError as exc:
		raise RuntimeError("Unable to import the configured token revocation provider") from exc
	factory = getattr(module, factory_name, None)
	if not callable(factory):
		raise TypeError("Configured token revocation provider factory is not callable")
	checker = factory()
	if not callable(checker):
		raise TypeError("Token revocation provider factory did not return a callable checker")
	return checker


@dataclass(frozen=True)
class CognitoIdentity:
	tenant_id: str
	subject: str
	roles: frozenset[str]
	scopes: frozenset[str]
	mfa_verified: bool
	auth_time: int

	def as_tenant_principal(self) -> TenantPrincipal:
		from ..integration import TenantPrincipal

		return TenantPrincipal(
			tenant_id=self.tenant_id,
			subject=self.subject,
			scopes=self.scopes,
			roles=self.roles,
			mfa_verified=self.mfa_verified,
		)

	def as_inference_principal(self) -> Principal:
		from ..inference.security import Principal

		values = tuple(sorted(self.scopes))
		return Principal(
			tenant_id=self.tenant_id,
			subject=self.subject,
			roles=tuple(sorted(self.roles)),
			permissions=values,
			scopes=values,
			mfa_verified=self.mfa_verified,
		)


class CognitoAuthenticator:
	"""Validates Cognito access tokens and maps trusted claims to PAMHA identities."""

	def __init__(
		self,
		*,
		region: str,
		user_pool_id: str,
		app_client_ids: set[str] | frozenset[str],
		tenant_claim: str = "custom:tenant_id",
		roles_claim: str = "cognito:groups",
		scopes_claim: str = "scope",
		mfa_claim: str = "amr",
		mfa_values: set[str] | frozenset[str] = frozenset({"mfa"}),
		role_mapping: Mapping[str, str] | None = None,
		mfa_required_roles: set[str] | frozenset[str] = frozenset({
			"admin", "clinical-admin", "security-admin",
			"Data Compliance Officer", "Approved Mental Health Professional",
			"Chief Executive Officer",
		}),
		mfa_required_scopes: set[str] | frozenset[str] = frozenset({
			"credentials:issue", "admin:write", "admin:delete",
		}),
		api_audience: str | None = None,
		max_token_lifetime_seconds: int = 300,
		max_mfa_age_seconds: int = 300,
		revocation_checker: TokenRevocationChecker | None = None,
		_jwks_client: Any | None = None,
	):
		if os.environ.get("PAMHA_ENVIRONMENT") == "production" and revocation_checker is None:
			raise RuntimeError(
				"Production Cognito authentication requires a shared token revocation checker")
		if not re.fullmatch(r"[a-z]{2}(?:-gov)?-[a-z]+-\d", region):
			raise ValueError("region must be an AWS Region identifier")
		if not isinstance(user_pool_id, str) or not user_pool_id.startswith(f"{region}_"):
			raise ValueError("user_pool_id must belong to the configured AWS Region")
		if not isinstance(app_client_ids, (set, frozenset)) or not app_client_ids or any(
			not isinstance(value, str) or not value.strip() for value in app_client_ids
		):
			raise ValueError("At least one valid Cognito app client ID is required")
		for name, value in (
			("tenant_claim", tenant_claim),
			("roles_claim", roles_claim),
			("scopes_claim", scopes_claim),
			("mfa_claim", mfa_claim),
		):
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{name} must be a non-empty claim name")
		if not isinstance(max_token_lifetime_seconds, int) or not 1 <= max_token_lifetime_seconds <= 300:
			raise ValueError("max_token_lifetime_seconds must be between 1 and 300")
		if not isinstance(max_mfa_age_seconds, int) or not 1 <= max_mfa_age_seconds <= 300:
			raise ValueError("max_mfa_age_seconds must be between 1 and 300")
		if not isinstance(mfa_values, (set, frozenset)) or not mfa_values or any(
			not isinstance(value, str) or not value.strip() for value in mfa_values
		):
			raise ValueError("mfa_values must contain at least one non-empty string")
		if api_audience is not None and (not isinstance(api_audience, str) or not api_audience.strip()):
			raise ValueError("api_audience must be a non-empty string when configured")
		mapped_roles = dict(role_mapping or {})
		if any(
			not isinstance(source, str) or not source.strip()
			or not isinstance(target, str) or not target.strip()
			for source, target in mapped_roles.items()
		):
			raise ValueError("role_mapping must map non-empty group names to role names")
		self.issuer = f"https://cognito-idp.{region}.amazonaws.com/{user_pool_id}"
		self.app_client_ids = frozenset(app_client_ids)
		self.tenant_claim = tenant_claim
		self.roles_claim = roles_claim
		self.scopes_claim = scopes_claim
		self.mfa_claim = mfa_claim
		self.mfa_values = frozenset(value.casefold() for value in mfa_values)
		self.role_mapping = mapped_roles
		self.mfa_required_roles = frozenset(mfa_required_roles)
		self.mfa_required_scopes = frozenset(mfa_required_scopes)
		self.api_audience = api_audience
		self.max_token_lifetime_seconds = max_token_lifetime_seconds
		self.max_mfa_age_seconds = max_mfa_age_seconds
		self.revocation_checker = revocation_checker
		jwks_uri = f"{self.issuer}/.well-known/jwks.json"
		self._jwks_client = _jwks_client or PyJWKClient(
			jwks_uri,
			cache_keys=True,
			timeout=5,
		)
		self._jwks_timeout_lock = threading.Lock()

	@classmethod
	def from_environment(
		cls, *, revocation_checker: TokenRevocationChecker | None = None,
	) -> CognitoAuthenticator:
		required = {
			"region": os.environ.get("PAMHA_COGNITO_REGION"),
			"user_pool_id": os.environ.get("PAMHA_COGNITO_USER_POOL_ID"),
			"app_client_id": os.environ.get("PAMHA_COGNITO_APP_CLIENT_ID"),
		}
		missing = [name for name, value in required.items() if not value]
		if missing:
			raise RuntimeError(
				"Missing Cognito configuration: " + ", ".join(sorted(missing)))
		role_mapping_text = os.environ.get("PAMHA_COGNITO_ROLE_MAPPING", "{}")
		try:
			role_mapping = json.loads(role_mapping_text)
		except json.JSONDecodeError as exc:
			raise ValueError("PAMHA_COGNITO_ROLE_MAPPING must be a JSON object") from exc
		if not isinstance(role_mapping, dict):
			raise TypeError("PAMHA_COGNITO_ROLE_MAPPING must be a JSON object")
		mfa_values = {
			value.strip()
			for value in os.environ.get("PAMHA_COGNITO_MFA_VALUES", "mfa").split(",")
			if value.strip()
		}
		return cls(
			region=required["region"],
			user_pool_id=required["user_pool_id"],
			app_client_ids={required["app_client_id"]},
			tenant_claim=os.environ.get(
				"PAMHA_COGNITO_TENANT_CLAIM", "custom:tenant_id"),
			roles_claim=os.environ.get(
				"PAMHA_COGNITO_ROLES_CLAIM", "cognito:groups"),
			scopes_claim=os.environ.get("PAMHA_COGNITO_SCOPES_CLAIM", "scope"),
			mfa_claim=os.environ.get("PAMHA_COGNITO_MFA_CLAIM", "amr"),
			mfa_values=mfa_values,
			role_mapping=role_mapping,
			api_audience=os.environ.get("PAMHA_COGNITO_API_AUDIENCE"),
			max_token_lifetime_seconds=int(
				os.environ.get("PAMHA_COGNITO_MAX_TOKEN_LIFETIME_SECONDS", "300")),
			max_mfa_age_seconds=int(
				os.environ.get("PAMHA_COGNITO_MAX_MFA_AGE_SECONDS", "300")),
			revocation_checker=revocation_checker,
		)

	def authenticate(self, access_token: str) -> CognitoIdentity:
		if not isinstance(access_token, str) or not access_token:
			raise PermissionError("Invalid bearer token")
		try:
			signing_key = self._get_signing_key(access_token)
			claims = jwt.decode(
				access_token,
				signing_key.key,
				algorithms=["RS256"],
				issuer=self.issuer,
				options={
					"require": [
						"exp", "iat", "iss", "sub", "client_id", "token_use",
						"jti", "auth_time",
					],
					"verify_aud": False,
				},
			)
		except PyJWTError as exc:
			raise PermissionError("Invalid bearer token") from exc
		except (OSError, TimeoutError) as exc:
			raise PermissionError("Identity provider key service is unavailable") from exc

		if claims.get("token_use") != "access":
			raise PermissionError("A Cognito access token is required")
		if claims.get("client_id") not in self.app_client_ids:
			raise PermissionError("Token was issued to an untrusted app client")
		if self.api_audience is not None:
			audience = claims.get("aud")
			audiences = [audience] if isinstance(audience, str) else audience
			if not isinstance(audiences, list) or self.api_audience not in audiences:
				raise PermissionError("Token was not issued for this API")
		token_id = claims.get("jti")
		origin_token_id = claims.get("origin_jti")
		if (
			not isinstance(token_id, str) or not token_id.strip()
			or origin_token_id is not None
			and (not isinstance(origin_token_id, str) or not origin_token_id.strip())
		):
			raise PermissionError("Token contains invalid revocation identifiers")

		issued_at = claims.get("iat")
		expires_at = claims.get("exp")
		if (
			isinstance(issued_at, bool) or not isinstance(issued_at, int)
			or isinstance(expires_at, bool) or not isinstance(expires_at, int)
			or expires_at <= issued_at
			or expires_at - issued_at > self.max_token_lifetime_seconds
		):
			raise PermissionError("Token lifetime exceeds the configured maximum")
		auth_time = claims.get("auth_time")
		if (
			isinstance(auth_time, bool) or not isinstance(auth_time, int)
			or auth_time > int(time.time()) + 30
		):
			raise PermissionError("Token contains an invalid authentication time")
		if self.revocation_checker is not None:
			revoked = self.revocation_checker(claims)
			if type(revoked) is not bool:
				raise PermissionError("Token revocation status could not be verified")
			if revoked:
				raise PermissionError("Token has been revoked")

		tenant_id = claims.get(self.tenant_claim)
		subject = claims.get("sub")
		if not isinstance(tenant_id, str) or not tenant_id.strip():
			raise PermissionError("Token does not contain a valid tenant identity")
		if not isinstance(subject, str) or not subject.strip():
			raise PermissionError("Token does not contain a valid subject")

		raw_roles = claims.get(self.roles_claim, [])
		if not isinstance(raw_roles, list) or any(
			not isinstance(role, str) or not role.strip() for role in raw_roles
		):
			raise PermissionError("Token contains invalid role claims")
		roles = frozenset(self.role_mapping.get(role, role) for role in raw_roles)

		raw_scopes = claims.get(self.scopes_claim, "")
		if isinstance(raw_scopes, str):
			scopes = frozenset(scope for scope in raw_scopes.split() if scope)
		elif isinstance(raw_scopes, list) and all(
			isinstance(scope, str) and scope.strip() for scope in raw_scopes
		):
			scopes = frozenset(raw_scopes)
		else:
			raise PermissionError("Token contains invalid scope claims")

		raw_mfa = claims.get(self.mfa_claim, [])
		if isinstance(raw_mfa, str):
			mfa_values = {raw_mfa.casefold()}
		elif isinstance(raw_mfa, list) and all(isinstance(item, str) for item in raw_mfa):
			mfa_values = {item.casefold() for item in raw_mfa}
		else:
			mfa_values = set()
		mfa_verified = bool(self.mfa_values.intersection(mfa_values))
		if (
			self.mfa_required_roles.intersection(roles)
			or self.mfa_required_scopes.intersection(scopes)
		):
			if not mfa_verified:
				raise PermissionError("MFA evidence is required for this identity")
			if int(time.time()) - auth_time > self.max_mfa_age_seconds:
				raise PermissionError("Recent MFA authentication is required for this identity")

		return CognitoIdentity(
			tenant_id=tenant_id,
			subject=subject,
			roles=roles,
			scopes=scopes,
			mfa_verified=mfa_verified,
			auth_time=auth_time,
		)

	def _get_signing_key(self, access_token: str) -> Any:
		deadline = current_request_deadline()
		if deadline is None:
			return self._jwks_client.get_signing_key_from_jwt(access_token)
		with self._jwks_timeout_lock:
			timeout = getattr(self._jwks_client, "timeout", None)
			if (
				isinstance(timeout, bool)
				or not isinstance(timeout, (int, float))
				or timeout <= 0
			):
				raise TimeoutError(
					"JWKS provider cannot honor the active request deadline",
				)
			original_timeout = timeout
			self._jwks_client.timeout = remaining_timeout(
				original_timeout, deadline=deadline,
			)
			try:
				return self._jwks_client.get_signing_key_from_jwt(access_token)
			finally:
				self._jwks_client.timeout = original_timeout

	def authenticate_tenant(self, access_token: str) -> TenantPrincipal:
		return self.authenticate(access_token).as_tenant_principal()

	def authenticate_inference(self, access_token: str) -> Principal:
		return self.authenticate(access_token).as_inference_principal()


__all__ = [
	"TOKEN_REVOCATION_CHECKER_FACTORY_ENV",
	"CognitoAuthenticator",
	"CognitoIdentity",
	"TokenRevocationChecker",
	"load_shared_token_revocation_checker",
]
