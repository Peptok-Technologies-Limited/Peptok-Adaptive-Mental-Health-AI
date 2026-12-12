CREATE TABLE pamha.employer_insight_observations (
	tenant_id TEXT NOT NULL,
	observation_id UUID NOT NULL,
	subject_id TEXT NOT NULL
		CHECK (subject_id ~ '^hmac-sha256:v1:[0-9a-f]{64}$'),
	consent_ref TEXT NOT NULL,
	observed_at TIMESTAMPTZ NOT NULL,
	indicator_code TEXT NOT NULL
		CHECK (indicator_code IN (
			'mood_valence', 'stress_level', 'stress_manageability',
			'worry_frequency', 'sleep_quality', 'energy_level',
			'perceived_support', 'loneliness_frequency', 'daily_functioning',
			'concentration', 'coping_confidence', 'recovery_confidence'
		)),
	value DOUBLE PRECISION NOT NULL CHECK (value >= 0 AND value <= 5),
	age_band TEXT NOT NULL CHECK (age_band IN (
		'18-24', '25-34', '35-44', '45-54', '55-64', '65-plus'
	)),
	organizational_unit TEXT NOT NULL
		CHECK (organizational_unit ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,31}$'),
	PRIMARY KEY (tenant_id, observation_id),
	CHECK (length(btrim(tenant_id)) > 0),
	CHECK (length(btrim(consent_ref)) > 0),
	CHECK (
		(indicator_code IN (
			'stress_level', 'worry_frequency', 'loneliness_frequency'
		) AND value <= 4)
		OR indicator_code NOT IN (
			'stress_level', 'worry_frequency', 'loneliness_frequency'
		)
	),
	CHECK (
		indicator_code NOT IN (
			'mood_valence', 'stress_manageability', 'sleep_quality', 'energy_level',
			'perceived_support', 'daily_functioning', 'concentration',
			'coping_confidence', 'recovery_confidence'
		) OR value >= 1
	)
);
CREATE INDEX employer_insight_observation_window_idx
	ON pamha.employer_insight_observations(tenant_id, observed_at, subject_id);
CREATE INDEX employer_insight_subject_idx
	ON pamha.employer_insight_observations(tenant_id, subject_id, observed_at);

CREATE TABLE pamha.employer_insight_periods (
	tenant_id TEXT NOT NULL,
	period_start TIMESTAMPTZ NOT NULL,
	result_json JSONB NOT NULL,
	created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	PRIMARY KEY (tenant_id, period_start),
	CHECK (length(btrim(tenant_id)) > 0)
);

CREATE TABLE pamha.employer_insight_suppressions (
	tenant_id TEXT NOT NULL,
	period_start TIMESTAMPTZ NOT NULL,
	created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	PRIMARY KEY (tenant_id, period_start),
	CHECK (length(btrim(tenant_id)) > 0)
);

SELECT pamha.enable_tenant_rls('pamha.employer_insight_observations'::REGCLASS);
SELECT pamha.enable_tenant_rls('pamha.employer_insight_periods'::REGCLASS);
SELECT pamha.enable_tenant_rls('pamha.employer_insight_suppressions'::REGCLASS);

GRANT SELECT, INSERT, DELETE ON pamha.employer_insight_observations TO pamha_runtime;
GRANT SELECT, INSERT, DELETE ON pamha.employer_insight_periods TO pamha_runtime;
GRANT SELECT, INSERT ON pamha.employer_insight_suppressions TO pamha_runtime;
