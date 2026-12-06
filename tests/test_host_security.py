from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest

from pamha_core.consent import (
	ConsentStatus,
	ConsentVerificationUnavailable,
	HostConsentRecord,
	HostConsentVerifier,
)
from pamha_core.identity import (
	HostIdentityMapper,
	HostPlatformAuthenticator,
	PseudonymousSubjectMapper,
	ServiceAuthenticationUnavailable,
	ServiceClientPolicy,
	ServiceTokenAuthenticator,
)
from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.contracts import (
	EngineRequestContext,
	authorize_engine_context,
)
from pamha_core.security_audit import (
	PostgresSecurityAuditSink,
	SecurityAuditEvent,
)

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)
KEY = b"k" * 32


def _subject_mapper():
	return PseudonymousSubjectMapper({"key-1": KEY}, active_key_id="key-1")


def test_host_identity_is_tenant_scoped_mapped_and_pseudonymous():
	mapper = HostIdentityMapper(
		_subject_mapper(),
		tenant_mapping={"host-tenant": "pamha-tenant"},
		scope_mapping={"host:emotion": "emotion:interpret"},
		role_mapping={"host-clinician": "clinician"},
	)
	authenticator = HostPlatformAuthenticator(
		SimpleNamespace(verify=lambda token: {
			"tenant_id": "host-tenant",
			"sub": "host-user-17",
			"scope": "host:emotion unrecognized",
			"roles": ["host-clinician"],
			"mfa_verified": True,
		}),
		mapper,
		namespace="peptok",
	)

	principal = authenticator("verified-token")

	assert principal.tenant_id == "pamha-tenant"
	assert principal.subject.startswith("psn:v1:key-1:")
	assert "host-user-17" not in principal.subject
	assert principal.scopes == frozenset({"emotion:interpret"})
	assert principal.roles == frozenset({"clinician"})
	assert principal.mfa_verified
	assert _subject_mapper().pseudonymize(
		"pamha-tenant", "host-user-17", namespace="enterprise",
	) != principal.subject
	with pytest.raises(PermissionError, match="not mapped"):
		mapper.map_verified_claims(
			{"tenant_id": "other", "sub": "user-1"}, namespace="peptok",
		)


def test_pseudonymization_rejects_weak_key_material():
	with pytest.raises(ValueError, match="32 bytes"):
		PseudonymousSubjectMapper({"weak": b"short"}, active_key_id="weak")


def test_hosted_engine_context_rejects_non_pseudonymous_subjects(monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "staging")
	principal = TenantPrincipal(
		tenant_id="tenant-a",
		subject="service:peptok",
		scopes=frozenset({"emotion:interpret"}),
	)
	with pytest.raises(ValueError, match="pseudonymous"):
		EngineRequestContext(
			principal=principal,
			request_id="request-1",
			purpose="pamha.emotion",
			subject_ref="host-user-17",
			consent_ref="consent-1",
		)
	valid_subject = _subject_mapper().pseudonymize(
		"tenant-a", "host-user-17", namespace="peptok",
	)
	context = EngineRequestContext(
		principal=principal,
		request_id="request-2",
		purpose="pamha.emotion",
		subject_ref=valid_subject,
		consent_ref="consent-1",
	)
	assert context.subject_ref == valid_subject


def test_hosted_subject_operations_require_host_authoritative_consent(monkeypatch):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")
	principal = TenantPrincipal(
		tenant_id="tenant-a",
		subject="service:peptok",
		scopes=frozenset({"emotion:interpret"}),
	)
	context = EngineRequestContext(
		principal=principal,
		request_id="request-3",
		purpose="pamha.emotion",
		subject_ref=_subject_mapper().pseudonymize(
			"tenant-a", "host-user-17", namespace="peptok",
		),
		consent_ref="consent-1",
	)

	with pytest.raises(ConsentVerificationUnavailable, match="authoritative"):
		authorize_engine_context(
			context,
			"emotion:interpret",
			SimpleNamespace(is_authorized=lambda *args: True),
		)


def _service_authenticator(revocation_checker=None):
	policy = ServiceClientPolicy(
		client_id="peptok-service",
		allowed_tenants=frozenset({"tenant-a"}),
		allowed_scopes=frozenset({"emotion:interpret", "state:snapshot:read"}),
		roles=frozenset({"integration"}),
	)
	return ServiceTokenAuthenticator(
		issuer="pamha-test",
		audience="pamha-api",
		keys={"key-1": KEY},
		active_key_id="key-1",
		clients={policy.client_id: policy},
		revocation_checker=revocation_checker,
	)


