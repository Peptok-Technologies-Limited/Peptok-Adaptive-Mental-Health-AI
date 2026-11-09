# Feedback and evaluation

## Feedback behavior

Feedback is tied to an existing recommendation, tenant, subject, consent, and feedback scope. Dismissal, not-relevant, and not-helpful signals may suppress that resource during the configured repeat-exclusion period. Other feedback is stored by the existing feedback service and does not change the clinical status of a user or resource.

Recommendation records, decisions, preferences, and feedback use configured retention and the tenant-scoped repository. History reset removes recommendation, decision, and feedback records for the authorized subject; integrating platforms must also handle their own copies, logs, caches, and backups.

## Evaluation boundaries

Suitable operational measures include eligible-candidate availability, empty-result rate, source/pillar unavailability, Safety-provider availability and latency, response latency, repeat suppression, per-pillar distribution, explicit dismissal, and user-reported relevance/usefulness. Segment and report only with appropriate consent, privacy safeguards, sufficient sample sizes, and documented purpose.

Engagement, completion, clicks, session length, and user-reported usefulness measure interaction or perceived relevance only. They are not clinical effectiveness, symptom improvement, treatment adherence, or proof of safety. Clinical outcome studies and clinical claims require separate governance, validated protocols, appropriate professional oversight, and applicable ethics/privacy review.

## Catalog maintenance

Evidence and source changes, content-rights expiry, verifier status expiry, group moderation/availability, and taxonomy or policy updates can invalidate candidates. Providers should recheck eligibility at delivery time and remove or refresh outdated records through the pillar services. No user feedback automatically establishes clinical efficacy or professional qualification.
