CREATE TABLE pamha.commercial_organisations (
	tenant_id TEXT PRIMARY KEY,
	organisation_name TEXT NOT NULL CHECK (length(btrim(organisation_name)) BETWEEN 1 AND 200),
	created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	CHECK (length(btrim(tenant_id)) > 0)
);

CREATE TABLE pamha.commercial_pricing_versions (
	tenant_id TEXT NOT NULL,
	version INTEGER NOT NULL CHECK (version > 0),
	catalogue JSONB NOT NULL CHECK (jsonb_typeof(catalogue) = 'object'),
	status TEXT NOT NULL CHECK (status IN ('draft', 'pending_approval', 'approved', 'published', 'retired')),
	created_by TEXT NOT NULL,
	approved_by TEXT,
	approved_at TIMESTAMPTZ,
	published_by TEXT,
	published_at TIMESTAMPTZ,
	created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	PRIMARY KEY (tenant_id, version),
	CHECK (length(btrim(tenant_id)) > 0),
	CHECK (length(btrim(created_by)) > 0),
	CHECK (approved_by IS NULL OR length(btrim(approved_by)) > 0),
	CHECK (published_by IS NULL OR length(btrim(published_by)) > 0),
	CHECK (
		(status NOT IN ('approved', 'published', 'retired')
			OR (approved_by IS NOT NULL AND approved_at IS NOT NULL))
		AND (status NOT IN ('published', 'retired')
			OR (published_by IS NOT NULL AND published_at IS NOT NULL))
	)
);

CREATE UNIQUE INDEX commercial_one_published_pricing_idx
	ON pamha.commercial_pricing_versions (tenant_id) WHERE status = 'published';

CREATE TABLE pamha.commercial_api_keys (
	tenant_id TEXT NOT NULL,
	key_id UUID NOT NULL,
	key_prefix TEXT NOT NULL,
	key_hash BYTEA NOT NULL CHECK (octet_length(key_hash) = 32),
	label TEXT NOT NULL CHECK (length(btrim(label)) BETWEEN 1 AND 120),
	scopes JSONB NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(scopes) = 'array'),
	created_by TEXT NOT NULL,
	created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	expires_at TIMESTAMPTZ,
	revoked_at TIMESTAMPTZ,
	rotated_from UUID,
	PRIMARY KEY (tenant_id, key_id),
	UNIQUE (tenant_id, key_prefix),
	CHECK (length(btrim(tenant_id)) > 0),
	CHECK (length(btrim(created_by)) > 0)
);
CREATE INDEX commercial_api_keys_lookup_idx
	ON pamha.commercial_api_keys (key_prefix) WHERE revoked_at IS NULL;

CREATE TABLE pamha.commercial_subscriptions (
	tenant_id TEXT NOT NULL,
	subscription_id UUID NOT NULL,
	request_idempotency_key TEXT NOT NULL DEFAULT '',
	plan_id TEXT NOT NULL,
	pricing_version INTEGER NOT NULL,
	billing_interval TEXT NOT NULL CHECK (billing_interval IN ('monthly', 'annual', 'custom')),
	status TEXT NOT NULL CHECK (status IN (
		'pending_payment', 'trialing', 'active', 'past_due',
		'suspended', 'expired', 'cancelled'
	)),
	period_start TIMESTAMPTZ NOT NULL,
	period_end TIMESTAMPTZ NOT NULL,
	monthly_credit_allowance BIGINT NOT NULL CHECK (monthly_credit_allowance >= 0),
	endpoint_entitlements JSONB NOT NULL DEFAULT '[]'::jsonb
		CHECK (jsonb_typeof(endpoint_entitlements) = 'array'),
	allow_credit_rollover BOOLEAN NOT NULL DEFAULT FALSE,
	overage_enabled BOOLEAN NOT NULL DEFAULT FALSE,
	custom_mau_agreement_approved BOOLEAN NOT NULL DEFAULT FALSE,
	custom_mau_agreement_ref TEXT,
	approved_by TEXT,
	created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	PRIMARY KEY (tenant_id, subscription_id),
	UNIQUE (tenant_id, request_idempotency_key),
	FOREIGN KEY (tenant_id, pricing_version)
		REFERENCES pamha.commercial_pricing_versions (tenant_id, version),
	CHECK (length(btrim(tenant_id)) > 0),
	CHECK (length(btrim(plan_id)) > 0),
	CHECK (period_end > period_start),
	CHECK (status <> 'active' OR approved_by IS NOT NULL),
	CHECK (
		(custom_mau_agreement_approved AND custom_mau_agreement_ref IS NOT NULL)
		OR (NOT custom_mau_agreement_approved AND custom_mau_agreement_ref IS NULL)
	)
);
CREATE INDEX commercial_subscriptions_current_idx
	ON pamha.commercial_subscriptions (tenant_id, status, period_end DESC);
