# Recommendation taxonomy reference

The machine-readable registries in `../taxonomy/` are authoritative. IDs are case-sensitive stable identifiers. `REC-001` through `REC-004` are fixed pillar IDs; category, subcategory, recommendation-type, and eligibility-rule IDs are unique within their respective registries.

## Pillars

| ID | Name | Categories |
| --- | --- | --- |
| REC-001 | Content | Educational content; audio/visual content; motivational content; personalized learning |
| REC-002 | Coping Tools | Reflection/gratitude; breathing/relaxation; habits/routines; emotional/stress skills; goals/progress |
| REC-003 | Professional Help | Professional discovery; therapist matching; appointment preparation; referrals and Safety-authorized escalation; booking; follow-up |
| REC-004 | Support Groups | Group discovery; peer communities; facilitated groups; wellbeing programmes |

Each category links to subcategories and concrete recommendation types, and declares delivery methods and eligibility rules. Each pillar also declares purpose, applicable populations, safety considerations, and potential integrations. See the JSON registries for complete descriptions and relationships.

## Taxonomy file responsibilities

- `recommendation_pillars.json`: top-level capabilities and supported category IDs.
- `recommendation_categories.json`: pillar membership, subcategory/type membership, rules, and delivery methods.
- `recommendation_subcategories.json`: fine-grained type groupings.
- `recommendation_types.json`: concrete kinds and required resource-specific metadata.
- `eligibility_rules.json`: cross-cutting policy gates and Safety-owned authorization rules.

Adding a type requires a category and subcategory association, valid delivery method, required-data declaration, eligibility rules, and tests. Do not add catalog instances or claim clinical evidence in taxonomy files. Human escalation is represented only as a Safety-authorized handoff type, not an ordinary Adapt recommendation.

## Populations

Population tags describe intended applicability, not inferred user attributes. Unknown age or locale must not be guessed. The current initial pillar population declarations cover adolescents/adults/older adults and relevant caregivers/professionals as applicable; child-specific recommendations require explicit age, safeguarding, and review requirements before release.
