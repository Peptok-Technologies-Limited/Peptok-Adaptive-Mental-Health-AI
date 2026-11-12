# Mental-health data protection

## Purpose and release status

This document records repository behavior and required additional safeguards
for journals, therapy-preparation records, crisis-related information, and
other mental-health data. It is not a clinical safety case, safeguarding
policy, privacy impact assessment, or legal determination. No production
clinical deployment, therapist workflow, or youth safeguarding service is
implemented or verified in this repository.

Do not treat synthetic tests, opaque references, consent interfaces, or
general-purpose tenant authorization as proof that a clinical record system
is safe for real users.

## Existing boundaries

- Private recommendation records are stored with tenant and owner references.
  Journal retrieval and history use the requested subject as owner scope;
  service tests verify another subject cannot retrieve a journal record.
- Writes and reads use purpose-specific consent checks where implemented;
  deletion is available independently of active data-use consent.
- API callers need scoped authenticated principals. Tenant identifiers come
  from those principals, and private-history page size is bounded.
- The code has no therapist portal or distinct therapist role/permission
  model. There is no implicit therapist access to journals. A platform must
  not grant staff broad service scopes as a substitute for a patient-approved,
  purpose- and record-specific disclosure workflow.
- The code does not establish a clinical record store, clinical-team
  break-glass workflow, minor identity/age assurance, guardian authority, or
  crisis response service. Safety behavior is delegated to an injected
  PAMHA-Safety integration; this repository cannot guarantee its deployment,
  availability, or clinical validity.
- SQLite persistence is plaintext and prohibited outside explicit local/test
  environments. Do not place real journals, therapy notes, or crisis
  narratives in the provided SQLite stores.

## Required safeguards beyond an ordinary AI service

1. **Prevent cross-user disclosure:** enforce tenant and subject ownership at
   the database/repository boundary, not only in route code. Require
   deny-by-default authorization tests for every read, search, update, delete,
   export, analytics, backup, and support operation. Never use global staff
   queries for convenience. Return generic not-found behavior where object
   existence itself is sensitive.
2. **Protect journals and clinical data:** minimize collection; separate
   journal/therapy content from recommendation catalogs, social/community
   activity, model-training data, and general analytics. Encrypt database,
   files, journals/WAL, backups, and transport using separately managed keys;
   restrict direct operator access; prohibit sensitive text in logs, metrics,
   traces, crash dumps, and tickets. Do not train on private records by default.
3. **Restrict therapist/staff access:** no staff or therapist access without a
   verified professional identity, current relationship/assignment,
   subject-specific authorization, valid purpose, and explicit disclosure
   basis. Use minimum necessary fields, time-bound grants, access logging,
   re-authentication for sensitive actions, user transparency, revocation,
   and periodic review. Break-glass must be narrow, justified, time-limited,
   alerted, and reviewed; emergencies do not create blanket access.
4. **Safeguard minors:** age assurance and jurisdiction-appropriate
   child/adolescent consent/guardian rules must be designed by qualified
   privacy, legal, clinical, and safeguarding owners. Define confidentiality
   limits and mandatory-reporting disclosures in plain language. Provide
   age-appropriate notices, data minimization, restricted defaults, safe
   contact settings, and escalation pathways. Do not infer age or guardian
   authority from a self-declared profile field alone.
5. **Handle crisis information safely:** maintain a separately governed
   clinical safety assessment and incident pathway. Fail closed when required
   Safety authorization is unavailable; do not let routine recommendation,
   analytics, or model output replace clinical judgment or emergency services.
   Minimize crisis-text retention and access, protect handoff recipients, and
   test delayed, duplicated, failed, and misrouted escalations with qualified
   reviewers. Do not promise monitoring or emergency response unless staffed
   and tested.
6. **Prevent inappropriate profiling:** prohibit inferred diagnoses,
   risk-based eligibility, advertising, employment/insurance decisions, or
   consequential profiling from wellness signals without an explicitly
   reviewed lawful purpose and human governance. Keep self-reported,
   clinician-entered, and model-inferred data distinguishable; expose
   uncertainty and correction/appeal paths; validate bias and subgroup effects.
7. **Separate social activity:** community membership, moderation reports,
   posts, and support-group participation must not become clinical records by
   default. Use separate stores/permissions/retention and prevent social
   signals from silently entering an individual's clinical profile. Document
   any necessary, consented transfer and its access/retention policy.

## Verification gates

Before any real-user mental-health deployment, test two-user/two-tenant
confidentiality with colluding identities, guessed identifiers, exports,
analytics, staff accounts, emergency paths, backups, logs, and support tools.
Review access policy with clinicians and safeguarding/privacy specialists;
complete jurisdiction-specific privacy/legal analysis; and document all
residual risks and response procedures. The current repository demonstrates
some owner-scoped application behavior, but the broader safeguards are not
implemented or independently tested. **Priority 9 remains open.**