def test_service_authentication_enforces_client_tenant_and_scope_policy():
	authenticator = _service_authenticator(lambda claims: False)
	token = authenticator.issue_token(
		"peptok-service",
		"tenant-a",
		frozenset({"emotion:interpret"}),
	)

	principal = authenticator.authenticate(token)

	assert principal.tenant_id == "tenant-a"
	assert principal.subject == "service:peptok-service"
	assert principal.scopes == frozenset({"emotion:interpret"})
	with pytest.raises(PermissionError, match="tenant"):
		authenticator.issue_token(
			"peptok-service", "tenant-b", frozenset({"emotion:interpret"}),
		)
	with pytest.raises(PermissionError, match="scopes"):
		authenticator.issue_token(
			"peptok-service", "tenant-a", frozenset({"platform:admin"}),
		)
	revoked_authenticator = _service_authenticator(lambda claims: True)
	revoked_token = revoked_authenticator.issue_token(
		"peptok-service", "tenant-a", frozenset({"emotion:interpret"}),
	)
	with pytest.raises(PermissionError, match="revoked"):
		revoked_authenticator.authenticate(revoked_token)


def test_service_authentication_fails_closed_when_revocation_is_unavailable():
	authenticator = _service_authenticator(
		lambda claims: (_ for _ in ()).throw(RuntimeError("revocation backend offline")),
	)
	token = authenticator.issue_token(
		"peptok-service", "tenant-a", frozenset({"emotion:interpret"}),
	)

	with pytest.raises(ServiceAuthenticationUnavailable, match="revocation"):
		authenticator.authenticate(token)


def test_service_authentication_rotates_signing_keys_with_overlap():
	policy = ServiceClientPolicy(
		client_id="peptok-service",
		allowed_tenants=frozenset({"tenant-a"}),
		allowed_scopes=frozenset({"emotion:interpret"}),
	)
	revocation_checker = lambda _claims: False
	old_authenticator = ServiceTokenAuthenticator(
		issuer="pamha-test",
		audience="pamha-api",
		keys={"key-1": KEY},
		active_key_id="key-1",
		clients={policy.client_id: policy},
		revocation_checker=revocation_checker,
	)
	old_token = old_authenticator.issue_token(
		"peptok-service", "tenant-a", frozenset({"emotion:interpret"}),
	)

	overlap_authenticator = ServiceTokenAuthenticator(
		issuer="pamha-test",
		audience="pamha-api",
		keys={"key-1": KEY, "key-2": b"n" * 32},
		active_key_id="key-2",
		clients={policy.client_id: policy},
		revocation_checker=revocation_checker,
	)
	new_token = overlap_authenticator.issue_token(
		"peptok-service", "tenant-a", frozenset({"emotion:interpret"}),
	)
	assert jwt.get_unverified_header(new_token)["kid"] == "key-2"
	assert overlap_authenticator.authenticate(old_token).tenant_id == "tenant-a"
	assert overlap_authenticator.authenticate(new_token).tenant_id == "tenant-a"

	retired_authenticator = ServiceTokenAuthenticator(
		issuer="pamha-test",
		audience="pamha-api",
		keys={"key-2": b"n" * 32},
		active_key_id="key-2",
		clients={policy.client_id: policy},
		revocation_checker=revocation_checker,
	)
	assert retired_authenticator.authenticate(new_token).tenant_id == "tenant-a"
	with pytest.raises(PermissionError, match="untrusted signing key"):
		retired_authenticator.authenticate(old_token)


@pytest.mark.parametrize(
	"claim_changes, message",
	[
		({"iss": "untrusted-issuer"}, "bearer"),
		({"aud": "untrusted-audience"}, "bearer"),
		({"exp": "expired"}, "client policy"),
	],
)
def test_service_authentication_rejects_invalid_issuer_audience_and_expiry(
	claim_changes,
	message,
):
	authenticator = _service_authenticator(lambda claims: False)
	now = int(datetime.now(timezone.utc).timestamp())
	claims = {
		"iss": "pamha-test",
		"aud": "pamha-api",
		"sub": "peptok-service",
		"client_id": "peptok-service",
		"tenant_id": "tenant-a",
		"scope": "emotion:interpret",
		"roles": ["integration"],
		"token_use": "service",
		"jti": "fixed-test-token-id",
		"iat": now,
		"exp": now + 120,
	}
	claims.update(claim_changes)
	if claims["exp"] == "expired":
		claims["exp"] = now - 1
	token = jwt.encode(claims, KEY, algorithm="HS256", headers={"kid": "key-1"})

	with pytest.raises(PermissionError, match=message):
		authenticator.authenticate(token)


