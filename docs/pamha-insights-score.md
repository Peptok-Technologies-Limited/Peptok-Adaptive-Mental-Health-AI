# PAMHA-Insights and PAMHA-Score

## Scope and current state

PAMHA-Score is a deterministic engine over versioned, explicitly authorized structured self-report indicators. PAMHA-Insights compares structured indicator histories and platform-supplied topic tags. They are separate Python packages with WSGI adapters and a shared SDK; neither depends on a chatbot or platform database. Both require a trusted authentication adapter and a purpose-specific consent verifier.

This implementation is a product prototype, not a validated psychometric or clinical instrument. It does not diagnose, estimate clinical severity, establish that a person is mentally well, or replace a qualified professional. The provisional 0-100 values must not be used for eligibility, employment, insurance, access to care, or other consequential decisions. Human and safety workflows are not implemented here.

## PAMHA-Score methodology

Methodology identifier: `provisional-self-report-v1`.

### Response scales and indicators

All score inputs must be explicitly classified as `direct_report`; `platform_derived` and `model_inferred` observations are excluded from calculation. Each indicator is a bounded numeric self-report supplied by the platform. API consumers should label the endpoints in their own experience before submitting values; the API does not infer a person's response from raw text.

The current response anchors are provisional: 1-5 items use 1 as the least favourable reported state and 5 as the most favourable state, unless an indicator is reverse-keyed. Frequency/impact items use 0 for none/not at all and 4 for very frequent/severe. Indicator definitions and bounds are in [wellbeing-indicators-v1.json](../configs/wellbeing-indicators-v1.json).

| Dimension | Indicators | Scale / direction |
| --- | --- | --- |
| Emotional wellbeing | `mood_valence` | 1-5, higher favourable |
| Stress | `stress_level`, `stress_manageability` | `stress_level` 0-4, reverse-keyed; manageability 1-5, higher favourable |
| Anxiety indicators | `worry_frequency`, `anxiety_impact` | 0-4, reverse-keyed |
| Sleep and energy | `sleep_quality`, `energy_level` | 1-5, higher favourable |
| Social connection | `perceived_support`, `loneliness_frequency` | support 1-5, higher favourable; loneliness 0-4, reverse-keyed |
| Daily functioning | `daily_functioning`, `concentration` | 1-5, higher favourable |
| Coping and resilience | `coping_confidence`, `recovery_confidence` | 1-5, higher favourable |

These generic items are not validated questionnaire items. They are intentionally not copied from third-party scales.

### Normalization and aggregation

For response $x$ with configured minimum $a$ and maximum $b$:

$$
N(x) = 100 \times \frac{x-a}{b-a}
$$

For reverse-keyed indicators, $N_{rev}(x)=100-N(x)$. Values outside the declared response range are rejected. For multiple responses to the same indicator on a day, the engine first takes their arithmetic mean, then normalizes it. The indicator score is the unweighted mean of its observed daily normalized values. The dimension score is the unweighted mean of its observed indicator scores. The overall score is the unweighted mean of available dimension scores; indicators and dimensions have equal weights within their respective levels. No outcome is imputed for missing indicators or dimensions.

An overall score is produced only when at least five of the seven dimensions have observations and the period has observations on at least three distinct days (one day minimum for the 1-day period). Otherwise `status` is `insufficient_data` and `overall_score` is null. Available dimension scores and coverage remain visible. Periods are 1, 7, or 30 days ending at the request's timezone-aware `as_of` timestamp; out-of-window and future observations are ignored.

Every score response explicitly includes `clinical_validation_status: "not_clinically_validated"` and limitations. Consumers must preserve that status when displaying or storing results; the score is not a validated screening instrument or clinical assessment.

`data_coverage = observed indicator count / 13`. `temporal_coverage = min(1, distinct observed days / period days)`. `coverage_confidence = data_coverage * temporal_coverage`. This is a coverage proxy, not statistical confidence, calibration, clinical certainty, or probability that a score is true. Refresh frequency is caller-controlled; no automatic daily job is included.

A previous score and change are returned only when the previous stored result has the same period length and methodology version. The deterministic calculation is owned by PAMHA-Score; no LLM can set or override a score. A timestamped `score_id` is non-deterministic metadata; with the same observations and method version the score values and coverage are deterministic.

### Storage, consent and deletion

