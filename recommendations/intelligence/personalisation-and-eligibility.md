# Personalisation and eligibility

Personalization is limited to purpose-authorized, current context facts and explicit user preferences. Stored interests, goals, language, geography, disabled pillars, and disabled categories are versioned per tenant and subject, with consent required for reads and updates. If personalization is disabled, stored preferences and optional module sources are not used; the engine still requires a current PAMHA-Safety decision.

Eligibility is determined by the source services and explicit policy metadata. Examples include content rights and lifecycle, age suitability, coping-tool supported populations, professional verification and supported populations, and group age/moderation/availability rules. Unknown or unsupported suitability is withheld rather than presumed.

Safety restrictions are applied to pillar and resource references after candidate retrieval. Platform policy and user exclusions are applied before ranking. No relevance score can override a failed eligibility gate, user opt-out, or Safety directive.

The platform must provide accurate age/population and jurisdiction information where a service requires it. This foundation does not set clinical age thresholds, create clinical suitability rules, or infer protected attributes.
