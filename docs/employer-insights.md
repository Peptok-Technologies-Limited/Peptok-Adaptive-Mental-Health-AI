# Employer Insights API

PAMHA Employer Insights is a backend capability in the Enterprise Intelligence
architecture. It is **provisional and not clinically validated**. It does not
diagnose, describe individual employees, or support individual employment
decisions. It is not a consumer-facing application.

## Routes and scopes

| Route | Scope | Purpose |
|---|---|---|
| `POST /v1/enterprise-insights/observations` | `enterprise_insights:observations:write` | Record one allow-listed self-report |
| `GET /v1/enterprise-insights` | `enterprise_insights:read` | Read the fixed cached qualitative report |
| `POST /v1/enterprise-insights/subjects/delete` | `enterprise_insights:subjects:delete` | Erase one pseudonymous subject and invalidate derived output |

Tenant identity comes only from the authenticated `TenantPrincipal`; request
bodies cannot supply a tenant. All routes use the shared tenant rate limiter,
and successful reads, writes, and erasures are recorded by the security audit
sink. Production composition requires a tenant-isolated, durable, encrypted
service provider and readiness callback.

The commercial gateway requires an active subscription with an explicitly
granted `employer_insights` entitlement; only Enterprise subscriptions may
receive it, and no plan receives it by default. The existing
`commercial:manage` subscription flow is the per-tenant grant authority.
Observation writes and subject deletion cost 0 credits; report reads cost 3.
POST requests require the platform's `Idempotency-Key` header.

## Observation request

The observation route accepts exactly these top-level fields:

```json
{
  "observation_id": "80f6a0a5-9f4d-4849-b1fa-cc3e7202b558",
  "subject_id": "hmac-sha256:v1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "consentPurpose": "employer_insights",
  "source": "self_report",
  "consent_ref": "consent-reference",
  "observed_at": "2026-12-07T10:00:00Z",
  "indicator_code": "sleep_quality",
  "value": 4,
  "context": {
    "age_band": "25-34",
    "organizational_unit": "unit-opaque-code"
  }
}
```

`observed_at` must include UTC (`Z` or a zero UTC offset). `subject_id` must
match the tenant-keyed HMAC-SHA-256 v1 format. The host integration generates
the pseudonym using a tenant-specific secret; PAMHA validates its format but
cannot independently prove that the host used the correct preimage or key.
`organizational_unit` is an opaque tenant-defined code, not a display label.

The accepted indicators and ranges come from PAMHA's Score definitions:

* `mood_valence` (1–5)
* `stress_level` (0–4)
* `stress_manageability` (1–5)
* `worry_frequency` (0–4)
* `sleep_quality` (1–5)
* `energy_level` (1–5)
* `perceived_support` (1–5)
* `loneliness_frequency` (0–4)
* `daily_functioning` (1–5)
* `concentration` (1–5)
* `coping_confidence` (1–5)
* `recovery_confidence` (1–5)

The only accepted context fields are a fixed adult `age_band` and an opaque
`organizational_unit` code. Any other field—including tenant identifiers,
names, contact details, device identifiers, location, free text, journal/chat
content, therapy information, or crisis-event details—is rejected. The server
does not accept an observation origin other than `self_report`.

The live host consent authority is checked on ingestion and again before every
report is returned or computed. A missing, revoked, expired, mismatched, or
unavailable consent decision fails closed. Revoked subjects are erased from
the stored observations and cached derived output. The host must also invoke
the deletion route when processing a consent revocation or erasure request so
retained observations and derived output are removed without waiting for a
later report read.

## Generation, privacy, and response

`GET /v1/enterprise-insights` accepts no query parameters, date ranges, filters,
or caller-selected slices. It lazily generates at most one result for the most
recent completed Monday-to-Monday UTC week and caches that result. Late
observations do not alter an already-generated period. Only the current cached
period is retained. Revocation or deletion removes cached output and places
that period in a suppressed state so it cannot be regenerated for comparison.
The next completed period is computed from then-current consented observations.

Before a conclusion is computed, PAMHA checks distinct active subjects in every
used weekday, age-band, organisational-unit, and observed combination of those
slices. A slice below 20 subjects suppresses the affected conclusions; missing
or inconsistent context fails closed. Responses never include subject IDs,
observations, counts, cohort sizes, sample sizes, scores, percentages, scales,
or participation rates.

Each response contains the fixed catalogue:

* `weekday_pattern`
* `trend_vs_prior`
* `sleep_energy_pattern`
* `connection_pattern`
* `recovery_after_peaks`
* `seasonal_pattern`
* `programme_uptake_signal`

Programme uptake is always `insufficient_evidence` in v1 because no approved
uptake data source is configured. The response includes chart/table-ready
qualitative objects only:

```json
{
  "contract_version": "v1",
  "period_start": "2026-11-30T00:00:00+00:00",
  "period_end": "2026-12-07T00:00:00+00:00",
  "methodology_status": "provisional-not-clinically-validated-v1",
  "insights": [{
    "insight_id": "weekday_pattern",
    "category": "weekday_pattern",
    "state": "insufficient_evidence",
    "conclusion": "There is not enough suitably protected evidence to describe this pattern.",
    "visualisation": {
      "type": "qualitative_trend",
      "title": "Weekday pattern",
      "items": [{
        "label": "Observed pattern",
        "state": "insufficient_evidence",
        "description": "There is not enough suitably protected evidence to describe this pattern."
      }]
    }
  }]
}
```

Supported `visualisation.type` values are `qualitative_trend`,
`insight_matrix`, and `action_table`. States are `improving`, `stable`,
`needs_attention`, `mixed`, and `insufficient_evidence`. Consumers render these
objects as supplied and must not infer numerical values or change their
meaning. PAMHA's existing Insights and Score engines provide the underlying
descriptive and structured-indicator calculations; no external HR analytics
service performs the conclusions.

## Production dependencies

Deployments must provide the `employer_insights` application through the
first-party production service-provider contract, implement readiness against
the consent authority and migration state, and configure the existing shared
authenticator, distributed rate limiter, audit sink, and tenant-bound
PostgreSQL database. Apply migration
`011_employer_insights.sql` before the service starts. No scheduler or
participant/seed data is added; generation is triggered only by the fixed
weekly read route.
