# PAMHA Security and Privacy Hardening Programme

**Assessment date:** 2026-11-11
**Assessment status:** Phase 1 repository review complete; programme and readiness gates proposed
**Release posture:** Development/reference implementation only. Not approved for real-user mental-health data or production training.

This document records a repository-scoped security and privacy assessment and a staged hardening programme. It is not a penetration test, independent assurance report, legal opinion, privacy-compliance determination, or certification against any standard. The repository has not been deployed to or assessed in a production cloud, host, identity provider, database, network, or key-management environment.

The recommendation-specific implementation and deployment notes remain in [Security and privacy specification](../recommendations/docs/security-and-privacy.md). This programme covers the broader corpus, model-training, knowledge, inference, and recommendation surfaces.

## Executive Summary

PAMHA has useful prototype controls: principal-derived tenant scoping, scoped API authorization, purpose-specific consent interfaces, dataset/source provenance, approval snapshots, heuristic sensitive-content quarantine, encrypted held-out evaluation data, checkpoint checksums, restricted checkpoint deserialization, synthetic tests, and a hardened local inference container. Existing documentation correctly describes several missing production controls.

The repository is not ready to process personal journals, therapy notes, private conversations, or other real mental-health records. The highest-priority gaps are:

1. A Cognito JWT verifier and authenticated authority-decision CLI are now implemented, but no production Cognito pool, trusted claim-customization trigger, MFA flow, shared revocation store, or independent end-to-end deployment verification has been configured.
2. The core client and corpus downloaders now refuse redirects; the earlier cross-origin bearer-forwarding issue has regression coverage.
3. Sensitive recommendation records are stored in plaintext SQLite/WAL. Encryption at rest, key management, protected backups, and physical-deletion guarantees are deployment responsibilities, not implemented controls.
4. Corpus privacy screening is heuristic and explicitly incomplete. It cannot establish de-identification or reliably identify indirect identifiers, sensitive narratives, or all minors' data.
5. Inference has optional Cognito-backed identity and tenant role/scope authorization; other API adapters still require host wiring. Staff identity lifecycle, account disablement, production credential rotation, a shared revocation backend, and a consent authority are not implemented here.
6. External XML in the hardened corpus, MeSH, and candidate-review paths is parsed with `defusedxml`; parser resource limits and a whole-repository review of all XML entry points remain.
7. Model privacy tests (for example, membership-inference, extraction, and memorization assessments) were not found. Training-data leakage and inversion risks remain unmeasured.

Focused API, knowledge, registry, and prepared-dataset tests passed (**67 passed**). Whole-source Bandit reported **0 high, 14 medium, and 23 low** findings. Manual triage indicates some SQL findings are likely false positives because values are bound and only placeholder counts are interpolated; the XML parser and client redirect observations require remediation/verification. `pip-audit` reported no known vulnerabilities in `deployment/requirements-runtime.txt`; this does not cover the full development/optional dependency graph or future releases.

## Priority 1 Identity Update

The initial repository review has since been followed by code-level identity hardening in [`inference/security.py`](../src/pamha_core/inference/security.py) and [`inference/service.py`](../src/pamha_core/inference/service.py):

- Tenant roles map to bounded permission sets; service API keys are derived from assigned roles and cannot grant permissions outside either that role or the tenant ceiling.
- Key issuance requires a same-tenant principal with the credential-issuance role and permission plus `mfa_verified=True`. This flag is a trusted-authenticator claim, not an MFA implementation or proof by itself.
- Issued keys require an expiry no more than 90 days away. Verification uses constant-time digest comparison, rejects suspended tenants, and rechecks current role and tenant grants. Credential roles and permissions are immutable sets.
- Model policies that use an unrestricted `allow_all` bypass or lack a tenant/permission constraint are rejected. Authorization now requires both tenant-level and principal-level permission grants.
- Static inference service credentials require a deployment environment, one service role, and a future expiry no more than 90 days away. A key configured for another environment is rejected; expiry is checked at authentication.

Focused inference security, API, and service tests passed (**16 passed**); the complete inference API/service/security/model-registry slice passed (**47 passed**). Ruff, Bandit on the changed inference files, Pylance diagnostics, and `git diff --check` passed.

