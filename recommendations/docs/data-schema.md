# Recommendation schema reference

The JSON Schemas in `../schemas/` are the interoperable wire contracts. The Python dataclasses in `src/pamha_core/recommendations/models.py` provide executable construction and serialization checks, while `RecommendationValidationService` applies cross-record and taxonomy rules. Schema/model validity does not establish clinical appropriateness or effectiveness.

## Field groups

- **Identity/routing:** recommendation, pillar, category, optional subcategory, and type IDs.
- **Presentation:** title, description, transparent recommendation reason, delivery method, and opaque platform resource references.
- **Audience and gates:** target populations, eligibility rules, contraindications, and separately modeled safety metadata.
- **Provenance:** source and evidence records, including permission, review, publication, and author/institution information.
- **Signals:** optional relevance, relative presentation priority, and record confidence, each in `[0, 1]`, with distinct meanings.
- **Lifecycle:** status, schema version, record version, and timezone-aware creation/update timestamps.
- **Feedback:** a separate consent-aware model for engagement and user-reported usefulness; it is not embedded as an effectiveness outcome.

`SafetyMetadata.safety_level` is a review/policy label, not a model-derived risk score. Human escalation is a special Safety-authorized workflow and must originate from PAMHA-Safety; it is never ordinary ranking output.

`relevance_score` is a context/preference match estimate. `priority` is relative presentation ordering, not urgency. `confidence` describes confidence in the record/rationale, not evidence certainty. None measures effectiveness, diagnosis, risk, or treatment outcome. Engagement and usefulness belong in the feedback contract and are not clinical effectiveness.

## Bundle structure

`recommendation-bundle.schema.json` composes:

1. A central `Recommendation` record.
2. An optional source record and an array of evidence records.
3. Optional eligibility and safety records.
4. An optional pillar-specific record matching the recommendation's pillar.

The Python `RecommendationBundle.from_dict` selects the pillar-details model from `pillar_id` and rejects unknown top-level properties.

This bundle is an interoperability envelope, not an ownership, storage, or deployment boundary. A pillar service may return its own pillar-specific contract independently; PAMHA-Adapt can normalize/coordinate those contracts without taking ownership of pillar records or workflows. Integrators are not required to persist the bundle or co-deploy all four services.

## Example record shape (illustrative only)

The following is schema documentation only; it is not an actual catalog resource or clinical recommendation:

```json
{
  "recommendation_id": "opaque-record-id",
  "pillar_id": "REC-001",
  "category_id": "content_education",
  "subcategory_id": "subcat_educational_article",
  "recommendation_type": "educational_article",
  "title": "Platform-provided title",
  "description": "Platform-provided description",
  "recommendation_reason": "A concise, transparent reason using authorized context.",
  "schema_version": "v1",
  "status": "draft",
  "source_id": "opaque-source-id",
  "target_population": ["adults"],
  "eligibility_requirements": ["content_rights_approved", "content_review_approved"],
  "contraindications": [],
  "safety_metadata": null,
  "relevance_score": null,
  "priority": null,
  "confidence": null,
  "delivery_method": "catalog_reference",
  "created_at": "2026-01-01T00:00:00Z",
  "updated_at": "2026-01-01T00:00:00Z",
  "record_version": "1.0.0"
}
```

Replace example values with validated, authorized data; do not treat zeros or opaque references above as measured data.

## Schema inventory

- `recommendation.schema.json` and `recommendation-bundle.schema.json`: central record and aggregate.
- `content-details.schema.json`, `coping-tool-details.schema.json`, `professional-help-details.schema.json`, `support-group-details.schema.json`: pillar extensions.
- `source.schema.json`, `evidence.schema.json`, `eligibility.schema.json`, `safety.schema.json`: governance metadata.
- `feedback.schema.json`: optional pseudonymous, consent-aware feedback.
- `approval-event.schema.json`: auditable workflow transition event.

Runtime cross-record rules (for example taxonomy membership, age-range comparisons, source linkage, and Safety authority) are enforced in Python and are not represented by JSON Schema alone.
