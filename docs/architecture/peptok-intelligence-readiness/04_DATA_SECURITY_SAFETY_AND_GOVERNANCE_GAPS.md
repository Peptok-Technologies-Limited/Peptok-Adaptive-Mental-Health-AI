# Data, Security, Safety and Governance Gaps

## Current governance posture

PAMHA has useful controls in code: tenant-scoped principals, engine purpose/scope checks, consent-verifier protocols, request-size limits, no-store responses, provenance-aware state, revocation/retraction mechanisms, fail-closed unconfigured paths and bounded output contracts. Peptok owns user-facing consent, access control, data records, audits and deletion initiation for its wellbeing/recommendation flows. These controls are not yet a unified, tested cross-repository operating model.

The actual local registry is not an approved-data register yet: its current read-only aggregate state is 11 pending/unprocessed documents; both source records have unknown AI-training and commercial-ML permissions; approval and processing history tables are empty. The candidate corpus report has 716,439 extracted documents and zero eligible documents. Raw and quarantined content was not opened or quoted for this audit.

The audit does not determine legal basis or make a clinical/regulatory classification. Qualified privacy, legal, clinical and security owners must decide jurisdictional obligations and approved use.

## Required controls by lifecycle

| Lifecycle / risk | Gap | Required control and evidence before release |
|---|---|---|
| Source acquisition and training rights | Dataset presence and public availability do not prove training, commercial, derivative-output or redistribution rights. Permissions are currently unknown in registry. | Per-source and, where needed, per-document evidence of rights, license/version, acquisition, purpose, jurisdiction, expiry, exclusions, attribution, and legal/privacy/clinical review. Reject unresolved/expired sources. Preserve immutable approval history. |
| Personal/sensitive data in corpus | Candidate data may include health narratives and identifiers. Hashes or aggregate counts do not anonymize the source. | Data protection impact assessment, provenance, minimization, direct/indirect identifier handling, re-identification test, sensitive-data policy, retention/deletion and lawful-use decision. No candidate training until sign-off. |
| Separation of training, evaluation and production | No approved held-out evaluation data or model artifacts were found. | Separate access-controlled train/dev/test sources, leakage/deduplication checks, immutable split manifests and evaluation-only consent/rights. Prevent production data from silently becoming training data. |
| User consent | Consent UX is Peptok-owned; purpose and reference mapping to PAMHA is not unified. | Consent receipt carries purpose, version, fields, recipient/provider, retention, revocation and timestamps. Enforce at both request and processing boundary; optional modalities default off. |
| Identity and tenant isolation | Peptok opaque subject and PAMHA tenant principal need a trusted mapping. | Short-lived service credentials, audience/scope restrictions, tenant allowlists, collision-resistant subject references, access reviews, key rotation and automated cross-tenant negative tests. |
| Data in transit / at rest | Source code describes TLS expectation and safe response headers, but actual deployment configuration, keys and storage encryption were not verified. | Enforce TLS, validate certificates, managed secrets/KMS, storage encryption, least privilege and environment separation; capture deployment evidence. |
| Logging and telemetry | User free text, journal, messages and identifiers are highly sensitive. | Content-free logs by default. Redact prompts/responses; use non-identifying request IDs; restrict access, retention and export. Prove no payload in exception/APM/metrics logs. |
| Journal and conversation data | PAMHA has optional journal analysis and generic inference; Peptok messaging is active but no message intelligence path was found. | Separate opt-in and retention for journal text. Keep private messages outside analysis/training by default. Require a distinct product and clinical/privacy decision before any message processing. |
| Recommender privacy | Recommendation consent exists and deletion route exists, but shared completion semantics and full-service erasure are unproven. | Consent recheck at processing and response; record processor/model version; deterministic deletion with receipts, retry queue, terminal state and subprocessor propagation. Prevent recommendations after withdrawal. |
| Correction and withdrawal | User edits, corrected check-ins and consent withdrawal must flow to longitudinal state and cached outputs. | Source event correction/retraction API; idempotent propagation; invalidation of snapshots/reports; audit evidence; defined handling of derived output retention. |
| Model memorization and extraction | No trained model or privacy evaluation exists. | Before any model launch, run extraction/membership-inference and memorization assessments appropriate to model/data; evaluate privacy-preserving training options if needed; document residual risks and incident process. |
| External providers | No provider/model strategy, signed data-processing terms or regional configuration was verified. | Provider inventory, DPA/BAA as applicable, region, subprocessor list, retention/training-use terms, incident SLA, audit rights, model/version change notifications, opt-out and deletion confirmation. |
| Content and knowledge safety | No production approved knowledge corpus or end-to-end content review link was evidenced. | Editorial owner, source licensing, version/expiry, clinical review where relevant, citation trace, unsafe-content escalation and stale-content removal. |
| Risk/crisis workflow | PAMHA Risk engine relays an external assessor and host escalation; it does not detect or diagnose risk. No staffed escalation proof exists. | Jurisdiction-specific and clinically governed assessment, staffed response, handoff SLA, acknowledgement, downtime and missed-alert procedures, simulation drills, incident review and clear UI wording. Never rely on model output as the sole crisis response. |
| Clinical review | Clinical engine boundary is not evidence of an operational reviewer or regulated workflow. | Named clinical owner, scope of practice, reviewer qualification, audit trail, human override, documentation, escalation and liability review. No autonomous clinical decision until independently approved. |
| Enterprise aggregation | Small-cell suppression alone may not prevent repeated-query differencing or inference. | Peptok authorizes aggregation; PAMHA sees only necessary cohort inputs. Set minimum cohort by risk, suppress complementary cells, limit repeated queries, test differencing, deny individual reports and keep outputs from employer-level decisions. |
| User rights and transparency | Cross-service subject export, access, correction and deletion semantics are not unified. | Published data map and user-facing explanation of what is sent, why, provider, retention, output limits, access/correction/revocation/deletion process and contact path. |
| Incident response | No joint PAMHA–Peptok breach/safety incident runbook was evidenced. | Named on-call owners, severity matrix, containment, provider notification, user/regulator communication review, evidence retention, rollback and post-incident action tracking. |

