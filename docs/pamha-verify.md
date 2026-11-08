# PAMHA-Verify

PAMHA-Verify is a provider-backed professional verification capability for authorized mental-health and wellness platforms. It helps organize and screen verification evidence; it does not itself make a legal finding that a document is authentic or a person is qualified to practise.

## Category before credential

A caller supplies a `category_code` and jurisdiction, but the service resolves both against a trusted, operator-maintained `ProfessionalCategoryRegistry`. The resolved policy identifies the regulator (when applicable), whether statutory registration and a practising licence are required, and which checks are mandatory. The caller cannot select its own regulator mapping.

Professional categories are jurisdiction-specific. A counselling certificate, academic award, voluntary association membership, statutory professional registration, and current practising licence are distinct claims. A certificate must never be treated as a licence unless the trusted category policy and authoritative regulator define that equivalence. If a category is unregulated, statutory registration, licence, and standing checks are reported `not_applicable`; qualifications and other applicable checks remain separate. If the category cannot be resolved, the request fails rather than guessing.

`configs/professional-categories.schema.json` describes configuration. Populate production mappings only after qualified jurisdiction-specific review. No real professional category or regulator mapping is bundled as legal truth. Tenant settings separately enable exact jurisdiction/category pairs and check dimensions.

## Checks and boundaries

The contract supports identity, academic qualification, professional registration, practising licence, professional standing, specialisation, experience, and references. Category policy marks required checks; missing required checks produce `pending_verification` results and prevent an automatic final approval.

Authorized `VerificationProvider` implementations are responsible for official register, licensing, institution, reference, and identity-provider lookups. A provider must identify its source, check time, status, reason codes, and any expiry. PAMHA routes to providers based on the resolved category and jurisdiction. Unsupported coverage and provider outages return `unable_to_verify`; they are not treated as negative proof or a pass.

An optional `EvidenceAnalyzer` receives tenant and subject references, claim metadata, and opaque evidence references. A deployment can connect document extraction, alteration screening, identity matching, and qualification-to-category comparison behind this interface. The core does not fetch arbitrary URLs or accept document bytes. Evidence references must resolve only through tenant-authorized storage. Analysis returns risk signals such as `identity_mismatch`, `qualification_category_mismatch`, or provider-defined alteration indicators. It must not return an `authentic` or `legally_qualified` verdict. Any analysis risk or analyzer failure is flagged for human review and does not erase an authoritative provider status such as `suspended`.

Only an authoritative provider may report `suspended` or `restricted`. PAMHA never infers those statuses from a document anomaly, model score, missing result, or third-party allegation. AI signals are investigative flags, not proof.

## Status and decision model

Each check uses one of these statuses:

- `verified`
- `pending_verification`
- `additional_evidence_required`
- `verification_failed`
- `licence_expired`
- `suspended`
- `restricted`
- `not_applicable`
- `discrepancy`
- `unable_to_verify`
- `review_required`

The report also returns the provider's original status, evidence references, risk codes, expiry, explanation, and `human_review_required` where available. `overall_decision` is intentionally limited to `pending_human_approval`, `additional_evidence_required`, or `review_required`. It never returns an automatic practitioner approval. The integrating organization makes and records the final decision under its own policy.

Illustrative only, not a real practitioner, regulator result, or legal decision:

```json
{
  "contract_version": "v1",
  "request_id": "synthetic-request-001",
  "subject_ref": "platform-pseudonymous-subject",
  "checked_at": "2026-11-08T12:00:00+00:00",
  "monitoring": false,
  "overall_decision": "pending_human_approval",
  "professional_category": {
    "code": "illustrative-regulated-category",
    "name": "Synthetic regulated professional category",
    "jurisdiction": "EXAMPLE-JURISDICTION",
    "regulated": true,
    "regulator_id": "example-regulator-id",
    "regulator_name": "Example statutory regulator",
    "registration_required": true,
    "practising_licence_required": true,
    "required_dimensions": ["identity", "academic_qualification", "professional_registration", "practising_licence"]
  },
  "results": [
    {"claim_ref": "synthetic-identity-1", "dimension": "identity", "status": "verified", "provider_id": "synthetic-id-provider", "checked_at": "2026-11-08T12:00:00+00:00", "reason_codes": [], "explanation": "Synthetic provider match.", "expires_at": null, "evidence_refs": ["vault://synthetic/identity-ref"], "risk_codes": [], "human_review_required": false, "provider_status": "verified"},
    {"claim_ref": "synthetic-degree-1", "dimension": "academic_qualification", "status": "verified", "provider_id": "synthetic-institution-provider", "checked_at": "2026-11-08T12:00:00+00:00", "reason_codes": [], "explanation": "Synthetic institution response; does not establish a licence.", "expires_at": null, "evidence_refs": ["vault://synthetic/qualification-ref"], "risk_codes": [], "human_review_required": false, "provider_status": "verified"},
    {"claim_ref": "synthetic-register-1", "dimension": "professional_registration", "status": "verified", "provider_id": "synthetic-regulator-provider", "checked_at": "2026-11-08T12:00:00+00:00", "reason_codes": [], "explanation": "Synthetic register match.", "expires_at": null, "evidence_refs": ["https://regulator.example.invalid/record"], "risk_codes": [], "human_review_required": false, "provider_status": "verified"},
    {"claim_ref": "synthetic-licence-1", "dimension": "practising_licence", "status": "additional_evidence_required", "provider_id": "synthetic-regulator-provider", "checked_at": "2026-11-08T12:00:00+00:00", "reason_codes": ["renewal_document_unavailable"], "explanation": "Synthetic example: current licence evidence is incomplete.", "expires_at": null, "evidence_refs": [], "risk_codes": [], "human_review_required": true, "provider_status": "additional_evidence_required"}
  ]
}
```

## API and monitoring

The WSGI adapter exposes `POST /v1/verifications` and `POST /v1/verifications/monitor`. Requests conform to [professional-verification-v1.schema.json](../configs/professional-verification-v1.schema.json). The second route requires the `verifications:monitor` scope and asks providers for a fresh status check; it is not a background scheduler. Deployments must schedule checks based on expiry and provider terms, handle provider rate limits, and notify their own users. This repository does not run scheduled jobs or send notifications.

The Python SDK methods are `PAMHAClient.verify_professional` and `PAMHAClient.monitor_professional`. Integrators provide the credential callback and retain control of the user's document store, identity permissions, consent, and retention. Use HTTPS and short-lived scoped credentials. Do not send document contents or direct identity fields in the request; send opaque `subject_ref` and tenant-authorized evidence references only.

The report contains identifiers, source references, timestamps, and potentially sensitive risk information. The API does not persist it. The integrating platform must store reports in its tenant-isolated audit system, apply access controls and retention/deletion policy, and keep a traceable copy of authoritative provider evidence where lawful.

## AI and human review

Document intelligence, authenticity screening, identity matching, qualification matching, and risk detection are optional provider implementations, not a built-in model trained to judge legal authenticity. They must return traceable signals, source, limitations, and uncertainty. All suspected alteration, mismatch, inconsistent records, and unavailable analysis require human investigation. No model output independently confirms document authenticity, professional standing, legal eligibility, or approval.

## Commercial deployment

PAMHA-Verify is designed for authorized B2B integrations such as mental-health marketplaces, teletherapy services, clinics, counselling organizations, employee-wellness platforms, and healthcare recruiters. Per-practitioner verification, annual monitoring subscriptions, and enterprise API licensing are commercial options; billing, contracts, provider costs, and jurisdiction coverage are deployment concerns and are not implemented in this module.