**Residual P0 work:** [`auth/cognito.py`](../src/pamha_core/auth/cognito.py) now verifies Cognito RS256 access tokens, issuer, app client, token use and lifetime; it maps configurable signed tenant/role/scope/MFA claims and supports a revocation-check callback. Inference can use Cognito mode with per-tenant role-grant intersection, while the authority-decision CLI requires a verified Cognito subject, matching tenant, mapped approver role, and recent MFA. The registry refuses authority decisions unless a trusted verifier is configured. These controls are not proof that a production pool or claim customizer is configured correctly. Production still requires trusted MFA claim issuance, a shared revocation store, account lifecycle and automated credential/key rotation, secret management, environment isolation, and independent deployment verification. Static inference keys remain development/testing only. Therefore the production acceptance criterion remains **not met**.

## Priority 4 Model Security Update

The model-security work adds authenticated format-v3 training checkpoints
(HMAC-SHA256 with an externally supplied key), explicit release privacy-attack
assessment utilities for score-based membership inference and exact synthetic
canary recovery, and regression tests for checkpoint tampering, quotas, model
access, and prompt text that attempts to override authorization. See
[Model security and AI safety assessment](model-security-and-ai-safety.md).

These are implementation controls and synthetic software tests, not evidence
that a trained PAMHA model resisted adaptive attacks. The current generator has
no tool execution interface; this means prompt text cannot itself perform an
application action, not that generated content is safe or jailbreak-resistant.
The evaluation acceptance criterion remains **open** until a release candidate
is evaluated with governed member/non-member samples, synthetic canaries,
versioned adversarial prompts, and extraction-style queries, with approved
thresholds and accountable residual-risk review. Production-wide quotas,
independently signed inference-registry manifests, differential privacy, and
deployment identity/key/storage controls also remain open.

## Scope and Evidence

Reviewed repository code, configuration, CI, tests, and existing governance/readiness documentation for identity, authorization, consent, persistence, training-data gates, privacy screening, inference, model artifacts, deployment, dependency checks, and operational procedures. The local Git inventory showed no tracked corpus, checkpoint, local database, or credential file beyond placeholders/examples.

The review did not inspect ignored raw-corpus contents, customer records, deployment secrets, cloud policies, live network configuration, external processors, or individual-level data. The local source tree may contain ignored candidate material; the repository inventory is not evidence that such data is safe or approved. Findings about legal bases, Uganda/UK/EU applicability, controller/processor roles, retention periods, and cross-border transfer obligations require qualified privacy/legal review against actual operations.

## Findings and Required Gates