## Non-negotiable minimization boundaries

- Do not infer mental-health state from social graphs, feed clicks, message volume, presence, productivity or employee behavior.
- Do not route private message contents into PAMHA by default. Message reporting and moderation remain Peptok-owned.
- Do not send direct identifiers where a purpose-bound opaque reference is sufficient.
- Do not share source journal text with an external provider until separate consent, minimization, retention and vendor terms are approved.
- Do not use any Peptok or PAMHA production user data for model training absent a separate, documented legal/privacy and product approval.
- Do not present descriptive trends, labels or suggestions as diagnoses, treatment, clinical urgency or causal explanations.

## Release-blocking security tests

1. Missing, expired, wrong-purpose and revoked consent each reject; revocation racing with provider processing prevents result display and triggers deletion where applicable.
2. Tenant A credentials cannot read, infer, delete or obtain metrics for Tenant B.
3. Malformed, oversized, duplicate-key, unknown-field, stale-version and invalid-reference inputs reject with no partial state write.
4. Unavailable provider/model returns explicit `unavailable`/HTTP error; no generic fallback or misleading empty result.
5. Logs, traces and metrics contain no journal/message text, personal identifiers, tokens or stable subject references.
6. Provider timeout, duplicate retry and partial deletion have durable, observable and user-communicable states.
7. Public-content classifier outputs cannot directly remove content or suspend an account; human review and appeal remain available.
8. Repeated enterprise queries cannot reconstruct suppressed cohorts; no individual-level output can be produced.

## Accountability

- **Peptok:** identity, consent UX/source of truth, application data, user rights interface, moderation and escalation decisions, notification channels, audit of user-visible actions.
- **PAMHA:** service access control, request validation, model/provider safety, bounded outputs, processing audit, accepted-data retention and deletion, model/version inventory.
- **Joint:** data mapping, consent/purpose contract, incident coordination, service-provider oversight, release approval and evidence preservation.
- **External model/provider:** only duties explicitly accepted in contracts; Peptok/PAMHA retain accountability for choosing and monitoring the provider.
