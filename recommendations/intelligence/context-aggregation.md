# Context aggregation

## Accepted context

`RecommendationRequest` accepts an opaque `subject_ref`, `consent_ref`, optional focus pillar IDs, an optional result limit, and `ContextFact` objects. A fact carries a unique ID, supported short-code key/value(s), source module, classification, source reference, timestamp, and consent reference.

Supported keys are `need`, `interest`, `goal`, `language`, `geography`, `age`, `age_group`, `format`, and `focus_pillar`. The contract intentionally rejects free-text narratives. Age is a bounded integer value. Fact provenance is retained for explanation and audit.

For direct request facts, only `platform` and `user` provenance is accepted; `user` facts must be direct reports, and `platform` facts must be direct reports or user preferences. `pamha_insights`, `pamha_score`, `pamha_memory`, and `pamha_knowledge` facts may enter only through a registered trusted adapter whose identity matches each returned fact.

## Consent and freshness

The configured consent verifier must affirm `pamha.recommendations.personalization` for the tenant, subject, and consent reference. Facts with a different consent reference, a future timestamp, or an age beyond the tenant policy's `context_max_age_days` are rejected. If consent cannot be verified, generation stops with an explicit authorization/provider error.

Optional context source failures are recorded by module ID in `unavailable_context_sources`; no values are synthesized. Raw journaling content, raw conversation text, direct identifiers, and sensitive narratives are outside this context contract.

## Provenance and interpretation

Facts retain source module, classification, source reference, timestamp, and fact ID. Explanations include provenance for matched factors but omit values, avoiding repetition of sensitive preference or need codes. Interpretation categorizes declared input as directly reported, preference, observed, inferred, or professional evidence; it does not generate inferences.

## Adapter obligations

An adapter must enforce tenant and subject scoping, purpose-limited consent, minimal disclosure, stable opaque references, freshness, and truthful provenance. It must return immutable normalized facts rather than personal narratives. Integration owners remain responsible for consent revocation propagation and source retention/deletion.
