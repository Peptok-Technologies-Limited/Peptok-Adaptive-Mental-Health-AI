CREATE TABLE pamha.tenant_rate_limit_events (
	tenant_id TEXT NOT NULL CHECK (length(btrim(tenant_id)) > 0),
	event_id UUID NOT NULL,
	occurred_at TIMESTAMPTZ NOT NULL,
	PRIMARY KEY (tenant_id, event_id)
);

CREATE INDEX tenant_rate_limit_events_window_idx
	ON pamha.tenant_rate_limit_events (tenant_id, occurred_at);

ALTER TABLE pamha.tenant_rate_limit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE pamha.tenant_rate_limit_events FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON pamha.tenant_rate_limit_events
	USING (tenant_id = pamha.current_tenant_id())
	WITH CHECK (tenant_id = pamha.current_tenant_id());

REVOKE ALL ON pamha.tenant_rate_limit_events FROM PUBLIC;
GRANT SELECT, INSERT, DELETE ON pamha.tenant_rate_limit_events TO pamha_runtime;
