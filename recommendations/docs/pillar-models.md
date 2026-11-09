# Pillar-specific models

Each detail model embeds the canonical `Recommendation` and rejects a record from another pillar. The central record remains the common platform-neutral contract; pillar details add domain fields without changing the four top-level pillar IDs.

| Pillar | Model | Representative required data | Additional release gate |
| --- | --- | --- | --- |
| REC-001 Content | `ContentRecommendation` | Format, provider, subject, language, age suitability, review status, license and resource reference/URL. | Content review and explicit license permission must be approved before activation. |
| REC-002 Coping Tools | `CopingToolRecommendation` | Tool type, instructions, intended purpose, duration, materials, difficulty, frequency, completion criteria, contraindications, safety instructions, adaptations. | Tool type must be registered; approval requires safety instructions. |
| REC-003 Professional Help | `ProfessionalHelpRecommendation` | Professional reference/category, specialisations, service type, jurisdiction, verification status/authority/time, availability, matching/preparation data, referral or escalation information. | Provider credentials must be established by PAMHA-Verify or an authorized verifier. AI cannot certify credentials. |
| REC-004 Support Groups | `SupportGroupRecommendation` | Group reference/category/format, focus, moderation, age eligibility, language, membership, accessibility, safeguarding, facilitator and geographic coverage. | Moderation/safeguarding state and age eligibility must be explicit; unknown moderation requires safety information. |

The corresponding JSON Schemas are `content-details.schema.json`, `coping-tool-details.schema.json`, `professional-help-details.schema.json`, and `support-group-details.schema.json`.

Pillar model instances describe resource contracts, not actual catalog entries. This repository does not invent providers, groups, interventions, clinical evidence, or platform resources.
