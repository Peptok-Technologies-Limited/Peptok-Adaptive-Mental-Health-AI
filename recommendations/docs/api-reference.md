# Recommendations API reference

`create_wsgi_app` exposes a versioned WSGI adapter under `/v1/recommendations`. Every request requires `Authorization: Bearer <platform-token>`. The injected authenticator must validate the token and return a trusted `TenantPrincipal`; callers cannot select a tenant in the request body. Write requests require `Content-Type: application/json`, a valid `Content-Length`, and a JSON object. The default body limit is 262,144 bytes and can be changed at app construction. Responses include no-store/security headers.

All paths below are relative to `/v1/recommendations`. Query strings are URL-encoded. Private records require the relevant `subject_ref` and `consent_ref`; these are opaque references, not credentials. The caller must enforce appropriate consent collection and revocation.

## Recommendation intelligence

These endpoints require an injected `RecommendationIntelligenceService`. Generation requires an affirmative, current PAMHA-Safety decision and recommendation-personalization consent. Context facts use short normalized codes; raw journal entries and conversation narratives are not accepted. The authenticated `TenantPrincipal` selects tenant scope; request bodies cannot override the tenant.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/generate` | Generate recommendations from `{ "request": { "subject_ref", "consent_ref", "facts": [], "focus_pillars": [], "limit" } }`. |
| POST | `/refresh` | Re-evaluate the same request contract for a fresh result. |
| GET | `/status` | Report enabled pillars, ranking version, configured context sources, and Safety adapter status. |
| GET | `/{recommendation_id}?subject_ref=...` | Retrieve an owned recommendation record. |
| GET | `/{recommendation_id}/explain?subject_ref=...` | Retrieve explanation and limitations. |
| POST | `/explain` | Explain with `{ "recommendation_id", "subject_ref" }`. |
| GET | `/history?subject_ref=...&limit=...` | List recommendation records, limited to 100. |
| POST | `/history/reset` | Delete recommendation history and related decision/feedback metadata for `{ "subject_ref", "consent_ref" }`. |
| GET | `/preferences?subject_ref=...&consent_ref=...` | Read consented, versioned user preferences. |
| POST | `/preferences` | Save `{ "subject_ref", "consent_ref", "preferences": { ... }, "expected_version": 1 }`; omit `expected_version` on create and provide it on update. |
| POST | `/dismiss` | Record dismissal with `{ "subject_ref", "consent_ref", "recommendation_id" }`. |
| POST | `/{recommendation_id}/feedback` | Submit consented feedback using `{ "subject_ref", "consent_ref", "feedback": { ... } }`. |
| POST | `/privacy` | Erase recommendation-owned records for `{ "subject_ref" }`; requires the host's privacy-erasure scope. |
| GET | `/v1/health` | Unauthenticated process liveness only; it does not check dependencies. |

Use the [intelligence documentation](../intelligence/README.md) for fact provenance, eligibility, Safety behavior, ranking semantics, and evaluation limits. The response's `ranking.factor_match_score` is an uncalibrated heuristic, not a probability. A `high_relevance` label is not clinical urgency; it is distinct from the central record's optional `relevance_score`, confidence, engagement, and clinical effectiveness.

The API does not include tenant registration/credential issuance, consent creation/withdrawal, production usage analytics, or cursor-based pagination. The integrating operator provisions the `TenantPrincipal`, scopes, consent verifier, and tenant policy out of band. The limited reference evaluation reports are described below; do not treat liveness or `GET /status` as usage or readiness reporting.

## Practical support resources

`GET /resources?language=...&locale=...&jurisdiction=...&region=...&category=...&cultural_context=...` uses an optional injected `SupportResourceDirectory` and the existing `recommendations:content:read` scope. The deployment-configured catalog is defined by [practical-support-resource.schema.json](../schemas/practical-support-resource.schema.json); the starter configuration at `configs/practical_support_resources.json` deliberately contains no resources. Results require exact language, jurisdiction, and region matches (and exact locale and operator-defined cultural-context tag when provided), active status, explicit eligible status, verified status, and a verification timestamp within the configured maximum age (90 days by default). If no directory is injected, the API returns HTTP 503 with `status: "unavailable"` and `reason: "not_configured"`. A configured directory with no eligible matches returns HTTP 200 with `status: "no_match"` and an empty `items` array.

This is discovery plumbing only: PAMHA supplies no local service listings and makes no claim that any resource, translation, or clinical content has been reviewed. Deployers must populate the catalog from authoritative sources, independently verify provenance, availability, eligibility and regional/language fit, and keep verification timestamps current. Eligibility criteria are catalog metadata, not an individualized eligibility determination.

## Evaluation events and reports

These routes are available only when the corresponding evaluation service is injected. Event writes require the `recommendations:evaluation:events:write` scope and current consent for `pamha.recommendations.evaluation_analytics`. Event reports require `recommendations:evaluation:reports:read`; event records are tenant-scoped and the minimum-cohort setting suppresses small-cohort results. Reports accept only one complete, closed UTC calendar month (`since` inclusive and `until` exclusive); omitting both selects the prior month. Releases are persisted once with query and policy identities; feedback reports expose tenant-wide relevance/usefulness rates only, with no subgroup breakdowns. The accepted event object is defined in [event.schema.json](../evaluation/event.schema.json); unknown fields and narrative/free-text are rejected.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/evaluation/events` | Submit a consented, metadata-only event. Lifecycle events must reference an existing owned recommendation and its pillar; identical event IDs are idempotent. |
| GET | `/evaluation/report?since=...&until=...` | Read the immutable monthly aggregate for the authenticated tenant; the reference implementation is capped and suppresses a report if the event cap is reached. |
| GET | `/evaluation/feedback-report?since=...&until=...` | Read a separate immutable monthly relevance/usefulness aggregate; latest explicit response per subject/recommendation is counted, with small cohorts suppressed. |
| GET | `/evaluation/operations` | Read in-process request metrics for the authenticated tenant; requires `recommendations:operations:metrics:read` and `RequestMetrics` injection. |

