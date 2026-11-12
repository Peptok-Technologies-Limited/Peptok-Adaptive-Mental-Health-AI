# Infrastructure and cloud security

## Repository evidence and boundaries

The repository includes a local Docker Compose inference profile and a
multi-stage Dockerfile. The runtime image runs as a non-root user; Compose
binds its port to loopback, uses a read-only container filesystem, a restricted
temporary filesystem, drops Linux capabilities, sets `no-new-privileges`, and
sets process/CPU/memory limits. These are local baseline controls, not evidence
of a production cloud deployment.

Dependabot checks Python and GitHub Actions dependencies weekly. CI already
audits the pinned inference runtime dependencies, and the added
`Security assurance` workflow scans all PAMHA Python source for high-severity
Bandit findings, re-audits runtime dependencies weekly/on change, and reviews
new pull-request dependencies. No Docker daemon is available in this
development environment, so container and Compose execution were not
validated here.

An AWS Terraform foundation is now tracked in
[`infra/aws/foundation`](../infra/aws/foundation/README.md). It defines a
private multi-AZ VPC, isolated data subnets, VPC endpoints, restrictive
security groups, KMS-encrypted/versioned S3 buckets, a multi-region CloudTrail
trail with CloudWatch delivery, VPC flow logs, S3 access logs and object-change
notifications, and least-privilege ECS task/execution roles. The security
workflow runs Terraform formatting/validation and Checkov against this module.

This is not a production application deployment. It has no public ingress,
load balancer, NAT, ECS service, or database. The inference runtime still uses
a local SQLite registry and local model files; it is not integrated with the
S3 bucket or a managed database. The execution role does not grant model
artifact access. Terraform has not been applied to an AWS account, and the
GitHub workflow has not yet been observed running. Do not treat the
configuration or local validation as proof of deployed security.

## Production requirements

1. **Network segmentation and firewalls:** place public ingress behind a
   managed TLS gateway/WAF; expose only required ports; deny direct public
   access to application, database, cache, storage and administration planes.
   Separate application, data, management, backup, and observability networks.
   Apply explicit ingress/egress allowlists and record firewall changes.
2. **Workload identity and cloud permissions:** give each workload a distinct
   short-lived identity. Scope permissions to exact resources/actions and
   tenant/data partitions. Separate runtime, deployment, backup/restore, key
   administration, and incident-response roles. Prohibit shared administrator
   keys and public storage policies; require MFA/approval for privileged
   control-plane changes.
3. **Containers and artifacts:** use reviewed base-image digests, rebuild on
   security updates, scan OS and Python layers, sign images and attest build
   provenance, and deploy only approved immutable image digests. Retain the
   existing non-root/read-only/capability-drop protections. Configure
   seccomp/AppArmor or the platform equivalent, resource quotas, admission
   policy, and isolated build runners. Do not mount cloud credentials or
   sensitive datasets into general CI.
4. **Dependencies and vulnerability management:** keep Dependabot and CI
   scans enabled; inventory all optional and development dependencies, not
   only the inference runtime. Triage findings by exploitability and data
   exposure, assign an owner and deadline, track exceptions with expiry, and
   rebuild/test/release patched images. Scans are point-in-time and do not
   prove absence of vulnerabilities.
5. **Infrastructure as code:** use the AWS foundation as a starting point,
   after region, account boundary, network overlap, retention, and threat-model
   reviews. Run format/validate, policy-as-code, secret scanning, and a
   security scanner on every change and scheduled drift review. Require peer
   review and protected-environment approval before apply. Add a central
   logging account, drift monitoring, alerting, deployment ingress, and
   workload integration before production; do not infer cloud posture from
   local Compose or un-applied Terraform.
6. **Disaster recovery:** implement encrypted, access-separated, immutable
   backups for databases, object storage, audit evidence, configuration and
   signing-key metadata. Define RTO/RPO with owners, test isolated restoration
   and tenant/data integrity, and exercise regional or provider outage
   procedures. Current RTO/RPO and restore success are unknown.

## Release evidence

Attach to each production release: firewall/segmentation and IAM review,
container scan/signature, dependency report and disposition, IaC policy
results, backup/restore drill evidence, residual-risk approvals, and the
deployment identity/image digest. The repository does not yet contain this
production release evidence; **Priority 7 remains open** until the foundation
is reviewed and deployed in an authorized account, the application is safely
integrated, and operational evidence is collected.
