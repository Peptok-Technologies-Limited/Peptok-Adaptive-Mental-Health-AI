CREATE TABLE IF NOT EXISTS pamha.state_consent_tombstones (
	tenant_id TEXT NOT NULL,
	subject_ref TEXT NOT NULL,
	consent_ref TEXT NOT NULL,
	revoked_at TIMESTAMPTZ NOT NULL,
	revoked_by TEXT,
	PRIMARY KEY (tenant_id, subject_ref, consent_ref),
	CHECK (length(btrim(tenant_id)) > 0),
	CHECK (length(btrim(subject_ref)) > 0),
	CHECK (length(btrim(consent_ref)) > 0)
);
ALTER TABLE pamha.state_consent_tombstones
	ADD COLUMN IF NOT EXISTS revoked_by TEXT;

SELECT pamha.enable_tenant_rls('pamha.state_consent_tombstones'::REGCLASS);
DROP POLICY IF EXISTS tenant_isolation ON pamha.state_consent_tombstones;
CREATE POLICY tenant_isolation ON pamha.state_consent_tombstones
	USING (tenant_id = pamha.current_tenant_id())
	WITH CHECK (tenant_id = pamha.current_tenant_id());

CREATE OR REPLACE FUNCTION pamha.consent_is_revoked(
	p_subject_ref TEXT,
	p_consent_ref TEXT
) RETURNS BOOLEAN
LANGUAGE SQL
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pamha
AS $$
	SELECT EXISTS (
		SELECT 1
		FROM pamha.state_consent_tombstones tombstone
		WHERE tombstone.tenant_id = pamha.current_tenant_id()
			AND tombstone.subject_ref = p_subject_ref
			AND tombstone.consent_ref = p_consent_ref
	);
$$;
REVOKE ALL ON FUNCTION pamha.consent_is_revoked(TEXT, TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION pamha.consent_is_revoked(TEXT, TEXT) TO pamha_runtime;

DROP POLICY IF EXISTS tenant_isolation ON pamha.state_observations;
CREATE POLICY tenant_isolation ON pamha.state_observations
	USING (
		tenant_id = pamha.current_tenant_id()
		AND NOT pamha.consent_is_revoked(subject_ref, consent_ref)
	)
	WITH CHECK (
		tenant_id = pamha.current_tenant_id()
		AND NOT pamha.subject_is_tombstoned(subject_ref)
		AND NOT pamha.consent_is_revoked(subject_ref, consent_ref)
	);

DROP POLICY IF EXISTS tenant_isolation ON pamha.state_retractions;
CREATE POLICY tenant_isolation ON pamha.state_retractions
	USING (
		tenant_id = pamha.current_tenant_id()
		AND NOT pamha.consent_is_revoked(subject_ref, consent_ref)
	)
	WITH CHECK (
		tenant_id = pamha.current_tenant_id()
		AND NOT pamha.subject_is_tombstoned(subject_ref)
		AND NOT pamha.consent_is_revoked(subject_ref, consent_ref)
	);

ALTER TABLE pamha.state_audit_events
	DROP CONSTRAINT IF EXISTS state_audit_events_event_type_check;
ALTER TABLE pamha.state_audit_events
	ADD CONSTRAINT state_audit_events_event_type_check
	CHECK (event_type IN (
		'observation_recorded', 'observation_retracted', 'consent_revoked',
		'subject_erased', 'expired'
	));

GRANT SELECT, INSERT ON pamha.state_consent_tombstones TO pamha_runtime;