| ID | Priority | Finding and evidence | Required gate |
|---|---|---|---|
| SP-01 | P0 before training | [`DatasetRegistry.record_authority_decision`](../src/pamha_core/data/registry/) accepts `authority_role` and `identity` as caller-supplied strings. [`training_approval_status`](../src/pamha_core/data/registry/) only blocks explicit false permissions; `NULL`/unknown values do not create a restriction. [`_check_approval`](../src/pamha_core/data/preparation/) checks for three non-empty identities and roles, not verified principals. Runtime probe: unknown rights plus three `unverified caller` approvals yielded `APPROVED_FOR_TRAINING`. | Bind decisions to authenticated, role-eligible identities; enforce independent role authorization and auditable delegation. Separate rights/legal eligibility from internal approval; unknown/ambiguous rights require a documented qualified decision/evidence and must never be treated as permission merely because executives approve. Prove a CEO cannot override law, licence, or contractual restrictions. |
| SP-02 | P0 before any real-user deployment | [`PAMHAClient._post_json`](../src/pamha_core/client.py) uses default `urllib` redirect handling after adding a bearer header. A two-server loopback test observed the dummy Authorization header forwarded to a different port after HTTP 302. | Reject redirects by default or permit only an explicitly validated same-origin redirect without forwarding credentials. Add regression tests for host, scheme, and port changes; keep HTTPS mandatory outside loopback. |
| SP-03 | P0 before sensitive data | [`SQLiteRecommendationRepository`](../src/pamha_core/recommendations/storage.py) persists JSON records and history in SQLite and enables WAL; the existing spec confirms plaintext storage. Records include journal text and mood/behavior information. | Select encrypted durable storage (including WAL, temporary files, backups, replicas, exports, and logs); use managed keys with rotation and access separation. Verify with storage/backup tests and deployment evidence. |
| SP-04 | P0 before sensitive data | [`pii_findings`](../src/pamha_core/data/cleaning.py) detects a limited set of direct identifier patterns; the module explicitly disclaims comprehensive detection. Preparation's quarantine/redaction decisions depend on these heuristics. | Treat automated screening as triage, not de-identification. Establish source eligibility, data minimization, human privacy review, pseudonymization, indirect-identifier assessment, minors' safeguards, and documented incident/quarantine handling. |
| SP-05 | P0 before real-user deployment | APIs accept injected authenticators and trusted principals; production identity issuance, MFA, privileged staff RBAC/ABAC, service identity, credential lifecycle, and access review are external or absent. Inference service credentials are loaded from a mounted static file. | Implement/verify an authoritative identity provider, MFA for privileged operators, least-privilege scopes/roles, short-lived or revocable service credentials, key rotation, staff separation, and negative access tests. Do not equate developer or infrastructure access with permission to read user content. |
| SP-06 | P1 before untrusted source ingestion | Whole-source Bandit identified standard-library `ElementTree` parsing of downloaded/archive XML in [`acquisition`](../src/pamha_core/data/acquisition/), [`candidate_review.py`](../src/pamha_core/data/candidate_review.py), and [`mesh.py`](../src/pamha_core/data/mesh.py). | Use hardened XML parsing for untrusted inputs; enforce compressed and decompressed size/resource limits; add malicious entity/expansion fixtures and parser-failure tests. Preserve provenance and do not process source content before rights/authorization gates. |
| SP-07 | P1 before source acquisition at scale | Acquisition validates the final URL after `urlopen` returns, but default redirect behavior can issue a request to a redirect target before that post-response check. Source URL and host allowlists reduce exposure but do not prevent the redirect request itself. | Disable redirects or validate each redirect target before following; enforce scheme/host and resolved-address policy, block private/link-local/metadata addresses, and constrain network egress. Add a local redirect test proving an unapproved target receives no request. |
| SP-08 | P1 before training release | No model privacy evaluation for memorization, training-data extraction, membership inference, or model inversion was found in the repository tests/docs reviewed. Checksums and `weights_only=True` protect artifact integrity/loading, not confidentiality of learned data. | Define expert-approved privacy leakage tests for each model release; record datasets, split/consent scope, attack assumptions, metrics, thresholds, reviewers, and residual risk. Do not claim privacy from artifact integrity alone. |
| SP-09 | P1 before production | The repository supports record expiry and deletion APIs, but expiry purge is operator-triggered. SQLite deletion does not itself prove removal from WAL pages, filesystem snapshots, backups, analytics, external providers, or trained checkpoints. Audit metadata remains. | Approve a data lifecycle schedule; automate and monitor expiry/consent withdrawal/erasure propagation; define backup expiry and legal holds; test restore/deletion interactions and document unavoidable residuals. Define whether audit identifiers are personal data and minimize/pseudonymize them accordingly. |
| SP-10 | P1 before release assurance | CI runs selected test subsets and Bandit scopes; `pip-audit` covers pinned container runtime dependencies only. No repository-wide secret/history scan, SBOM/signature gate, full security suite, or continuous deployment security gate was evidenced. | Expand CI to all security-sensitive packages and tests; scan the resolved full dependency graph and Git history for secrets; produce an SBOM; pin/verify build inputs; gate artifacts on vulnerability policy and provenance. Triage scanner findings rather than silently suppressing them. |
| SP-11 | P1 before production | Request quotas and several audit/metrics components are process-local. Inference WSGI explicitly requires TLS termination outside the application; Compose's local binding is loopback-only, but the container itself serves HTTP on `0.0.0.0`. No production gateway or deployment was verified. | Deploy behind an authenticated TLS gateway with distributed tenant/IP quotas, bounded body/timeouts, restricted network paths, safe headers, durable redacted telemetry, alerts, and tested failure behavior. Verify the actual deployed path, not only local Compose. |
| SP-12 | P1 before production | Audit records are mutable application-database rows; no tamper-evident external audit store, incident system, exercised response process, independent penetration test, recovery drill, or certification evidence was found. | Send minimized audit events to access-separated tamper-evident storage; retain approval/training/release lineage; assign incident owners; test credential revocation, breach response, backup restore, dataset rollback, and model rollback. |