`POST /v1/scores/calculate` requires `scores:calculate` and an active consent reference scoped to the `wellbeing_score` purpose. `POST /v1/scores/history` requires `scores:history:read` and re-checks active consent. `POST /v1/scores/history/delete` requires `scores:history:delete` and remains available after consent is withdrawn. Tenant ID is derived only from verified credentials.

The SQLite repository stores derived reports and their consent reference, not raw observations, journals, or conversations. It scopes every query and delete by tenant plus subject. This is a development repository, not a production database authorization boundary. Production deployments must use enforced tenant isolation, encryption at rest, backups/deletion propagation, and audited access controls.

Current table: `score_records(tenant_id TEXT, score_id TEXT, subject_ref TEXT, period_end TEXT, calculated_at TEXT, result_json TEXT)`. The composite primary key is `(tenant_id, score_id)` and the history index is `(tenant_id, subject_ref, calculated_at DESC)`. `result_json` contains the derived report and consent reference, not raw observations. This SQLite schema is not a production migration or database-enforced authorization policy.

## PAMHA-Insights methodology

Methodology identifier: `evidence-trends-v1`. Structured indicator trends and recurring supplied topic tags are deterministic. Adapters may supply normalized indicators and opaque evidence references. `topic_codes` are supplied by an authorized platform or a separately evaluated classifier; a topic code is never evidence that a cause or diagnosis exists. Reports that opt into additional analyses combine the applicable identifiers (`habit-log-summary-v1` and/or `journal-patterns-model-v1`) with the base identifier; individual insights also retain their own method version.

For each indicator and origin, the engine groups observations by UTC calendar day, averages same-day values, normalizes with the shared Score definitions, and compares an equal-weighted mean over the recent window with the immediately preceding equal-length window. Windows are 7 or 30 days. It emits a trend only with at least three distinct observed days in each window and an absolute normalized change of at least 15 points. Lower reverse-keyed stress/worry/impact values therefore yield a favourable normalized movement. A positive/negative comparison describes direction only; it does not establish cause, significance, or a clinical change.

Recurring topic output requires the same normalized tag on at least three distinct days in the recent window. It reports the tag and count, never extracts or returns raw text. Direct reports are marked `directly_reported`; model-inferred records remain `inferred`. Platform-derived records are excluded and counted. Evidence references, time windows, confidence basis, limitations, and suggested next steps are included in each insight. Confidence is a capped observed-day coverage measure, not model calibration or truth probability.

Observed changes and recurring topics remain available without model inference. Optional habit analysis reports only recorded completion counts against the user's weekly target; it does not interpret missed entries or infer why a habit changed. No insight is not evidence that a person's wellbeing is stable. Change recommendations are generic, optional suggestions; no content catalogue, recommendation ranking, crisis detector, or PAMHA-Safety integration is included. Integrators must not depend on these modules for suicide/self-harm, abuse, safeguarding, or crisis triage. Configure and operate safety escalation separately for each platform and jurisdiction.

`POST /v1/insights/generate` requires `insights:generate` and active consent scoped to `wellbeing_insights`. Journal and habit analysis are separately opt-in via `include_journal_analysis` and `include_habit_analysis`; each requires additional active consent for `pamha.journal_analysis` or `pamha.habit_analysis`, respectively. The server loads private journal and habit records through a configured history provider (for example, `CopingToolsService`), which also enforces its own read scope and collection-purpose consent. Raw journal text is not accepted in the HTTP request or returned in the report. Journal analysis requires a pinned `wellbeing_journal_analysis` model binding and the `PAMHAJournalAnalysisProvider` from `create_model_backed_providers`; with journal entries but no configured model, the request fails as unavailable. Model-generated observations are evidence-linked paraphrases, not calibrated predictions; their `confidence` is null. Habit summaries are deterministic and only count recorded completion dates. Reports are returned to the caller and not persisted by this module. The integrating platform controls display, retention, correction/deletion, and audit storage.

## Route summary

| Route | Required scope | Purpose |
| --- | --- | --- |
| `POST /v1/scores/calculate` | `scores:calculate` plus active `wellbeing_score` consent | Calculate and persist a derived report |
| `POST /v1/scores/history` | `scores:history:read` plus active `wellbeing_score` consent | Read up to 500 tenant/subject-scoped reports |
| `POST /v1/scores/history/delete` | `scores:history:delete` | Delete derived reports for a tenant/subject after consent withdrawal or deletion request |
| `POST /v1/insights/generate` | `insights:generate` plus active `wellbeing_insights` consent | Generate an evidence-grounded descriptive report; no persistence |

