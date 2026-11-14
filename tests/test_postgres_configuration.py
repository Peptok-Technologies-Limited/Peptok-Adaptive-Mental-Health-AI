from __future__ import annotations

import json
from pathlib import Path

import pytest
from psycopg.conninfo import make_conninfo

from pamha_core.data.postgres import (
	AwsSecretsManagerTenantCredentialProvider,
	PostgresDatabase,
)


class CredentialProvider:
	def dsn_for_tenant(self, tenant_id: str) -> str:
		return f"host=localhost dbname=pamha user={tenant_id} sslmode=disable"


def test_database_requires_explicit_environment():
	with pytest.raises(RuntimeError, match="PAMHA_ENVIRONMENT"):
		PostgresDatabase(CredentialProvider(), environment="unknown")


def test_non_tls_is_allowed_only_for_loopback_in_nonproduction():
	parameters = PostgresDatabase.validate_dsn(
		"host=localhost dbname=pamha_test user=pamha sslmode=disable",
		environment="testing",
	)

	assert parameters["host"] == "localhost"
	with pytest.raises(ValueError, match="only to loopback"):
		PostgresDatabase.validate_dsn(
			"host=db.example.invalid dbname=pamha user=pamha sslmode=disable",
			environment="testing",
		)


def test_production_requires_verified_tls_and_ca_bundle(tmp_path: Path):
	ca_bundle = tmp_path / "rds-ca.pem"
	ca_bundle.write_text("synthetic certificate bundle", encoding="ascii")
	dsn = make_conninfo(
		host="db.example.invalid",
		dbname="pamha",
		user="pamha",
		sslmode="verify-full",
		sslrootcert=str(ca_bundle),
	)

	assert PostgresDatabase.validate_dsn(dsn, environment="production")["sslmode"] == "verify-full"
	with pytest.raises(ValueError, match="verify-full"):
		PostgresDatabase.validate_dsn(
			"host=db.example.invalid dbname=pamha user=pamha sslmode=require",
			environment="production",
		)
	with pytest.raises(ValueError, match="sslrootcert"):
		PostgresDatabase.validate_dsn(
			"host=db.example.invalid dbname=pamha user=pamha sslmode=verify-full",
			environment="production",
		)


def test_aws_secret_provider_binds_credentials_to_tenant_and_rds_host(tmp_path: Path):
	ca_bundle = tmp_path / "rds-ca.pem"
	ca_bundle.write_text("synthetic certificate bundle", encoding="ascii")

	class Client:
		def __init__(self, secret: dict[str, object]):
			self.secret = secret

		def get_secret_value(self, *, SecretId: str) -> dict[str, str]:
			assert SecretId.startswith("arn:aws:secretsmanager:region:account:secret:")
			return {"SecretString": json.dumps(self.secret)}

	provider = AwsSecretsManagerTenantCredentialProvider(
		Client({
			"tenant_id": "tenant-a",
			"host": "db.cluster-abc.us-east-1.rds.amazonaws.com",
			"port": 5432,
			"dbname": "pamha",
			"username": "pamha_tenant_a",
			"password": "synthetic-password",
		}),
		lambda tenant_id: f"arn:aws:secretsmanager:region:account:secret:{tenant_id}",
		ca_bundle=ca_bundle,
	)
	dsn = provider.dsn_for_tenant("tenant-a")
	assert "sslmode=verify-full" in dsn
	assert "sslrootcert=" in dsn
	assert "synthetic-password" in dsn

	with pytest.raises(PermissionError, match="not bound"):
		provider.dsn_for_tenant("tenant-b")

	bad_host_provider = AwsSecretsManagerTenantCredentialProvider(
		Client({
			"tenant_id": "tenant-a",
			"host": "attacker.example.invalid",
			"dbname": "pamha",
			"username": "pamha_tenant_a",
			"password": "synthetic-password",
		}),
		lambda tenant_id: f"arn:aws:secretsmanager:region:account:secret:{tenant_id}",
		ca_bundle=ca_bundle,
	)
	with pytest.raises(ValueError, match="RDS endpoint"):
		bad_host_provider.dsn_for_tenant("tenant-a")
