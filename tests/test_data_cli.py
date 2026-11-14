from __future__ import annotations

import json

import pytest

from pamha_core.auth.cognito import CognitoIdentity
from pamha_core.data import cli


@pytest.mark.parametrize(
	"tenant_id, roles, mfa_verified, error, production",
	[
		("tenant-a", frozenset({"Data Compliance Officer"}), True, None, False),
		("tenant-b", frozenset({"Data Compliance Officer"}), True, "different tenant", False),
		("tenant-a", frozenset({"inference-service"}), True, "lacks the requested authority role", False),
		("tenant-a", frozenset({"Data Compliance Officer"}), False, "Recent MFA", False),
		("tenant-a", frozenset({"Data Compliance Officer"}), True, None, True),
	],
)
def test_authority_decision_cli_uses_verified_tenant_role_and_mfa(
	tmp_path, monkeypatch, capsys, tenant_id, roles, mfa_verified, error, production,
):
	document_ids_path = tmp_path / "document-ids.json"
	document_ids_path.write_text(json.dumps(["document-a"]), encoding="utf-8")
	token_path = tmp_path / "access-token.txt"
	token_path.write_text("signed-access-token", encoding="utf-8")
	identity = CognitoIdentity(
		tenant_id=tenant_id,
		subject="verified-subject",
		roles=roles,
		scopes=frozenset(),
		mfa_verified=mfa_verified,
		auth_time=1_800_000_000,
	)

	class FakeAuthenticator:
		issuer = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_pool"

		def authenticate(self, token):
			assert token == "signed-access-token"
			return identity

	checker = lambda _claims: False
	authenticator_arguments = {}
	if production:
		monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")
		monkeypatch.setattr(
			cli, "load_shared_token_revocation_checker", lambda: checker)
	else:
		monkeypatch.delenv("PAMHA_ENVIRONMENT", raising=False)

	def fake_from_environment(**kwargs):
		authenticator_arguments.update(kwargs)
		return FakeAuthenticator()

	monkeypatch.setattr(
		cli.CognitoAuthenticator, "from_environment", fake_from_environment)
	recorded = {}

	class FakeRegistry:
		def __init__(self, _path, *, tenant_id, authority_identity_verifier):
			self.tenant_id = tenant_id
			self.identity_verifier = authority_identity_verifier
			recorded["verifier"] = authority_identity_verifier

		def record_authority_decision(self, *args, **kwargs):
			recorded["args"] = args
			recorded["kwargs"] = kwargs
			return "decision-id"

	monkeypatch.setattr(cli, "DatasetRegistry", FakeRegistry)
	arguments = [
		"record-authority-decision",
		"--registry", str(tmp_path / "registry.sqlite"),
		"--tenant-id", "tenant-a",
		"--source-id", "source-a",
		"--document-ids-json", str(document_ids_path),
		"--purpose", "tokenizer_fitting",
		"--authority-role", "Data Compliance Officer",
		"--decision", "APPROVED_FOR_TRAINING",
		"--identity-token-file", str(token_path),
		"--decided-at", "2026-01-01",
		"--rationale", "Synthetic authorization test",
	]

	if error:
		with pytest.raises(PermissionError, match=error):
			cli.main(arguments)
		assert recorded == {}
		return

	cli.main(arguments)

	kwargs = recorded["kwargs"]
	assert kwargs["identity"] == f"{FakeAuthenticator.issuer}#verified-subject"
	if production:
		assert authenticator_arguments["revocation_checker"] is checker
	assert recorded["args"][1] == ["document-a"]
	assert capsys.readouterr().out.startswith("Recorded APPROVED_FOR_TRAINING")
	assert recorded["verifier"](
		FakeAuthenticator.issuer + "#verified-subject",
		"Data Compliance Officer",
	)


def test_production_authority_cli_requires_shared_revocation_provider(
	tmp_path, monkeypatch,
):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "production")
	monkeypatch.delenv("PAMHA_TOKEN_REVOCATION_CHECKER_FACTORY", raising=False)
	document_ids_path = tmp_path / "document-ids.json"
	document_ids_path.write_text(json.dumps(["document-a"]), encoding="utf-8")
	token_path = tmp_path / "access-token.txt"
	token_path.write_text("signed-access-token", encoding="utf-8")
	arguments = [
		"record-authority-decision",
		"--registry", str(tmp_path / "registry.sqlite"),
		"--tenant-id", "tenant-a",
		"--source-id", "source-a",
		"--document-ids-json", str(document_ids_path),
		"--purpose", "tokenizer_fitting",
		"--authority-role", "Data Compliance Officer",
		"--decision", "APPROVED_FOR_TRAINING",
		"--identity-token-file", str(token_path),
		"--decided-at", "2026-01-01",
		"--rationale", "Synthetic authorization test",
	]

	with pytest.raises(RuntimeError, match="PAMHA_TOKEN_REVOCATION_CHECKER_FACTORY"):
		cli.main(arguments)