### Scanner Triage

The full Bandit run reported 14 medium findings: six XML parser findings, four `urlopen`/URL-scheme findings, and four SQL string-construction findings. The SQL cases construct a fixed number of `?` placeholders and bind data values separately; they appear to be static-analysis false positives, but should receive explicit review and regression tests. The URL warnings in bounded acquisition code are not equivalent to a proven SSRF, but redirect targets need pre-follow validation as described in SP-07. The client redirect leakage in SP-02 was independently reproduced. Bandit also reported 23 low findings; no high-severity finding was reported. Do not blanket-suppress findings without recording the reason and test evidence.

## Preliminary Privacy Impact Assessment

This is an engineering PIA screen, not a completed statutory DPIA/PIA.

| PIA element | Current assessment |
|---|---|
| Purpose | Current code supports wellbeing recommendations, journals, insights/scores, knowledge retrieval, dataset preparation, and model training workflows. Necessity and proportionality for actual deployments have not been established. |
| Data subjects | May include people seeking wellbeing support, professionals, group members, and, under the documented intended scope, people aged 14-17. No actual-user population was assessed. |
| Data categories | Free-text journals and coping entries, mood associations, behavioural/health observations, subject and consent references, professional evidence, group/referral metadata, source text, and derived datasets/model artifacts. Treat health narratives and journals as highly restricted. |
| Collection and use | Consent is represented by injected purpose-specific verifier interfaces; the repository does not supply a consent authority or prove collection notices, legal basis, withdrawal synchronization, or age-appropriate consent. Training approval is a separate workflow and must not be interpreted as data-subject consent or a legal basis. |
| Storage and access | Recommendation storage is plaintext SQLite/WAL. Local data/checkpoint paths are gitignored, not thereby encrypted. Host filesystem permissions and production identity/storage controls were not assessed. |
| Sharing and transfers | External service/provider adapters are injectable. Actual recipients, processors, regions, telemetry, backups, support access, and cross-border transfers are unknown. |
| Retention and rights | Some records have expiry and deletion paths; purge scheduling and deletion propagation across WAL, backups, provider copies, analytics, and derived models are not evidenced. No end-to-end subject access/export/correction workflow was established in this audit. |
| Necessity, risks, and mitigations | Minimize free text, keep journals out of training by default, purpose-limit features, separate identifiers, encrypt all copies, authenticate access, monitor staff access, apply retention, and test deletion. Current controls are insufficient to conclude residual risk is acceptable. |
| Jurisdiction | Uganda data-protection requirements and GDPR/UK GDPR applicability and obligations were not legally assessed. Obtain qualified advice using actual controller/processor roles, subjects, flows, and deployment regions. |

**PIA decision:** High residual privacy risk if real personal mental-health information is used with the current reference storage/identity model. Do not onboard such data until SP-01 through SP-05 and SP-09 are closed and independently reviewed.

## Preliminary Threat Model

### Assets

- Raw journals, therapy/session notes, conversations, wellbeing signals, consent records, subject mappings, and professional/referral records.
- Dataset registry, source/licence approvals, raw and prepared corpora, quarantine material, split keys, tokenizer files, training checkpoints, and deployed model artifacts.
- API credentials, signing/encryption keys, tenant configurations, audit records, CI build identities, and backup copies.

### Trust boundaries and attack surfaces

- External platform -> gateway/TLS -> injected authenticator -> WSGI API -> service/repository.
- Tenant/subject scopes and consent-provider boundaries in score, insights, and recommendation services.
- Local corpus CLI -> source download/archive/XML/HTML/JSON extraction -> privacy screening -> registry approvals -> prepared splits -> tokenizer/trainer/checkpoint -> inference loader.
- Client SDK -> configured API URL and redirects; source acquisition -> allowlisted source URL and redirects.
- Developer workstation, CI runner, container, mounted secrets, SQLite/WAL, host volumes, backups, and operator consoles.

### Threat actors and scenarios

