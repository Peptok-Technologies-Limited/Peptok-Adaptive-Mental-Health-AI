DO $$
BEGIN
	IF NOT EXISTS (
		SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'pamha_revocation_reader'
	) THEN
		CREATE ROLE pamha_revocation_reader
			NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
	ELSE
		ALTER ROLE pamha_revocation_reader
			NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
	END IF;

	IF NOT EXISTS (
		SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'pamha_revocation_writer'
	) THEN
		CREATE ROLE pamha_revocation_writer
			NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
	ELSE
		ALTER ROLE pamha_revocation_writer
			NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
	END IF;

	IF NOT EXISTS (
		SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'pamha_revocation_maintainer'
	) THEN
		CREATE ROLE pamha_revocation_maintainer
			NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
	ELSE
		ALTER ROLE pamha_revocation_maintainer
			NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
	END IF;
END
$$;

GRANT pamha_revocation_reader TO pamha_revocation_writer;
GRANT pamha_revocation_reader TO pamha_revocation_maintainer;
GRANT USAGE ON SCHEMA pamha
	TO pamha_revocation_reader, pamha_revocation_writer, pamha_revocation_maintainer;
GRANT EXECUTE ON FUNCTION pamha.current_tenant_id()
	TO pamha_revocation_reader;
DO $$
BEGIN
	EXECUTE format(
		'GRANT CONNECT ON DATABASE %I TO pamha_revocation_reader',
		current_database()
	);
END
$$;

CREATE TABLE pamha.token_revocations (
	revocation_id UUID PRIMARY KEY,
	tenant_id TEXT NOT NULL CHECK (length(btrim(tenant_id)) > 0),
	issuer TEXT NOT NULL CHECK (length(btrim(issuer)) > 0),
	identifier_type TEXT NOT NULL
		CHECK (identifier_type IN ('jti', 'origin_jti')),
	identifier_sha256 TEXT NOT NULL
		CHECK (identifier_sha256 ~ '^[0-9a-f]{64}$'),
	revoked_at TIMESTAMPTZ NOT NULL,
	expires_at TIMESTAMPTZ NOT NULL,
	reason_code TEXT NOT NULL
		CHECK (reason_code ~ '^[a-z][a-z0-9_]{0,63}$'),
	UNIQUE (tenant_id, issuer, identifier_type, identifier_sha256, expires_at),
	CHECK (expires_at > revoked_at)
);

CREATE INDEX token_revocations_expiry_idx
	ON pamha.token_revocations (tenant_id, expires_at);

ALTER TABLE pamha.token_revocations ENABLE ROW LEVEL SECURITY;
ALTER TABLE pamha.token_revocations FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON pamha.token_revocations
	USING (tenant_id = pamha.current_tenant_id())
	WITH CHECK (tenant_id = pamha.current_tenant_id());

REVOKE ALL ON pamha.token_revocations FROM PUBLIC, pamha_runtime;
GRANT SELECT ON pamha.token_revocations TO pamha_revocation_reader;
GRANT INSERT ON pamha.token_revocations TO pamha_revocation_writer;
GRANT DELETE ON pamha.token_revocations TO pamha_revocation_maintainer;