Wellbeing-outcome collection is separate from the event stream and requires an injected `RecommendationOutcomeAnalytics`, the `recommendations:evaluation:outcomes:write` or `recommendations:evaluation:outcomes:read` scope, and current consent for `pamha.recommendations.wellbeing_outcomes`.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/evaluation/outcomes` | Submit a total score for a configured protocol/timepoint. Only the score and metadata are accepted; item responses and narrative are rejected. |
| GET | `/evaluation/outcomes/report?protocol_ref=...` | Read a minimum-cohort-suppressed, descriptive paired-change report after the configured protocol is closed. |

Outcome protocols must be deployment-configured with an externally reviewed measure/version, score bounds and direction, protocol/ethics references, and fixed baseline/follow-up timepoints. Controlled designs additionally require a trusted assignment provider; callers cannot select an arm. The report presents descriptive within-arm change and, for controlled protocols, a descriptive between-arm difference. It performs no statistical inference and does not establish that PAMHA or a recommendation caused benefit. See [outcome-assessment.schema.json](../evaluation/outcome-assessment.schema.json) and the [evaluation reference](../evaluation/README.md).

User-defined wellbeing goals require separate current consent for `pamha.recommendations.user_wellbeing_goals` and separate `recommendations:evaluation:goals:write` and `recommendations:evaluation:goals:read` scopes. Goal and check-in records are restricted to their tenant and owner and are re-authorized against current consent on every operation. A goal consists of a short label, a bounded numeric target, and a supported neutral unit; check-ins accept only a numeric self-reported value between zero and that target. Free-text notes/journals, clinical scales, autonomous ranking, and reminder delivery are not supported. Each subject is limited to 20 goals, 100 check-ins per goal, and 500 check-ins total.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/evaluation/goals` | Create an idempotent user-defined goal. |
| POST | `/evaluation/goals/{goal_ref}/check-ins` | Record an idempotent numeric self-report for the owned goal. |
| GET | `/evaluation/goals?subject_ref=...&consent_ref=...` | Read the subject's own bounded goal history and latest progress as descriptive self-reported data. |

Payloads are defined by [user-wellbeing-goal.schema.json](../evaluation/user-wellbeing-goal.schema.json) and [user-wellbeing-goal-checkin.schema.json](../evaluation/user-wellbeing-goal-checkin.schema.json). Progress is descriptive only and does not establish cause or clinical benefit.

These are reference integrations, not production analytics systems. Integrators submit events and outcomes; generated/delivered events are not automatically captured by PAMHA-Core. Event summaries are caller-reported, metrics are not durable/tamper-proof, and SQLite is not encrypted at rest. The synthetic dataset and offline metric semantics are documented in the [evaluation reference](../evaluation/README.md). Engagement, feedback, and descriptive self-reported change do not establish clinical effectiveness.

## Rate limiting and authentication responses

The WSGI app accepts an optional `TenantRateLimiter` dependency. `SlidingWindowTenantRateLimiter` is a bounded, process-local implementation for development/single-process deployments. When configured, authenticated tenant traffic over its configured limit returns `429 rate_limited` and an integer `Retry-After` header. The limiter does not count unauthenticated requests and cannot coordinate across workers or replicas. Production must enforce gateway/IP limits and a shared distributed tenant quota. Invalid/missing credentials return a generic `401` with `WWW-Authenticate: Bearer`; do not rely on that response as proof that a credential is otherwise valid.

