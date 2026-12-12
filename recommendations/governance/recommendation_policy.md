# Recommendation governance

## Authority and boundaries

The four pillars in `taxonomy/recommendation_pillars.json` are the stable top-level recommendation taxonomy. PAMHA-Adapt is the intended coordinator; this repository includes a recommendations-scoped reference coordinator with candidate generation and explainable heuristic ranking. It is not the platform-wide Adapt module, clinical decision-making, or a deployed service. Live external integrations are not installed. This specification and reference code do not establish clinical validation or production readiness.

Recommendations are optional support/resources, not diagnosis, treatment, clinical triage, or a claim that an intervention is effective. Relevance, priority, engagement, completion, and user-reported usefulness are not clinical effectiveness outcomes. Never infer treatment response from engagement.

## Safety is authoritative

PAMHA-Safety owns safety assessment and policy. Ordinary recommendation logic must not determine or downgrade safety status. A Safety decision to restrict, withhold, or escalate overrides all ordinary recommendations. Do not mix crisis escalation into an ordinary pillar ranking or present an ineligible coping activity as a crisis response. Human escalation must be an explicit, auditable Safety handoff with appropriate jurisdiction and destination, not an automated promise of intervention.

## Professional and group eligibility

Professional discovery, matching, and booking must rely on PAMHA-Verify or an explicitly authorized verifier. Validate the specific credential and eligibility scope, jurisdiction, status, and verification freshness; state what has and has not been verified. Matching reflects user preferences, not a guarantee of therapeutic fit or outcome. A booking is available only through an authorized integration.

Support-group and facilitator records require current age/locale eligibility, safety/safeguarding arrangements, transparent moderation, and verification timestamps. Do not imply that peer support is professional care.

## Personalization and data minimization

Use only authorized inputs for the stated purpose: current wellbeing context, relevant Insights, Score history only when sufficient and appropriate, preferences, prior recommendation/feedback, age/locale constraints, and governed Knowledge references. Require purpose-specific consent for personal data and feedback. Treat unknown or stale data as unknown; do not infer missing age, location, diagnosis, or risk state. Minimize retention and avoid placing direct identifiers or free-text sensitive content in recommendation metadata.

## Catalog and provenance

Recommendation records use opaque resource references so integrating platforms supply their own licensed catalog items. Before delivery, check item rights, current source provenance, content review, locale, accessibility, and age suitability. Preserve the relevant Knowledge/source and module-evidence references when used. Schema validation alone is not eligibility approval.

## Evidence, licensing, and review

Evidence and source claims must be traceable to an identified source, locator/version, publication date where known, review date, and evidence classification. Do not invent evidence or present semantic relevance as evidence quality. Content intended for commercial display or processing must have explicitly reviewed commercial-use, AI-processing, and redistribution permissions as applicable; unknown or restricted terms are not approval. Knowledge access does not imply permission to train PAMHA-Core.

Require appropriate clinical/subject-matter review for clinical claims, medication or treatment information, screening instruments, sensitive coping activities, and any material that could affect crisis or safeguarding behavior. Reviews are version-bound, dated, and repeated after material changes. No content is clinically validated merely because it appears in the taxonomy or passes schema validation.

## Age, consent, and privacy

Use explicit supported-population metadata and verify it against authorized age/context where needed. Do not infer age or use adult resources for minors by default. Child and adolescent recommendations require age-appropriate design, applicable guardian/consent policy, safeguarding review, and jurisdiction-specific access controls. If required information is unknown, withhold personalization or select only resources explicitly safe for unknown context under approved policy.

Use personal wellbeing, preference, history, and feedback data only for a defined, consented purpose. Minimize fields and retention, keep identity and recommendation content separate, and propagate deletion/correction to stored records and derived caches. Do not store sensitive free text in recommendation metadata or send it to an external provider without an approved processing basis.

## Transparency and version lifecycle

Explain in understandable terms why an item is suggested, which authorized factors were used, material limitations, and whether a human/verification handoff is available. Do not imply certainty, diagnosis, treatment, guaranteed fit, or efficacy. Keep relevance, confidence, presentation priority, engagement, usefulness, and clinical outcomes distinct.

Use stable IDs and semantic versions. Maintain an audit trail for taxonomy, source, eligibility, review, and resource changes. Recheck time-sensitive content, credentials, referral destinations, group moderation/safety, and availability at the policy-defined interval. On expiry, withdrawal, rights change, or adverse safety review, stop serving the record and propagate removal through caches, indexes, and platform references. Record the removal outcome; do not silently substitute an unreviewed item.

## Evaluation

Measure exposure, engagement, user-reported relevance/usefulness, opt-out, and safety/eligibility failures separately. Make feedback optional, consent-governed, and retention-limited. Never describe these signals as symptom improvement, treatment effectiveness, or clinical outcomes without a separately designed and validated evaluation.

The optional outcome-measurement foundation accepts protocol-configured self-reported total scores and produces descriptive paired change only. It does not choose or validate instruments, determine clinical significance, estimate causal effects, or modify ranking. Any benefit claim requires appropriately powered and independently reviewed research with suitable controls, validated measures, ethics approval, and qualified oversight.