CREATE UNIQUE INDEX commercial_one_serving_subscription_idx
	ON pamha.commercial_subscriptions (tenant_id)
	WHERE status IN ('active', 'trialing');

CREATE TABLE pamha.commercial_usage_events (
	tenant_id TEXT NOT NULL,
	event_id UUID NOT NULL,
	idempotency_key TEXT NOT NULL DEFAULT '',
	subscription_id UUID NOT NULL,
	operation TEXT NOT NULL,
	credits_reserved BIGINT NOT NULL CHECK (credits_reserved >= 0),
	credits_consumed BIGINT NOT NULL DEFAULT 0 CHECK (credits_consumed >= 0),
	input_tokens BIGINT NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
	output_tokens BIGINT NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
	monthly_period DATE NOT NULL,
	subject_digest BYTEA CHECK (subject_digest IS NULL OR octet_length(subject_digest) = 32),
	status TEXT NOT NULL CHECK (status IN ('reserved', 'consumed', 'released')),
	reservation_expires_at TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp() + INTERVAL '15 minutes'),
	created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	completed_at TIMESTAMPTZ,
	PRIMARY KEY (tenant_id, event_id),
	UNIQUE (tenant_id, idempotency_key),
	FOREIGN KEY (tenant_id, subscription_id)
		REFERENCES pamha.commercial_subscriptions (tenant_id, subscription_id),
	CHECK (length(btrim(tenant_id)) > 0),
	CHECK (length(btrim(idempotency_key)) BETWEEN 1 AND 200),
	CHECK (length(btrim(operation)) BETWEEN 1 AND 120),
	CHECK (status <> 'consumed' OR completed_at IS NOT NULL)
);
CREATE INDEX commercial_usage_period_idx
	ON pamha.commercial_usage_events (tenant_id, subscription_id, monthly_period, status);

CREATE TABLE pamha.commercial_active_subjects (
	tenant_id TEXT NOT NULL,
	billing_month DATE NOT NULL,
	subject_digest BYTEA NOT NULL CHECK (octet_length(subject_digest) = 32),
	first_operation TEXT NOT NULL,
	first_seen_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	PRIMARY KEY (tenant_id, billing_month, subject_digest),
	CHECK (length(btrim(tenant_id)) > 0),
	CHECK (EXTRACT(DAY FROM billing_month) = 1)
);

CREATE TABLE pamha.commercial_invoices (
	tenant_id TEXT NOT NULL,
	invoice_id UUID NOT NULL,
	subscription_id UUID,
	idempotency_key TEXT NOT NULL,
	invoice_type TEXT NOT NULL CHECK (invoice_type IN ('subscription', 'usage', 'adjustment')),
	invoice_number TEXT NOT NULL,
	currency CHAR(3) NOT NULL DEFAULT 'USD',
	period_start DATE NOT NULL,
	period_end DATE NOT NULL,
	status TEXT NOT NULL CHECK (status IN ('draft', 'issued', 'paid', 'void', 'past_due')),
	subtotal_minor BIGINT NOT NULL CHECK (subtotal_minor >= 0),
	tax_minor BIGINT NOT NULL DEFAULT 0 CHECK (tax_minor >= 0),
	discount_minor BIGINT NOT NULL DEFAULT 0 CHECK (discount_minor >= 0),
	total_minor BIGINT NOT NULL CHECK (total_minor >= 0),
	issued_at TIMESTAMPTZ,
	paid_at TIMESTAMPTZ,
	created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	PRIMARY KEY (tenant_id, invoice_id),
	UNIQUE (tenant_id, invoice_number),
	UNIQUE (tenant_id, idempotency_key),
	FOREIGN KEY (tenant_id, subscription_id)
		REFERENCES pamha.commercial_subscriptions (tenant_id, subscription_id),
	CHECK (length(btrim(tenant_id)) > 0),
	CHECK (period_end >= period_start),
	CHECK (total_minor = subtotal_minor + tax_minor - discount_minor)
);