## Content

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/content` | Search with `q`, `category`, `format`, `language`, `age_group`, `geography`, `tag`, `limit`. |
| POST | `/content` | Create `{ "content": { ... } }`; creates a draft. |
| GET | `/content/{content_id}` | Retrieve a catalog record. |
| PUT | `/content/{content_id}` | Versioned update `{ "expected_version": 1, "content": { ... } }`; resets approvals. |
| GET | `/content/categories` | List supported categories. |
| GET | `/content/categories/{category}` | Browse an eligible category. |
| GET | `/content/outdated?review_before=...` | Find records due for review. |
| POST | `/content/{id}/status` | Change status with `status` and `expected_version`. |
| POST | `/content/{id}/source-verification` | Record verifier status, `verification_ref`, `checked_at`, version. |
| POST | `/content/{id}/rights` | Record permissions, `review_ref`, `reviewed_at`, version. |
| POST | `/content/{id}/availability` | Update availability with status and expected version. |
| GET | `/content/{id}/availability` | Retrieve delivery eligibility/availability. |
| GET | `/content/{id}/related` | Find related catalogue records. |

## Coping tools

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/coping/tools` | List supported tool types. |
| POST / GET | `/coping/journal` | Create `{subject_ref, consent_ref, entry}` or list entries with those refs in query. |
| GET / POST | `/coping/journal/prompts` | Read or add consented prompts. |
| GET / PUT / DELETE | `/coping/journal/{entry_id}` | Read/update a versioned entry or delete it. |
| POST / GET | `/coping/gratitude` | Create or list gratitude entries. |
| POST / GET | `/coping/gratitude/prompts` | Add or list prompts. |
| POST | `/coping/gratitude/goals` | Set a goal; no reminder is sent unless separately integrated. |
| POST | `/coping/breathing/sessions` | Start a bounded session. |
| POST | `/coping/breathing/sessions/{id}/complete` | Complete a session. |
| POST / GET | `/coping/habits` | Create or list habits. |
| POST | `/coping/habits/{id}/completions` | Record a completion date. |
| PUT / DELETE | `/coping/habits/{id}` | Versioned update or delete. |

## Professional Help

| Method | Path | Purpose |
| --- | --- | --- |
| POST / GET | `/professionals` | Register a provider record or search verified active providers. |
| POST | `/professionals/matching` | Preference-based matching; requires subject/consent refs and user-stated `needs`. |
| GET | `/professionals/{id}/verification` | Retrieve current verifier status. |
| POST / GET | `/preparations` | Create a consented private preparation record or retrieve it by ID/query refs. |
| POST | `/preparations/{id}/share` | Prepare explicitly selected fields with separate share consent; does not transmit. |
| POST | `/referrals` | Create a user-requested referral. |
| POST | `/referrals/{id}/status` | Apply an authorized referral status transition. |
| GET | `/bookings/availability` | Get availability from configured booking provider. |
| POST | `/bookings` | Request booking through configured provider. |
| GET / DELETE | `/bookings/{id}` | Read or cancel through configured provider. |
| POST | `/escalations` | Request a Safety-authorized, configured human handoff. |

## Support Groups, feedback, and privacy

| Method | Path | Purpose |
| --- | --- | --- |
| POST / GET | `/groups` | Create a group record or search eligible moderated groups. |
| GET | `/groups/{id}?age=...` | Retrieve details only after age eligibility check. |
| POST | `/groups/{id}/status` | Set group lifecycle status. |
| POST | `/groups/{id}/memberships` | Request membership with subject, consent, and age. |
| POST | `/memberships/{id}/status` | Request/approve/join/leave/reject with expected version and owner context as required. |
| POST | `/groups/{id}/reports` | Submit a metadata-only safety report reference. |
| POST | `/feedback` | Submit consented recommendation feedback. |
| GET | `/audit` | Read tenant-scoped metadata audit events. |
| POST | `/privacy` | Erase a subject's owned recommendation records/history. |

## Responses and errors

Successful requests return JSON and the operation's appropriate 200, 201, or 202 status. The service returns structured errors for unsupported media types (415), oversized requests (413), missing content length (411), invalid input (422), authentication failure (401), denied scope/consent (403), missing records (404), conflicts/version errors (409), unavailable external providers (503), and unexpected internal failures (500). Error messages should not be used as control flow. A provider timeout/failure is not converted into a successful booking, referral, or escalation.

The WSGI interface is a reference adapter, not a complete OpenAPI contract or a production server configuration. Deploy behind a maintained WSGI server and platform gateway with TLS, rate limits, monitoring, and request timeouts.
