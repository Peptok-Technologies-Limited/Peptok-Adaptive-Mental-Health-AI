CREATE TABLE pamha.enterprise_privacy_budgets (
	tenant_id TEXT PRIMARY KEY CHECK (length(btrim(tenant_id)) > 0),
	maximum_epsilon NUMERIC NOT NULL
		CHECK (maximum_epsilon > 0 AND maximum_epsilon < 'Infinity'::numeric),
	created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE pamha.enterprise_privacy_budget_releases (
	tenant_id TEXT NOT NULL,
	release_id TEXT NOT NULL CHECK (length(btrim(release_id)) BETWEEN 1 AND 160),
	epsilon NUMERIC NOT NULL
		CHECK (epsilon > 0 AND epsilon < 'Infinity'::numeric),
	reserved_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	PRIMARY KEY (tenant_id, release_id),
	FOREIGN KEY (tenant_id)
		REFERENCES pamha.enterprise_privacy_budgets(tenant_id)
		ON DELETE RESTRICT,
	CHECK (length(btrim(tenant_id)) > 0)
);

CREATE INDEX enterprise_privacy_budget_release_tenant_idx
	ON pamha.enterprise_privacy_budget_releases (tenant_id)
	INCLUDE (epsilon);

ALTER TABLE pamha.enterprise_privacy_budgets ENABLE ROW LEVEL SECURITY;
ALTER TABLE pamha.enterprise_privacy_budgets FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON pamha.enterprise_privacy_budgets
	USING (tenant_id = pamha.current_tenant_id())
	WITH CHECK (tenant_id = pamha.current_tenant_id());

ALTER TABLE pamha.enterprise_privacy_budget_releases ENABLE ROW LEVEL SECURITY;
ALTER TABLE pamha.enterprise_privacy_budget_releases FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON pamha.enterprise_privacy_budget_releases
	USING (tenant_id = pamha.current_tenant_id())
	WITH CHECK (tenant_id = pamha.current_tenant_id());

REVOKE ALL ON
	pamha.enterprise_privacy_budgets,
	pamha.enterprise_privacy_budget_releases
FROM PUBLIC;
GRANT SELECT, INSERT ON pamha.enterprise_privacy_budgets TO pamha_runtime;
GRANT SELECT, INSERT ON pamha.enterprise_privacy_budget_releases TO pamha_runtime;