| Actor/cause | Attack path | Principal impact | Controls to verify or add |
|---|---|---|---|
| Malicious or compromised tenant | Forged/cross-tenant identifiers, excessive requests, API abuse | Unauthorized record access or inference, resource exhaustion | Authenticator binding, per-subject authorization, distributed quotas, isolation tests, abuse monitoring |
| Malicious insider or over-privileged developer | Direct database/filesystem access, role self-attestation, copied backups | Journal exposure, unauthorized approvals or training | Staff RBAC/MFA, separation of duties, just-in-time access, encrypted storage, tamper-evident access audit |
| Compromised upstream source or archive | Redirect, XML entity/resource attack, oversized/compressed content | SSRF, local network access, parser exhaustion, corrupted/quarantined data | Redirect policy, egress filtering, safe XML parser, strict extraction budgets, provenance and quarantine |
| Malicious dependency/build artifact | Dependency substitution or compromised CI workflow/artifact | Credential theft, model/data tampering | Full dependency scanning, pinned actions/toolchains, SBOM, artifact signing/provenance, protected CI permissions |
| Model user or researcher | Prompt probing, repeated outputs, extraction or membership inference | Training-data memorization/disclosure or sensitive inference | Data minimization, training exclusion controls, privacy red-team, access/rate policies, release review |
| Lost device, backup, or storage media | Read copied SQLite/WAL/corpus/checkpoint files | Bulk disclosure of sensitive records or model/data | Encryption at rest, key separation/rotation, backup encryption/expiry, restore and deletion testing |

This is a repository-level threat model, not a complete deployment threat model. Network topology, identity issuer, providers, data-subject population, cloud controls, attacker capabilities, and business impact must be supplied by system owners before production risk acceptance.

## Governance and Decision Rights

| Authority | Required responsibility | Enforcement requirement |
|---|---|---|
| CEO | Strategic oversight and business authorization | Cannot override law, consent, contracts, licence restrictions, privacy decisions, or security release gates. |
| Data Compliance Officer | Provenance, rights, privacy, purpose, retention, and dataset compliance | Decision must be attributable to an authenticated authorized identity and bound to source/version/purpose/evidence. |
| Approved Mental Health Professional | Clinical suitability, safety, and mental-health content review | Decision must be authenticated, scoped to the exact content/use, and independently recorded. |
| Technical/Security Lead | Threat model, architecture, access controls, implementation, testing, incidents | Must not receive routine unrestricted access to private journals solely by virtue of infrastructure duties. |
| Privacy/security incident owner | Classification, containment, evidence, notifications, recovery | Named, trained, reachable, and empowered; exercise the runbook before launch. |

The current local corpus CLI stores authority identities as supplied text and does not authenticate these roles. The table defines the target control, not a claim that current process enforces it.

## Hardening Workstreams

| Workstream | Current posture | Required outcome |
|---|---|---|
| 1. Identity and access | Tenant/scope checks and injected auth exist; MFA, operator roles, and credential lifecycle are external/incomplete. | Authenticated RBAC/ABAC, MFA for privileged access, least privilege, service identity, credential rotation/revocation, access reviews. |
| 2. Encryption and keys | Test split uses AES-256-GCM; user records and ordinary corpus artifacts rely on filesystem/deployment controls. | TLS on every network hop, encryption for databases/WAL/files/backups/checkpoints, managed keys, rotation, recovery and access separation. |
| 3. Privacy architecture | Purpose-specific consent interfaces, owner scoping, expiry/deletion hooks. | Minimize data; separate identifiers; prohibit journal/therapy data in training by default; implement notice, consent withdrawal, export/correction/deletion and retention propagation. |
| 4. Dataset governance | Provenance, licence fields, approvals, hashes, quarantine and split checks exist; roles are self-attested and heuristic privacy screening is incomplete. | Authenticated approvals, rights/legal gate, evidence lineage, human privacy review, contamination/duplicate strategy, restricted storage, access audit. |
| 5. Model security/privacy | Checksum-verified loader and restricted inference checkpoint loading; no privacy leakage evaluation found. | Poisoning controls, signed artifact lineage, extraction/adversarial tests, memorization and membership-inference assessment, version rollback/revocation. |
| 6. API/application | Bounded JSON APIs, auth hooks, scoped access, some rate limits and safe logging exist; core client redirect flaw is verified. | Correct redirect behavior, robust per-object authorization, distributed quotas, secret safety, endpoint security verification and compatibility tests. |
| 7. Infrastructure | Local Docker Compose binds to loopback; container is non-root, read-only, drops capabilities; production infrastructure is not selected/verified. | Segmentation, egress policy, hardened gateway/database, encrypted backups, image scanning, vulnerability management, monitoring and configuration review. |
| 8. Mental-health safeguards | Consent and safety-provider interfaces exist; actual service providers and therapy-note access model are not deployed. | Separate user records, restricted note access, least-privilege support workflows, clinician-approved escalation handling, audited break-glass access. |
| 9. Auditability | Local metadata audit trails and approval history exist; database logs are mutable and not independently protected. | Tamper-evident external audit, actor/access/permission history, dataset-to-model lineage, deployment traceability, incident records. |
| 10. Incident/recovery | Operator templates exist; no exercised response, backup restore, or credential-revocation drill evidenced. | Named ownership, breach playbooks, tested revocation, backup/DR drills, dataset/checkpoint rollback, measured RTO/RPO. |

