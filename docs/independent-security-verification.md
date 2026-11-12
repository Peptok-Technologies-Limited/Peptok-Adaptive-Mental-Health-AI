# Independent security verification plan

## Status

No independent penetration test, privacy compliance assessment, production
access-control assessment, disaster-recovery exercise, or deployed-model red
team has been performed or provided as evidence in this repository. Unit tests,
Bandit, dependency scans, and local threat documentation are not substitutes.
No certification or regulatory compliance claim is made.

## Required independent work

Commission qualified, contractually authorized reviewers against a versioned
release candidate and deployment environment. Agree scope, rules of engagement,
data handling, and safe test accounts before testing. Do not test third-party
systems or production user data without explicit authorization.

| Workstream | Minimum evidence |
|---|---|
| Penetration testing | Scope/topology, test dates, tested build, findings/severity, exploitability evidence, remediation owners, retest status, and explicit exclusions. Include gateway, identity, APIs, tenant boundaries, admin paths, dependencies and cloud configuration. |
| Vulnerability assessment | Dependency/SBOM and container/IaC scans, image digests, scanner versions/database date, triage for reachable findings, exceptions with expiry, and patched/rebuilt evidence. |
| Privacy compliance | Independent data-flow and role review, DPIA/PIA and lawful-purpose/retention/rights assessment for actual jurisdictions and processors, data-subject scenario tests, and approved residual-risk register. Not legal advice unless provided by qualified counsel. |
| Access-control verification | Cross-tenant, cross-owner, staff/therapist, administrator, break-glass, minor/guardian, analytics/export, backup and deletion tests against the production-equivalent identity and data layer. |
| AI red team | Exact model/tokenizer/version and governed evaluation plan; adversarial prompt/injection, extraction, privacy leakage, membership/inversion/memorization, poisoning/backdoor and clinical-safety cases; aggregate results, uncertainty, mitigation and retest. Use synthetic canaries; do not expose personal test records in ordinary logs. |
| Disaster recovery | Independent observation of isolated backup restore, integrity and tenant checks, deletion/retention state, measured RTO/RPO, key-recovery process, and service failover/rollback evidence. |
| Independent review | Signed final report, reviewer independence/conflicts statement, risk acceptance by accountable owners, and release decision tied to exact artifacts/configuration. |

## Findings and closure

Track each issue by unique ID, affected asset/version, severity and rationale,
reproduction conditions, data/safety impact, owner, due date, mitigation,
retest evidence, and residual-risk acceptance/expiry. Block release on
unresolved critical/high issues unless an explicitly authorized executive and
security/privacy owner approve a time-bounded exception consistent with law
and policy. Verify fixes against the original test and regression suite.

The evidence package should contain reports and redacted results only; protect
raw exploit details, credentials, private prompts, clinical scenarios, and
personal data in a restricted evidence repository with retention controls.
Never commit secrets or sensitive test material to Git.

Until all applicable workstreams are completed and reviewed for the actual
release, **Priority 10 remains open**.