CREATE TABLE pamha.commercial_invoice_items (
	tenant_id TEXT NOT NULL,
	invoice_id UUID NOT NULL,
	line_number INTEGER NOT NULL CHECK (line_number > 0),
	item_type TEXT NOT NULL CHECK (item_type IN (
		'subscription', 'credit_overage', 'longitudinal_mau',
		'additional_service', 'tax', 'credit', 'discount', 'adjustment'
	)),
	description TEXT NOT NULL CHECK (length(btrim(description)) BETWEEN 1 AND 500),
	quantity NUMERIC(18, 6) NOT NULL CHECK (quantity >= 0),
	unit_amount_minor BIGINT NOT NULL,
	amount_minor BIGINT NOT NULL,
	metadata JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metadata) = 'object'),
	PRIMARY KEY (tenant_id, invoice_id, line_number),
	FOREIGN KEY (tenant_id, invoice_id)
		REFERENCES pamha.commercial_invoices (tenant_id, invoice_id)
);

CREATE TABLE pamha.commercial_payment_events (
	tenant_id TEXT NOT NULL,
	provider TEXT NOT NULL,
	provider_event_id TEXT NOT NULL,
	event_type TEXT NOT NULL,
	payload_digest BYTEA NOT NULL CHECK (octet_length(payload_digest) = 32),
	processed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	PRIMARY KEY (tenant_id, provider, provider_event_id),
	CHECK (length(btrim(tenant_id)) > 0),
	CHECK (length(btrim(provider)) > 0),
	CHECK (length(btrim(provider_event_id)) > 0)
);

CREATE TABLE pamha.commercial_audit_events (
	tenant_id TEXT NOT NULL,
	event_id UUID NOT NULL,
	actor_ref TEXT NOT NULL,
	action TEXT NOT NULL,
	resource_type TEXT NOT NULL,
	resource_ref TEXT NOT NULL,
	details JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(details) = 'object'),
	occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	PRIMARY KEY (tenant_id, event_id),
	CHECK (length(btrim(tenant_id)) > 0),
	CHECK (length(btrim(actor_ref)) > 0),
	CHECK (length(btrim(action)) > 0),
	CHECK (length(btrim(resource_type)) > 0),
	CHECK (length(btrim(resource_ref)) > 0)
);

SELECT pamha.enable_tenant_rls('pamha.commercial_organisations'::REGCLASS);
SELECT pamha.enable_tenant_rls('pamha.commercial_pricing_versions'::REGCLASS);
SELECT pamha.enable_tenant_rls('pamha.commercial_api_keys'::REGCLASS);
SELECT pamha.enable_tenant_rls('pamha.commercial_subscriptions'::REGCLASS);
SELECT pamha.enable_tenant_rls('pamha.commercial_usage_events'::REGCLASS);
SELECT pamha.enable_tenant_rls('pamha.commercial_active_subjects'::REGCLASS);
SELECT pamha.enable_tenant_rls('pamha.commercial_invoices'::REGCLASS);
SELECT pamha.enable_tenant_rls('pamha.commercial_invoice_items'::REGCLASS);
SELECT pamha.enable_tenant_rls('pamha.commercial_payment_events'::REGCLASS);
SELECT pamha.enable_tenant_rls('pamha.commercial_audit_events'::REGCLASS);

REVOKE ALL ON
	pamha.commercial_organisations,
	pamha.commercial_pricing_versions,
	pamha.commercial_api_keys,
	pamha.commercial_subscriptions,
	pamha.commercial_usage_events,
	pamha.commercial_active_subjects,
	pamha.commercial_invoices,
	pamha.commercial_invoice_items,
	pamha.commercial_payment_events,
	pamha.commercial_audit_events
FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON
	pamha.commercial_organisations,
	pamha.commercial_pricing_versions,
	pamha.commercial_api_keys,
	pamha.commercial_subscriptions,
	pamha.commercial_usage_events,
	pamha.commercial_active_subjects,
	pamha.commercial_invoices,
	pamha.commercial_invoice_items,
	pamha.commercial_payment_events,
	pamha.commercial_audit_events
TO pamha_runtime;
REVOKE DELETE, TRUNCATE ON
	pamha.commercial_usage_events,
	pamha.commercial_active_subjects,
	pamha.commercial_invoice_items,
	pamha.commercial_payment_events,
	pamha.commercial_audit_events
FROM pamha_runtime;
REVOKE UPDATE, DELETE, TRUNCATE ON
	pamha.commercial_active_subjects,
	pamha.commercial_invoice_items,
	pamha.commercial_payment_events,
	pamha.commercial_audit_events
FROM pamha_runtime;