## Standards and Legal Benchmarks

Use OWASP ASVS for application verification planning, OWASP Top 10 for vulnerability review, NIST CSF 2.0 for organizational security outcomes, NIST Privacy Framework for privacy risk management, and ISO/IEC 27001 and 27701 as management-system references. Create a control crosswalk with evidence and owners; do not claim conformity or certification based on this repository review. Applicable Ugandan, UK, EU/EEA, and other jurisdictional obligations require qualified legal/privacy assessment based on actual deployments and data flows.

## Phased Programme and Acceptance Gates

| Phase | Deliverable | Exit criteria |
|---|---|---|
| 1. Security/privacy audit | This repository-level report, evidence register, preliminary PIA screen, and threat model. | Findings and boundaries reviewed by Data Compliance Officer and Technical/Security Lead; external deployment and legal gaps are explicitly assigned. |
| 2. Privacy impact assessment | Complete PIA/DPIA as required for actual product, population, controller/processor roles, and jurisdictions. | Purposes, necessity, legal basis, data flows, children/safeguarding, processors/transfers, retention, rights and residual risks approved by qualified reviewers. |
| 3. Threat modelling | Deployment-specific assets, trust boundaries, attacker capabilities, abuse cases, and risk decisions. | System owners validate the model; high risks have controls, owners, and testable acceptance criteria. |
| 4. Hardening implementation | Close P0 findings first, then P1/P2 findings; update tests and architecture docs. | SP-01 to SP-05 closed for relevant use; secure XML/network boundaries; storage/key lifecycle and deletion controls implemented; no accepted critical/high residual risks without documented owner approval. |
| 5. Independent verification | Security tests, privacy tests, access-control tests, dependency/artifact scans, staging exercises, and independent penetration test where authorized. | Tests exercise real deployment topology and adversarial tenant/role/data cases; findings have evidence and closure decisions. No third-party test is claimed until performed. |
| 6. Security sign-off | Versioned readiness decision and evidence bundle. | Separate sign-offs from Technical/Security Lead, Data Compliance Officer, Approved Mental Health Professional where health content is involved, and executive owner; release scope and residual risks are explicit. |

### Minimum pre-training gate

- Exact source rights and intended training purpose documented; no approval status substitutes for a legal/contractual basis.
- Authenticated, independently authorized approval decisions bound to immutable source/document hashes and purpose.
- Personal journals, therapy-session notes, private conversations, and user wellbeing records excluded unless a separate lawful basis, explicit purpose-specific consent/authority, privacy review, and data-subject rights process are established.
- Direct and indirect privacy screening, qualified review, quarantine access, retention, deletion, and incident handling are tested.
- Prepared data, registry, keys, logs, backups, and training artifacts are access-controlled and protected; test split key is kept outside the training environment.
- Dataset-to-tokenizer-to-checkpoint provenance is verifiable and a model privacy/leakage evaluation plan is approved.

### Minimum pre-production gate

- Production identity provider, MFA, roles/scopes, service credentials, rotation/revocation, TLS, network controls, encrypted persistence/backups, key management, distributed quotas, secure logging, and alert ownership are deployed and tested.
- Consent, Safety, Verify, data deletion/export, retention purge, migration, backup restore, incident response, and rollback flows are exercised end-to-end.
- Independent security/privacy review and authorized penetration testing are completed; high/critical findings are resolved or formally risk-accepted by accountable owners.
- Security tests, dependency scans, secret scans, artifact provenance, and signed/versioned release controls run in CI.

