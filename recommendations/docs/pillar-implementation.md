# Pillar implementation

The services below implement platform-neutral workflows against `RecommendationRepository`. They do not generate or curate production clinical content and do not claim clinical validation.

## REC-001 — Content

`ContentCatalogService` stores platform-supplied content metadata, not media. A platform may register opaque resource references or HTTPS URLs with language, age/locale suitability, accessibility, source, evidence, and licence metadata. Records begin in draft with editorial review, source verification, and permissions pending/denied. Delivery/search requires active status and the configured editorial, source, rights, and availability gates. Material edits reset the review state and permissions so approvals cannot silently carry forward. Search, category browsing, related-resource lookup, outdated review listing, and availability are deterministic catalog operations, not recommendations ranked by PAMHA-Adapt.

The caller supplies actual catalogue items and evidence references. Do not populate production records with synthetic evidence or infer a commercial/AI-use licence from a source URL.

## REC-002 — Coping Tools

`CopingToolsService` provides journaling, gratitude entries/prompts/goals, breathing-session records, and habit definitions/completions. Private user records require a tenant-scoped principal and purpose-specific consent, are stored with an expiry, and support owner-scoped retrieval and deletion. Journal edits use optimistic version checks. Breathing settings are bounded; returned guidance tells users to stop if uncomfortable. These are simple user-controlled tools, not prescribed treatment plans. Reminder delivery is reported as not configured unless a real integration exists.

Sensitive free text should not be sent to unrelated services. Clients must provide a privacy notice and explain storage/retention before enabling collection.

## REC-003 — Professional Help

`ProfessionalHelpService` supports provider-supplied directory records, discovery filters, preference-based matching, verification status lookup, private appointment preparation, explicit-field sharing, referrals, and adapter-backed booking/escalation interfaces.

Discovery requires current verified status from the injected `ProfessionalVerificationLookup`; a profile's self-asserted status is not enough. Imported verified status is restricted to the designated trusted integration scope and verifier source. Matching uses user-stated needs and preferences; it does not assess clinical fit. Preparation sharing requires a separate share consent and returns the selected payload without transmitting it. Referral status transitions require authorized confirmation. Booking and human escalation require configured provider interfaces, and escalation additionally requires a positive PAMHA-Safety authorization.

## REC-004 — Support Groups

`SupportGroupsService` supports directory records, filters, age-checked details, membership request/approval/join/leave lifecycle, moderation reports, and capacity controls. Search exposes only active, available, moderated groups. Activating a moderated group requires safeguarding metadata and a trusted facilitator eligibility lookup. Membership requests require consent, age eligibility, and active group availability. Group capacity is checked transactionally when membership becomes joined to prevent concurrent overbooking.

The service does not provide chat, community posts, notifications, moderator staffing, safeguarding response, or facilitator credential verification without platform-owned adapters and operations. Peer support is not professional care.

## Shared behavior and explicit limits

- Every stored record is tenant-scoped; private records are additionally owner-scoped.
- Updates use record versions to reject stale writes. Relevant catalogue/professional/group records retain version history.
- Audit events are metadata-only. Subject erasure deletes current owned records and their history but does not erase metadata audit events.
- Feedback is optional and consent-gated. It records engagement/usefulness, not clinical outcomes.
- The service layer does not implement PAMHA-Adapt ranking, cross-pillar prioritization, clinical scoring, live knowledge retrieval, or PAMHA-Safety policy itself.
- External integrations must authenticate and authorize their own actors and must propagate deletion, suspension, credential expiry, rights withdrawal, and safety restrictions.
