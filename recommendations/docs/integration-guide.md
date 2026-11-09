# Platform integration guide

The recommendation services are platform-agnostic. A host platform owns identity, consent, data lifecycle policy, catalogs, user interface, and external provider contracts. Do not pass platform account identifiers directly; use scoped opaque references.

## Construction

Construct a `SQLiteRecommendationRepository` with a deployment-controlled path, then inject it into the pillar services. Supply real consent and provider adapters; never use permissive test doubles in production. A `TenantPrincipal` must come from the platform's authenticated integration boundary.

```python
repository = SQLiteRecommendationRepository(database_path)
content = ContentCatalogService(repository)
coping = CopingToolsService(repository, consent_verifier)
professionals = ProfessionalHelpService(
    repository,
    consent_verifier,
    verification_lookup=pamha_verify_adapter,
    booking_provider=booking_adapter,
    safety_authorizer=pamha_safety_adapter,
    handoff_provider=human_handoff_adapter,
    facilitator_eligibility=facilitator_adapter,
)
groups = SupportGroupsService(repository, consent_verifier, facilitator_adapter)
feedback = RecommendationFeedbackService(repository, consent_verifier)
application = create_wsgi_app(
    content, coping, professionals, groups, feedback, authenticate,
    audit=RecommendationAuditService(repository),
    privacy=RecommendationPrivacyService(repository),
)
```

`authenticate(token)` must return the trusted principal or `None`. Provider adapters must validate tenant boundaries, use timeouts, surface errors, and avoid returning success-shaped fallbacks.

## Integration contracts

- **Authentication:** resolve bearer tokens outside the payload; map a token to a trusted tenant and minimal capability scopes.
- **Consent:** implement purpose-specific authorization for each requested action, including separate professional-preparation sharing consent. Consent references are opaque lookup handles only.
- **Content:** store only licensed catalog metadata and opaque resource references. The platform resolves the resource and controls delivery/availability. Rights review must explicitly cover intended commercial, processing, redistribution, and platform use.
- **PAMHA-Verify:** provide fresh, jurisdiction-scoped status for professional and facilitator records. A user/profile supplied `verified` flag is not an authoritative check.
- **PAMHA-Safety:** authorizes any crisis-related escalation before a handoff is attempted. Record provider acknowledgement; do not treat request acceptance as human contact or resolution.
- **Booking and referral destinations:** return explicit status and confirmation references. The reference service does not itself guarantee an appointment or destination response.
- **User experience:** provide accessible explanations, optionality, rationale, limits, consent/retention notice, and a way to stop/delete. No UI is included.

## Consent purposes

The current service layer distinguishes journal, gratitude, coping, professional preparation, professional preparation sharing, referral, group membership, and recommendation feedback purposes. Integrations should derive their consent policies from applicable law and platform governance, not treat this list as an exhaustive consent/legal basis.

## Operational requirements

Use a maintained WSGI server behind TLS and gateway controls. Set an appropriate request-size limit, configure database encryption and backup, schedule expiry purging, test subject erasure and external deletion, monitor provider failures, and define recovery and incident procedures. Test tenant isolation with distinct principals and databases before deployment.

Do not bind PAMHA Recommendations to Peptok-specific authentication, database tables, business rules, or response presentation. A platform-specific adapter belongs at the integration boundary.