## Current Deliverable Status

| Deliverable | Status as of 2026-11-11 |
|---|---|
| Comprehensive security audit report | Repository-level initial audit recorded here; not an external or deployment audit. |
| Privacy impact assessment | Preliminary engineering screen only; statutory assessment and legal review remain open. |
| Threat model and attack-surface register | Preliminary repository model recorded here; deployment-specific model remains open. |
| Data governance/classification framework | Existing corpus governance and approval documents provide substantial rules; authenticated enforcement and user-data governance remain incomplete. |
| Security architecture specification | Recommendation-specific reference architecture exists; extend and verify for corpus/training and actual production platform. |
| Prioritized remediation plan | Findings SP-01 through SP-12 and phased gates recorded here. |
| Automated security testing framework | Partial CI, unit tests, Bandit, and runtime `pip-audit`; coverage and gates remain incomplete. |
| Final security readiness assessment | **Not ready for real-user or production use.** Requires Phase 2-6 evidence and independent sign-off. |

## Priority 5 Database and Storage Security Update (2026-11-12)

Sensitive SQLite repositories for recommendations (including journal-like
records), wellbeing scores, and tenant knowledge now fail to initialize unless
`PAMHA_ENVIRONMENT` explicitly identifies local development or testing. This
prevents these plaintext SQLite backends from being selected in staging or
production. The recommendations API also has a default in-process tenant
request limiter and caps private-history pages at 100 records.

These are safety gates and API-side defense-in-depth, not encryption or
production isolation. SQLite data, journals, and audit events remain plaintext;
the mutation audit is not tamper-resistant and reads are not comprehensively
audited. A production encrypted database adapter, database-enforced tenant
isolation, isolated service identities/keys, protected backups and restores,
TLS deployment verification, and distributed extraction monitoring remain
unimplemented. See [Database and storage security](database-and-storage-security.md).
The Priority 5 acceptance criterion remains **open**; do not process real-user
health data with the included SQLite repositories.

## Priority 6 API and Application Security Update (2026-11-12)

Added consistent strict JSON parsing that rejects duplicate keys and
non-standard numeric values; enabled default bounded per-tenant request
limiting for assessment, insight, score, and verification APIs; retained
existing recommendation and knowledge throttles; added standard response
security headers to the score/insight/verification/assessment APIs; and
restricted knowledge upload names/types at the repository/API boundary.

These are code-level controls, not evidence of OWASP conformance. Rate limits
are process-local; identity verification remains injected; TLS and trusted
proxy configuration are deployment responsibilities. This codebase has no
browser-cookie session or account lifecycle endpoints, so CSRF/session and
account-enumeration flows require controls in any integrating identity/UI
system. See [API and application security](api-application-security.md) for
the ASVS/API Top 10 status and pre-production verification plan. Priority 6
remains **open** pending full route testing and independent deployment review.

## Priorities 7-10 — Infrastructure, Response, Health Data, and Independent Review

The local inference container has non-root/read-only/capability-drop protections.
Dependabot is scheduled weekly. Added `.github/workflows/security-assurance.yml`
to scan all application source for high-severity Bandit findings, audit the
runtime dependency set, review pull-request dependency changes, and validate
and scan the AWS Terraform foundation. Added `infra/aws/foundation` with
private multi-AZ networking, VPC endpoints, scoped security groups and ECS
roles, encrypted/versioned artifact and audit buckets, CloudTrail and VPC flow
logs, S3 access logs, and notification wiring. Local Terraform format,
validation, dependency-graph, and Checkov scans pass; local Bandit high-severity
scan returned no findings. The Docker daemon is unavailable and workflow
execution on GitHub has not been observed. The foundation has not been applied
to AWS, and its SNS topic has no subscriber. There is no deployable application
stack: inference still requires a local SQLite model registry and local
artifacts, so storage integration, ingress, image scanning/signing, and backup
recovery remain deployment gates.
See
[Infrastructure and cloud security](infrastructure-cloud-security.md).

Expanded operational requirements for centralized event monitoring,
tamper-evident audit export, breach handling, recovery exercises, and compliance
reporting are recorded in
[Security monitoring, audit, and incident response](security-monitoring-and-incident-response.md).
No deployed durable event pipeline, protected cross-account audit store,
incident on-call roster, or executed tabletop/restore evidence is present.

