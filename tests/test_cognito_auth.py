from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from pamha_core.auth.cognito import (
	TOKEN_REVOCATION_CHECKER_FACTORY_ENV,
	CognitoAuthenticator,
	load_shared_token_revocation_checker,
)
from pamha_core.inference.security import Principal
from pamha_core.integration import TenantPrincipal
from pamha_core.timeouts import request_deadline_scope

ISSUER = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_testpool"
CLIENT_ID = "test-client"


class FakeJwksClient:
	def __init__(self, public_key):
		self.public_key = public_key
		self.timeout = 5
		self.timeouts = []

	def get_signing_key_from_jwt(self, _token):
		self.timeouts.append(self.timeout)
		return SimpleNamespace(key=self.public_key)


@pytest.fixture
def key_pair():
	private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
	return private_key, private_key.public_key()


def _auth(public_key, **overrides):
	values = {
		"region": "us-east-1",
		"user_pool_id": "us-east-1_testpool",
		"app_client_ids": {CLIENT_ID},
		"tenant_claim": "tenant_id",
		"role_mapping": {"dataset-compliance": "Data Compliance Officer"},
		"_jwks_client": FakeJwksClient(public_key),
	}
	values.update(overrides)
	return CognitoAuthenticator(**values)


def _token(private_key, **overrides):
	now = int(datetime.now(timezone.utc).timestamp())
	claims = {
		"iss": ISSUER,
		"sub": "cognito-user-subject",
		"client_id": CLIENT_ID,
		"token_use": "access",
		"tenant_id": "tenant-a",
		"cognito:groups": ["dataset-compliance", "inference-service"],
		"scope": "assessments:submit inference:generate",
		"amr": ["pwd", "mfa"],
		"auth_time": now,
		"iat": now,
		"exp": now + 240,
		"jti": "access-token-id",
		"origin_jti": "refresh-token-id",
	}
	claims.update(overrides)
	return jwt.encode(claims, private_key, algorithm="RS256")


def test_cognito_access_token_maps_verified_claims_to_api_principals(key_pair):
	private_key, public_key = key_pair
	authenticator = _auth(public_key)

	identity = authenticator.authenticate(_token(private_key))

	assert identity.tenant_id == "tenant-a"
	assert identity.subject == "cognito-user-subject"
	assert identity.roles == frozenset({
		"Data Compliance Officer", "inference-service",
	})
	assert identity.scopes == frozenset({
		"assessments:submit", "inference:generate",
	})
	assert identity.mfa_verified
	assert identity.auth_time > 0
	tenant_principal = identity.as_tenant_principal()
	assert isinstance(tenant_principal, TenantPrincipal)
	assert tenant_principal.roles == identity.roles
	assert tenant_principal.mfa_verified
	inference_principal = identity.as_inference_principal()
	assert isinstance(inference_principal, Principal)
	assert inference_principal.permissions == tuple(sorted(identity.scopes))


def test_cognito_jwks_timeout_is_limited_by_active_request_deadline(key_pair):
	private_key, public_key = key_pair
	jwks_client = FakeJwksClient(public_key)
	authenticator = _auth(public_key, _jwks_client=jwks_client)
	deadline = time.monotonic() + 0.2

	with request_deadline_scope(deadline):
		authenticator.authenticate(_token(private_key))

	assert 0 < jwks_client.timeouts[0] <= 0.200001
	assert jwks_client.timeout == 5


@pytest.mark.parametrize(
	"claims, message",
	[
		({"token_use": "id"}, "access token"),
		({"client_id": "untrusted-client"}, "app client"),
		({"iss": "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_other"}, "Invalid bearer"),
		({"tenant_id": ""}, "tenant identity"),
		({"jti": 42}, "Invalid bearer"),
		({"origin_jti": []}, "revocation identifiers"),
		({"exp": 0}, "Invalid bearer"),
		({"exp": int(datetime.now(timezone.utc).timestamp()) + 600}, "lifetime"),
	],
)
def test_cognito_authenticator_rejects_invalid_tokens(key_pair, claims, message):
	private_key, public_key = key_pair
	authenticator = _auth(public_key)

	with pytest.raises(PermissionError, match=message):
		authenticator.authenticate(_token(private_key, **claims))


def test_cognito_authenticator_rejects_wrong_algorithm(key_pair):
	_private_key, public_key = key_pair
	token = jwt.encode(
		{
			"iss": ISSUER,
			"sub": "subject",
			"client_id": CLIENT_ID,
			"token_use": "access",
			"tenant_id": "tenant-a",
			"iat": int(datetime.now(timezone.utc).timestamp()),
			"exp": int((datetime.now(timezone.utc) + timedelta(minutes=2)).timestamp()),
			"auth_time": int(datetime.now(timezone.utc).timestamp()),
			"jti": "token-id",
		},
		"untrusted-service-signing-secret-32b",
		algorithm="HS256",
	)

	with pytest.raises(PermissionError, match="Invalid bearer"):
		_auth(public_key).authenticate(token)


