# Enterprise onboarding workflow

This is a proposed operator checklist. There is no tenant self-service or admin control plane; do not activate sensitive production use through ad hoc database edits or a sales demo.

## Customer journey and gates

| Step | Activity | Required evidence / gate |
|---|---|---|
| 1 | Initial enquiry | Organisation identity, contact and requested use case recorded in an approved CRM/process. No CRM implementation is implied. |
| 2 | Suitability assessment | Product fit, intended use, populations, exclusions, countries and non-clinical/clinical boundaries reviewed. Decline unsuitable or unsupported uses. |
| 3 | Technical discovery | Architecture, expected traffic, integration, data flows, identity, consent, retention and hosting responsibilities mapped. |
| 4 | Security and privacy review | Threat model, DPIA/appropriate assessment where required, security questionnaire, data flows, processors and incident contacts reviewed. |
| 5 | Commercial discussion | Package, pricing inputs, support, usage definitions and costs approved by authorized business owners. |
| 6 | Agreements | Applicable MSA/license/DPA and content/data rights reviewed and executed by qualified counsel/authorized signatories. Drafts are not ready to sign. |
| 7 | Tenant creation | Authorized operator creates immutable tenant identity in the future tenant control plane and records owner/status. No such service currently exists. |
| 8 | Credential issuance | Trusted issuer creates scoped environment-specific credentials; secret delivery, expiry, rotation, revocation and audit are tested. |
| 9 | Configuration | Approved pillars, policies, population/age/jurisdiction limits, data sources, adapters and quotas are set server-side. Safety is mandatory. |
| 10 | Sandbox integration | Synthetic-only non-production environment, fake users, test credentials, SDK/API and bounded request policies. |
| 11 | Integration testing | Authentication, tenant separation, consent withdrawal, privacy deletion, errors, resource eligibility and API/SDK compatibility pass. |
| 12 | Safety/suitability review | Qualified reviewers validate intended population, content, Safety/human escalation behavior, professional verification and incident runbooks. |
| 13 | Pilot approval | Named technical, security, privacy, safety, commercial and operations owners approve a written pilot scope and exit criteria. |
| 14 | Production activation | Only authorized release/tenant operators activate after all applicable gates, production monitoring, support and recovery checks are evidenced. |
| 15 | Ongoing review | Usage, incidents, credential age, integration health, rights/verification freshness, support, deletion and renewal are reviewed. |

## Tenant intake form

Record only information required to qualify and safely integrate:

- Legal organisation name, contracting entity, registration/jurisdiction, service owner and technical contact.
- Intended user-facing use case and non-permitted uses.
- Countries of operation; target populations, age ranges and safeguarding owner.
- Enabled pillars and expected catalogue/resource ownership.
- Data flow, exact data inputs, pseudonymization, consent capture/withdrawal and retention/deletion responsibilities.
- PAMHA-Safety/human escalation provider, operating hours and response ownership.
- PAMHA-Verify/authorized professional-verification source, jurisdictions and freshness policy.
- Expected average/peak request volumes, environments, integration dates and service support needs.
- Security/privacy contacts, incident-notification route, processors and data residency requirements.
- Authentication issuer/audience/scopes and credential rotation/revocation procedure.
- Commercial package, usage measurement, support agreement and signed contract references.

Never put private wellbeing narratives in onboarding or sales records. A successful sandbox integration does not waive review or authorize real-user data.