def test_service_authentication_rejects_tampered_signature():
	authenticator = _service_authenticator(lambda claims: False)
	token = authenticator.issue_token(
		"peptok-service",
		"tenant-a",
		frozenset({"emotion:interpret"}),
	)

	with pytest.raises(PermissionError, match="bearer"):
		authenticator.authenticate(token[:-1] + ("A" if token[-1] != "A" else "B"))


class ConsentProvider:
	def __init__(self, record):
		self.record = record

	def lookup(self, tenant_id, subject_ref, consent_ref, purpose):
		return self.record


def _consent_record(**changes):
	values = {
		"tenant_id": "tenant-a",
		"subject_ref": "psn:v1:key-1:abc",
		"consent_ref": "consent-1",
		"purpose": "pamha.emotion",
		"status": ConsentStatus.ACTIVE,
		"granted_at": NOW - timedelta(days=1),
		"expires_at": NOW + timedelta(days=1),
	}
	values.update(changes)
	return HostConsentRecord(**values)


def test_host_consent_verification_checks_purpose_revocation_and_expiry_live():
	verifier = HostConsentVerifier(
		ConsentProvider(_consent_record()), clock=lambda: NOW,
	)
	assert verifier.is_authorized(
		"tenant-a", "psn:v1:key-1:abc", "consent-1", "pamha.emotion",
	)
	absent = HostConsentVerifier(ConsentProvider(None), clock=lambda: NOW)
	assert not absent.is_authorized(
		"tenant-a", "psn:v1:key-1:abc", "consent-1", "pamha.reasoning",
	)

	expired = HostConsentVerifier(
		ConsentProvider(_consent_record(expires_at=NOW)), clock=lambda: NOW,
	)
	assert not expired.is_authorized(
		"tenant-a", "psn:v1:key-1:abc", "consent-1", "pamha.emotion",
	)
	revoked = HostConsentVerifier(
		ConsentProvider(_consent_record(
			status=ConsentStatus.REVOKED, revoked_at=NOW - timedelta(minutes=1),
		)),
		clock=lambda: NOW,
	)
	assert not revoked.is_authorized(
		"tenant-a", "psn:v1:key-1:abc", "consent-1", "pamha.emotion",
	)


def test_host_consent_authority_errors_and_mismatched_results_fail_closed():
	unavailable = HostConsentVerifier(
		SimpleNamespace(lookup=lambda *args: (_ for _ in ()).throw(
			RuntimeError("host unavailable"),
		)),
		clock=lambda: NOW,
	)
	with pytest.raises(ConsentVerificationUnavailable):
		unavailable.is_authorized("tenant-a", "subject", "consent", "purpose")
	mismatch = HostConsentVerifier(
		ConsentProvider(_consent_record(tenant_id="tenant-b")),
		clock=lambda: NOW,
	)
	with pytest.raises(ConsentVerificationUnavailable, match="different request"):
		mismatch.is_authorized(
			"tenant-a", "psn:v1:key-1:abc", "consent-1", "pamha.emotion",
		)


def test_postgres_audit_sink_uses_tenant_connection_and_stores_redacted_event():
	class Connection:
		def __init__(self):
			self.calls = []

		def execute(self, query, values):
			self.calls.append((query, values))

	class Database:
		def __init__(self):
			self.tenant = None
			self.connection = Connection()

		@contextmanager
		def connection_for_tenant(self, tenant_id):
			self.tenant = tenant_id
			yield self.connection

	database = Database()
	event = SecurityAuditEvent(
		event_id="c84a8adc-7195-4e31-bd88-f0ab28907739",
		request_id="request-1",
		tenant_id="tenant-a",
		actor_ref="psn:v1:key-1:abc",
		subject_ref="psn:v1:key-1:def",
		engine_id="emotional_intelligence",
		purpose="pamha.emotion",
		action="processing",
		decision="completed",
		occurred_at=NOW,
	)

	PostgresSecurityAuditSink(database).record(event)

	assert database.tenant == "tenant-a"
	query, values = database.connection.calls[0]
	assert "INSERT INTO pamha.security_audit_events" in query
	assert event.event_id in values
	assert "subject_ref" in query
	assert event.subject_ref in values
	assert "consent_ref" not in query
