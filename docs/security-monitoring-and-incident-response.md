# Security monitoring, audit, and incident response

## Status

This is a repository-level operational specification. The AWS Terraform
foundation defines account-level CloudTrail, VPC flow logs, S3 server-access
logs, and an encrypted SNS topic for log/object-change notifications, but it
has not been applied and the topic has no subscriber. The project therefore
has no deployed SIEM, alert routing, intrusion-detection service,
breach-detection capability, central cross-account append-only audit sink, or
on-call roster. Local SQLite audit records and in-process metrics are not
tamper-evident or durable across replicas. No incident exercise or recovery
drill is evidenced.

See the [operations runbook](../recommendations/docs/operations-runbook.md)
for existing credential, provider, data-exposure, outage, deployment, and
database recovery procedures.

## Minimum monitored events

Send minimized, access-controlled security events to a separately administered
central logging destination. Include a UTC timestamp, request/correlation ID,
service/version, authenticated actor and tenant identifiers (or approved
pseudonyms), action, resource category, decision/result, and source network
metadata only where lawful and necessary. Never include bearer tokens,
passwords, journal or therapy-note text, crisis narrative, raw request bodies,
or unnecessary clinical attributes.

Alert and investigate:

- credential failures, expired/revoked credential attempts, privilege/scope
  changes, MFA failures for administrative identities, and unusual
  authentication sources;
- cross-tenant/object authorization denials, repeated identifier probing,
  abnormal read volume, repeated pagination, export attempts, and rate-limit
  bursts;
- administrative, role, network, firewall, key, backup, and retention-policy
  changes;
- unexpected application/database egress, new process/container behavior,
  image drift, suspicious secrets access, and vulnerability exploitation
  indicators;
- audit pipeline gaps or integrity-check failures, database/backup access,
  backup deletion, restore events, and unusual download volume;
- Safety/consent/verification failures, crisis-escalation delivery errors,
  deletion backlog, and access to private clinical/journal categories.

Use thresholds based on a measured deployment baseline; a 429 rate or one
denied access is not by itself proof of an attack. Alert routing and
investigation must avoid exposing sensitive health content.

## Audit integrity and retention

Application audit rows are currently co-located with application data and may
be modified by a database administrator. Before production, stream events to
an append-only or cryptographically chained destination with separate
administrative credentials, restricted read access, integrity verification,
time synchronization, monitored delivery gaps, and an approved retention and
deletion schedule. Protect audit backups independently. Do not use audit
retention to retain journal content or other unnecessary personal data.

Log access to audit records and privileged queries. Restrict break-glass
access to named responders, require a reason and time limit, alert immediately,
and review every use. Legal holds and incident evidence preservation must be
approved and documented by the authorized privacy/legal owner.

## Periodic audit and alert-path review

The security and privacy owners must approve the review cadence and reviewer
before launch; no cadence or owner is currently assigned. For each review
period, record the UTC time range, reviewer, systems and log sources checked,
query or evidence references, delivery/integrity gaps, privileged and
break-glass access reviewed, findings, action owner, due date, and sign-off.
Review only minimized metadata and do not copy health-data payloads into the
review record.

After alerting is deployed, exercise the path using a controlled synthetic
alarm: verify the source event, CloudWatch state transition, SNS delivery and
recipient confirmation, acknowledgement/escalation, recovery notification,
and resulting incident record. Record missing delivery as a failed exercise;
do not treat a configured topic or a unit test as proof that an on-call person
received and acted on an alert. Repeat the exercise after routing, credential,
or ownership changes.

## Incident handling

Assign, before launch, a 24/7 incident commander/escalation path appropriate
to service risk; security, privacy/data-protection, clinical/safeguarding,
communications, and legal owners; and tenant/platform contacts. The initial
response checklist is:

1. Declare severity, name the incident commander, open a restricted case, and
   record UTC timestamps and request IDs.
2. Contain by isolating the affected workload/network or tenant, disabling
   affected integrations, and revoking credentials/keys. Preserve safe service
   behavior and do not disable crisis safeguards to restore availability.
3. Preserve forensic metadata and chain of custody in an access-controlled
   evidence store. Do not copy health-data payloads into tickets, email, or
   chat; preserve content only when essential, authorized, and access-limited.
4. Determine affected systems, tenants, data categories, identities, access
   window, recipients, processors, backups, and potential onward disclosures.
   Treat uncertainty as unresolved; do not assert that no data was accessed
   merely because no log exists.
5. Engage privacy, clinical/safeguarding, and legal owners to assess user
   safety, support needs, containment, lawful notification duties, and
   jurisdictional deadlines. Notify affected parties through approved,
   accessible channels as required; do not delay legally required reporting
   while waiting for perfect forensic certainty.
6. Eradicate the access path, rotate affected secrets, restore from verified
   clean artifacts/backups, and run tenant isolation, consent, deletion, and
   safety checks before re-opening traffic.
7. Complete a blameless review with root cause, impact, decisions, notification
   rationale, evidence gaps, corrective-action owners/dates, and retest proof.
   Track actions to closure and update this response plan.

## Required exercises and reporting

Before production and at an approved recurring interval, run tabletop exercises
for at least: cross-tenant journal disclosure, compromised staff/service
credential, ransomware or database corruption, deletion/backup conflict,
Safety-provider outage, and cloud-region failure. Run isolated backup restores
and test evidence integrity. Measure and approve RTO/RPO; they are currently
undefined.

Produce a periodic, minimized compliance/security report covering control
coverage, access reviews, vulnerability findings/aging/exceptions, incidents
and notification decisions, audit delivery/integrity, deletion/retention
attestations, backup/restore outcomes, training, and outstanding risks. Limit
audience and retention; reports must not include therapy notes or individual
clinical profiles unless strictly necessary and authorized.

Until central monitoring, independently protected audit, named response
ownership, and exercises are deployed and evidenced, **Priority 8 remains
open**.