The insights request may additionally set `include_journal_analysis` and/or `include_habit_analysis` to `true`. These flags default to `false`. A journal-enabled deployment must pass a journal/habit history provider and a configured `PAMHAJournalAnalysisProvider` to `WellbeingInsightService`; the model binding ID is `wellbeing_journal_analysis`. Journal analysis is limited to 20 entries and 12,000 total text characters per request. Habit analysis is limited to 100 records. Exceeding these bounds returns an unavailable response rather than silently truncating the history.

Every route requires the authenticator to return a verified `TenantPrincipal`; tenant ID is added to responses from that principal, never trusted from JSON. Errors use JSON with an `error` code and, when safe, a `message`; statuses include request/auth errors, 503 `analysis_unavailable` for configured analysis/source outages, and a generic 500 `processing_error`. Deploy behind TLS, rate limiting, and a production WSGI server.

## Instruments and evidence roadmap

The provisional indicators above are not validated scales. Candidate instruments require an instrument-by-instrument review of population validity, language validation, response burden, intended use, scoring rules, safety implications, and terms for redistribution, digital display, adaptation, translation, and commercial use. PAMHA does not currently incorporate questionnaire items from these instruments.

- **WHO-5 Well-Being Index:** the WHO describes a five-item self-report well-being measure with a two-week recall period and six response points. The WHO publication page lists CC BY-NC-SA 3.0; the non-commercial restriction is incompatible with ordinary commercial licensing without separate permission. Treat as research-only for this product unless written rights are obtained. [WHO publication](https://www.who.int/publications/m/item/WHO-UCN-MSD-MHE-2024.01).
- **DASS / DASS-21:** the Psychology Foundation of Australia describes the DASS questionnaire as public domain. The short form measures depression, anxiety, and stress and is symptom-focused, so it must not be repurposed as a general wellbeing score or presented diagnostically by PAMHA. Confirm the exact form, translations, scoring, manual rights, population validity, and commercial deployment terms with qualified reviewers before use. [Official DASS site](https://www2.psy.unsw.edu.au/dass/).
- **PHQ screeners:** the official PHQ Screeners site says its screeners and translations may be reproduced, translated, displayed, or distributed without permission. The site frames them as clinical screening/diagnostic tools; use would require clinical governance and must not be folded into the provisional wellbeing score or shown as a PAMHA diagnosis. [Official PHQ Screeners](https://www.phqscreeners.com/select-screener).

No third-party instrument is loaded into the catalogue, and these notes are not legal advice or proof of licensing. Re-check source terms before each product release. Obtain review from qualified mental-health professionals and psychometricians before changing the item set, thresholds, weights, or intended uses. Validate reliability, measurement invariance, responsiveness, bias, comprehension, and harms in appropriately governed studies before making validity claims.

## API and integration

The JSON contracts are [score-v1.schema.json](../configs/score-v1.schema.json) and [insights-v1.schema.json](../configs/insights-v1.schema.json). The Python SDK exposes `calculate_score`, `score_history`, `delete_scores`, and `generate_insights`. Each integration supplies its authentication verifier and token provider; tenant identity is never accepted from request JSON. Rate limiting, tenant credentials, production key management, at-rest encryption, audit log infrastructure, role administration, deployment packaging, and scheduled aggregation remain deployment responsibilities.

Example direct-report score request, entirely synthetic:

```json
{
  "contract_version": "v1",
  "subject_ref": "synthetic-pseudonymous-subject",
  "consent_ref": "synthetic-purpose-specific-consent",
  "as_of": "2026-11-08T12:00:00+00:00",
  "period_days": 7,
  "observations": [
    {"observation_id": "synthetic-mood-1", "indicator_code": "mood_valence", "value": 4, "observed_at": "2026-11-08T09:00:00+00:00", "origin": "direct_report"},
    {"observation_id": "synthetic-stress-1", "indicator_code": "stress_level", "value": 1, "observed_at": "2026-11-08T09:00:00+00:00", "origin": "direct_report"}
  ]
}
```

This two-indicator sample returns `insufficient_data`; it is not a score demonstration. Development demonstrations must remain synthetic and must not be presented as performance evidence. See [synthetic Score reports](examples/score-and-insights-demo-v1.json) and a [synthetic Insights report](examples/insights-demo-v1.json).