Added [Mental-health data protection](mental-health-data-protection.md) to
document existing owner/tenant-scoped application behavior and clinical,
journal, therapist, minor, crisis, profiling, and social/clinical separation
gaps. No therapist portal, age assurance, youth safeguarding workflow, or
clinical record access system is supplied here; real-user clinical deployment
remains blocked.

Added an [Independent security verification plan](independent-security-verification.md)
with evidence requirements for penetration testing, privacy review, access
control, AI red teaming, disaster recovery, and independent sign-off. None of
these external exercises has been evidenced as completed.

**Status:** Priorities 7, 8, 9, and 10 remain **open** for production. The new
workflow and documents are repository controls and plans, not proof of cloud
security, operational monitoring, clinical safety, legal compliance, or
independent verification.

## Code-level remediation update (2026-11-13)

The Python API client and corpus downloader now refuse HTTP redirects rather
than following them with authenticated or allowlisted requests. Regression
tests verify that redirect targets receive no request. Untrusted XML parsing
in corpus acquisition, MeSH processing, and candidate review now uses
`defusedxml` to reject entity declarations.

These changes do not complete the related production gates. Source host DNS and
network egress still require deployment-level controls; XML decompressed-size
and parser resource limits still need explicit bounds. The Cognito integration
now authenticates registry authority decisions and stores the configured issuer
and signed subject, but its pool, token customization, MFA policy, and
revocation backend must be configured and independently tested before those
approvals are trusted in production. Encrypted production storage, privacy
lifecycle, operational monitoring, recovery, and independent verification
remain open as described above.

## Audit Reproduction Notes

- Focused tests: `67 passed` across inference security/API, recommendation API, knowledge API/repository, corpus registry, and prepared dataset suites, using the selected repository virtual environment.
- Whole-source Bandit: `0 high`, `14 medium`, `23 low`; detailed manual triage is summarized above.
- Runtime dependency scan: no known vulnerabilities reported for `deployment/requirements-runtime.txt` at scan time. Vulnerability databases and dependency versions change; rerun before each release.
- Historical rights-gate probe used a temporary SQLite registry and synthetic text. Current code returns pending review when AI-training or commercial-training permission is unknown. Historical caller-supplied authority identities are no longer accepted by the registry without a configured verifier.
- Historical client redirect probe used two loopback HTTP servers and a dummy token; it reproduced bearer-header forwarding before the redirect hardening. The regression test now verifies the redirect target receives no request.
- This document began as a read-only repository review; subsequent identity, redirect, XML, and model-security changes and remaining production gaps are summarized above. The separate knowledge-ingestion atomicity change remains independent of this workstream.

## Retention and storage update (2026-11-13)

The current code now blocks dataset authority decisions without a trusted
identity verifier, binds the CLI approver to a verified Cognito tenant, role,
and recent MFA, and keeps unknown AI-training or commercial-training rights in
pending review. The SDK and acquisition downloaders refuse redirects. These
are repository controls; production Cognito claim customization, MFA policy,
and shared token revocation remain deployment gates.

Sensitive SQLite repositories are restricted to local development/testing.
PostgreSQL recommendation/score adapters, tenant-role RLS/tombstone migrations,
a durable deletion coordinator for those stores, and Terraform definitions
for private encrypted RDS are now present. They have not been validated against
live RDS or deployed. Knowledge, external processors, backups, restore
reconciliation, and model artifacts remain outside the deletion coordinator.
Do not process real-user data in these SQLite repositories.

The configurable retention loader, per-category service TTL support,
metadata-only deletion-verification report, inventory, and proposed daily /
30-day backup settings are described in the
[retention and deletion architecture](data-retention-and-deletion-architecture.md).
The example periods are unapproved; no data was deleted and no lifecycle
policy was activated. Account inactivity processing, export, durable
cross-store tombstones, external processor deletion, backup expiry, restore
reconciliation, and legal-hold operations remain open. XML parsing now rejects
unsafe entities, but process isolation and explicit decompressed-size/time
limits are still required. Model privacy tests remain synthetic utilities and
do not establish leakage resistance for a release model. CI scans are still
partial; secret/history scanning, SBOM publication, and artifact provenance
need explicit CI implementation and verification.
