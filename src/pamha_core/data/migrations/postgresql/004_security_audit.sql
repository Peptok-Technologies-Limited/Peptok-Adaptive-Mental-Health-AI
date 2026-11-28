CREATE TABLE pamha.security_audit_events (
	event_id UUID PRIMARY KEY,
	tenant_id TEXT NOT NULL,
	request_id TEXT NOT NULL,
	actor_ref TEXT NOT NULL,
	subject_ref TEXT,
	engine_id TEXT NOT NULL,
	purpose TEXT NOT NULL,
	action TEXT NOT NULL,
	decision TEXT NOT NULL,
	occurred_at TIMESTAMPTZ NOT NULL,
	CHECK (length(btrim(tenant_id)) > 0),
	CHECK (length(btrim(request_id)) > 0),
	CHECK (length(btrim(actor_ref)) > 0),
	CHECK (subject_ref IS NULL OR length(btrim(subject_ref)) > 0),
	CHECK (engine_id ~ '^[a-z][a-z0-9_]{0,63}$'),
	CHECK (purpose ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$'),
	CHECK (action ~ '^[a-z][a-z0-9_]{0,63}$'),
	CHECK (decision ~ '^[a-z][a-z0-9_]{0,63}$')
);

CREATE INDEX security_audit_tenant_time_idx
	ON pamha.security_audit_events (tenant_id, occurred_at DESC);
CREATE INDEX security_audit_request_idx
	ON pamha.security_audit_events (tenant_id, request_id);

SELECT pamha.enable_tenant_rls('pamha.security_audit_events'::REGCLASS);

REVOKE ALL ON pamha.security_audit_events FROM PUBLIC;
REVOKE UPDATE, DELETE, TRUNCATE ON pamha.security_audit_events FROM pamha_runtime;
GRANT SELECT, INSERT ON pamha.security_audit_events TO pamha_runtime;