@pytest.mark.parametrize(
	"claims",
	[
		{"amr": ["pwd"]},
		{"amr": ["pwd", "mfa"], "auth_time": 1},
	],
)
def test_cognito_privileged_roles_require_recent_provider_mfa(key_pair, claims):
	private_key, public_key = key_pair
	authenticator = _auth(public_key)

	with pytest.raises(PermissionError, match="MFA"):
		authenticator.authenticate(_token(
			private_key,
			**{"cognito:groups": ["security-admin"], **claims},
		))


def test_cognito_authenticator_checks_revocation_callback(key_pair):
	private_key, public_key = key_pair
	seen = []
	authenticator = _auth(
		public_key,
		revocation_checker=lambda claims: seen.append(claims["origin_jti"]) or True,
	)

	with pytest.raises(PermissionError, match="revoked"):
		authenticator.authenticate(_token(private_key))
	assert seen == ["refresh-token-id"]


def test_cognito_authenticator_rejects_expired_token_without_clock_skew_grace(key_pair):
	private_key, public_key = key_pair
	expired_at = int(datetime.now(timezone.utc).timestamp()) - 1

	with pytest.raises(PermissionError, match="Invalid bearer"):
		_auth(public_key).authenticate(_token(private_key, exp=expired_at))


@pytest.mark.parametrize("audience", [None, "untrusted-audience"])
def test_cognito_authenticator_requires_configured_api_audience(key_pair, audience):
	private_key, public_key = key_pair
	authenticator = _auth(public_key, api_audience="pamha-api")
	token_audiences = {} if audience is None else {"aud": audience}

	with pytest.raises(PermissionError, match="issued for this API"):
		authenticator.authenticate(_token(private_key, **token_audiences))


def test_cognito_authenticator_accepts_configured_api_audience(key_pair):
	private_key, public_key = key_pair
	authenticator = _auth(public_key, api_audience="pamha-api")

	identity = authenticator.authenticate(_token(private_key, aud="pamha-api"))

	assert identity.subject == "cognito-user-subject"


def test_cognito_authenticator_fails_closed_on_invalid_revocation_result(key_pair):
	private_key, public_key = key_pair
	authenticator = _auth(public_key, revocation_checker=lambda _claims: None)

	with pytest.raises(PermissionError, match="revocation status"):
		authenticator.authenticate(_token(private_key))


def test_shared_revocation_checker_factory_is_loaded_from_trusted_configuration(
	monkeypatch,
):
	import sys
	from types import ModuleType

	checker = lambda _claims: False
	module = ModuleType("test_shared_revocation_provider")
	module.create_checker = lambda: checker
	monkeypatch.setitem(sys.modules, module.__name__, module)
	monkeypatch.setenv(
		TOKEN_REVOCATION_CHECKER_FACTORY_ENV,
		f"{module.__name__}:create_checker",
	)

	assert load_shared_token_revocation_checker() is checker


def test_shared_revocation_checker_requires_provider_configuration(monkeypatch):
	monkeypatch.delenv(TOKEN_REVOCATION_CHECKER_FACTORY_ENV, raising=False)

	with pytest.raises(RuntimeError, match="must be set"):
		load_shared_token_revocation_checker()


def test_cognito_authenticator_requires_complete_environment_credentials(monkeypatch):
	for name in (
		"PAMHA_COGNITO_REGION",
		"PAMHA_COGNITO_USER_POOL_ID",
		"PAMHA_COGNITO_APP_CLIENT_ID",
	):
		monkeypatch.delenv(name, raising=False)

	with pytest.raises(RuntimeError, match="Missing Cognito configuration"):
		CognitoAuthenticator.from_environment()


def test_production_cognito_authenticator_requires_revocation_checker(
	key_pair, monkeypatch,
):
	_, public_key = key_pair
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")

	with pytest.raises(RuntimeError, match="shared token revocation checker"):
		_auth(public_key)


def test_cognito_dataset_approver_role_requires_recent_mfa(key_pair):
	private_key, public_key = key_pair
	authenticator = _auth(public_key)

	with pytest.raises(PermissionError, match="MFA"):
		authenticator.authenticate(_token(
			private_key,
			**{"cognito:groups": ["dataset-compliance"], "amr": ["pwd"]},
		))

	with pytest.raises(PermissionError, match="Recent MFA"):
		authenticator.authenticate(_token(
			private_key,
			**{
				"cognito:groups": ["dataset-compliance"],
				"auth_time": int(datetime.now(timezone.utc).timestamp()) - 301,
			},
		))
