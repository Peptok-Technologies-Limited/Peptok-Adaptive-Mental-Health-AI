# Recommendation data models

The dependency-free Python contracts are in `src/pamha_core/recommendations/models.py`; aggregate validation and serialization are in `validation.py`. Models are immutable dataclasses and support strict JSON conversion through `to_dict`, `to_json`, `from_dict`, and `from_json`.

## Central recommendation

`Recommendation` is the canonical shared record. It contains stable taxonomy IDs, title/description, transparent reason, lifecycle status, age/population and geography applicability, source/evidence references, eligibility and contraindication metadata, optional Safety metadata, delivery and duration, platform compatibility, timestamps, schema/record versions, and optional relevance/priority/confidence signals.

The score fields are independent optional values in `[0, 1]`:

- `relevance_score`: contextual match estimate.
- `priority`: relative presentation order.
- `confidence`: confidence in the recommendation record/rationale.

They are not clinical effectiveness, urgency, risk, or evidence quality. No score is computed by this foundation. The recommendation engine does not store its ranking heuristic in `relevance_score`; it returns a separately named `ranking.factor_match_score` with its method and configuration version, explicitly marked as uncalibrated.

## Supporting records

| Model | Responsibility |
| --- | --- |
| `RecommendationSource` | Author/institution, source identifier, license, commercial/training/redistribution/delivery permissions, provenance, and review status. Unknown permission is not approval. |
| `EvidenceReference` | Evidence identity, classification, quality assessment, applicability, limitations, reviewer, and review timestamp. |
| `EligibilityRules` | Explicit age range, applicable populations, inclusion/exclusion criteria, required consent, geography, and additional conditions. |
| `SafetyMetadata` | Review-controlled safety level, hazards/contraindications, safeguarding, escalation conditions, unresolved issues, and reviewer status. Safety decisions remain PAMHA-Safety-owned. |
| `RecommendationFeedback` | Pseudonymous user reference, engagement event, optional usefulness/experience, timestamp, and consent. Usefulness is not clinical outcome data. |
| `RecommendationBundle` | Central record plus linked source, evidence, eligibility, Safety, and pillar-specific detail records. |

Validation checks linked identifiers, taxonomy membership, age/context rules, review/permission gates, and pillar/detail consistency. A valid dataclass or schema is not itself an approval for delivery.

## JSON examples

Use the central record schema and bundle schema in `../schemas/`. The schemas are the wire representation; datetimes serialize as UTC `Z` timestamps when timezone-aware. Enum values serialize as their stable string values and tuples as arrays. Do not put direct personal identifiers or sensitive free text into record metadata.

The constructors reject unknown JSON fields, unsupported enum values, invalid ranges, missing required values, and naive timestamps. Cross-field policy is checked by `RecommendationValidationService`.
