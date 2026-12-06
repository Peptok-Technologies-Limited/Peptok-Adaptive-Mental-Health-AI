# AWS security foundation

This Terraform root module creates an AWS security foundation, not a deployable
PAMHA application. It contains:

- A multi-AZ VPC with private application subnets, isolated data subnets, no
  internet gateway/NAT, and private endpoints for ECR, CloudWatch Logs,
  Secrets Manager, KMS, STS, and S3.
- Security groups with no inbound application access, endpoint-only HTTPS
  egress, and a reserved PostgreSQL path from the application group to the
  isolated data group.
- An encrypted, private, multi-AZ RDS PostgreSQL instance with a dedicated
  KMS key, forced TLS, RDS-managed bootstrap secret, deletion protection, and
  required (not defaulted) backup and database-log retention approvals.
- An encrypted, versioned, public-access-blocked model-artifact bucket, a
  separate encrypted CloudTrail bucket, and a dedicated S3 server-access-log
  sink.
- Multi-region CloudTrail management events, model-artifact S3 object data
  events, log-file validation, CloudTrail-to-CloudWatch delivery, S3 bucket
  access logs and object-change notifications, all-VPC flow-log metadata, and
  encrypted CloudWatch log groups with explicit retention.
- A separately encrypted operations-alert SNS topic, an on-call email
  subscription, RDS CPU/free-storage/connection alarms, and inference
  availability/p95-latency/error-budget-burn alarms. Database and application
  thresholds, the recipient, and explicit approvals are required inputs; SNS
  email confirmation is a separate operator action.
- Separate ECS task and execution roles. The task role has no AWS data
  permissions; the execution role can pull from one configured ECR repository,
  write one log group, and read one pre-existing tenant credential secret.

No values from a credentials secret are placed in Terraform state. Supply only
its ARN. The secret must already exist and contain the credential JSON expected
by the application; secret creation, rotation, and tenant credential
administration remain separate controlled operations.

## Important application integration gate

The current inference service reads its model registry and checkpoint files
from `PAMHA_REGISTRY_ROOT` on local storage. It does not read the artifact S3
bucket and has no managed model-registry adapter. The RDS instance is now
defined in this module, but no application service or task role is granted
database access. The master secret is for restricted bootstrap only and must
never be used by application traffic. The Python recommendation and score
adapters require per-tenant PostgreSQL login roles, RLS migrations, and a
tenant-scoped credential provider; this module does not provision those roles
or connect an application. Do not process real-user data until the application
integration, database role provisioning, migrations, backup/restore, and
deletion flows have been independently tested.

The database resource intentionally has no default backup/log retention values.
Terraform planning/apply is blocked until operators supply the selected values
and set their explicit approval flags. `prevent_destroy`, RDS deletion
protection, and mandatory final snapshots protect against accidental removal;
no apply has been performed by this change.

The VPC has no public subnets, load balancer, inbound firewall rule, or NAT.
This intentionally prevents an accidental public service. A separately
reviewed ingress tier and application service are future work.

The encrypted security-events SNS topic has no subscriber. Configure an
approved, access-controlled notification destination and alerting runbook
before relying on it for response. Cross-region bucket replication is
intentionally not selected until residency and destination-account decisions
are approved; the Checkov exceptions are documented next to those buckets.

The operational alert topic is separate from the security-events topic. Set
`operations_alert_email`, `database_alarm_thresholds`, and
`operations_alerting_approved` only after the on-call owner approves the
destination and selects thresholds from a measured database baseline. Confirm
the SNS email subscription before relying on the alarms, and send a controlled
test notification through each alarm path after deployment. The email endpoint
is stored in Terraform state; protect the state backend and do not commit the
address in a `.tfvars` file.

The inference image can emit low-cardinality CloudWatch Embedded Metric Format
events to stdout when `PAMHA_METRICS_EXPORTER=cloudwatch_emf`. The application
availability, p95-latency, and error-budget-burn alarms consume those metrics
in the `PAMHA/Inference` namespace. The AWS foundation does not create an
application task or connect its stdout to the configured CloudWatch log group,
so no metrics ingestion or alert delivery is established by this module.

Supply `application_slo_thresholds` only after the service owner approves
availability, latency, error-budget, and evaluation-window targets from a
measured operating baseline, and set `application_slo_approved=true` only
after review. The values have no defaults and must not be interpreted as
clinical, safety, or model-quality thresholds.

## Inputs and deployment

1. Complete residency, threat-model, account-boundary, AZ, CIDR-overlap,
   capacity/cost, RPO/RTO, and retention reviews before choosing `aws_region`,
   `availability_zones`, `vpc_cidr`, environment `name`, engine version, and
   instance/storage sizes.
2. Create the ECR repository and Secrets Manager secret using a separate
   restricted bootstrap process; set their exact ARNs in a local
   `terraform.tfvars` (never commit it).
3. Record explicit approval for both database backup and PostgreSQL log
   retention; set the corresponding values and approval flags only after the
   controller and operational owners sign off. Do not copy the proposed
   30-day backup window without approval.
4. Approve an on-call destination and RDS alarm baseline, then supply
   `operations_alert_email`, the `database_alarm_thresholds` object, and
   `operations_alerting_approved=true`. Do not rely on email alarms until the
   recipient confirms the SNS subscription.
5. Approve the application SLO baseline separately and supply the
   `application_slo_thresholds` object with
   `application_slo_approved=true`. Do not rely on these alarms until the
   application stdout is delivered to CloudWatch, metric emission is confirmed,
   and controlled alarm-path notifications are tested.
6. Configure remote Terraform state in a separate versioned, encrypted,
   access-controlled backend with locking. This module deliberately does not
   manage its own state backend.
7. Use short-lived AWS identity federation, review `terraform plan`, and apply
   only from a protected environment with an authorized approver. Verify the
   account, region, planned monthly cost, KMS policies, RDS subnet/security
   group, retention settings, alarm thresholds, and notification destination
   before apply. Do not use long-lived access keys or run `terraform apply`
   from an untrusted pull request.

Example validation:

```powershell
terraform fmt -check -recursive
terraform -chdir=infra/aws/foundation init -backend=false
terraform -chdir=infra/aws/foundation validate
checkov -d infra/aws/foundation --framework terraform
```

The module is not a multi-account organization trail or an immutable
compliance archive. Production use still needs a central logging account,
retention/object-lock decisions, SNS subscription and event alerting, an
approved break-glass process, and backup/restore exercises. CloudTrail and
bucket policies must be reviewed against the target AWS partition and region.
