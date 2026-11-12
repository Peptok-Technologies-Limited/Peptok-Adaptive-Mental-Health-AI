# AWS security foundation

This Terraform root module creates an AWS security foundation, not a deployable
PAMHA application. It contains:

- A multi-AZ VPC with private application subnets, isolated data subnets, no
  internet gateway/NAT, and private endpoints for ECR, CloudWatch Logs,
  Secrets Manager, KMS, STS, and S3.
- Security groups with no inbound application access, endpoint-only HTTPS
  egress, and a reserved PostgreSQL path from the application group to the
  isolated data group.
- An encrypted, versioned, public-access-blocked model-artifact bucket, a
  separate encrypted CloudTrail bucket, and a dedicated S3 server-access-log
  sink.
- Multi-region CloudTrail management events, model-artifact S3 object data
  events, log-file validation, CloudTrail-to-CloudWatch delivery, S3 bucket
  access logs and object-change notifications, all-VPC flow-log metadata, and
  encrypted CloudWatch log groups with explicit retention.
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
bucket and has no managed database adapter. The PostgreSQL security group is
reserved policy only: this module does not provision RDS or grant access to it.
Do not deploy the application on Fargate or place its SQLite registry on EFS
until storage is refactored and tested for the selected durable backend. The
bucket is not automatically populated, and the task roles intentionally have
no artifact read permission. Add the minimum permission and deployment
integration only with a reviewed code change.

The VPC has no public subnets, load balancer, inbound firewall rule, or NAT.
This intentionally prevents an accidental public service. A separately
reviewed ingress tier and application service are future work.

The encrypted security-events SNS topic has no subscriber. Configure an
approved, access-controlled notification destination and alerting runbook
before relying on it for response. Cross-region bucket replication is
intentionally not selected until residency and destination-account decisions
are approved; the Checkov exceptions are documented next to those buckets.

## Inputs and deployment

1. Complete residency, threat-model, account-boundary, AZ, CIDR-overlap, and
   retention reviews before choosing `aws_region`, `availability_zones`,
   `vpc_cidr`, and the environment `name`.
2. Create the ECR repository and Secrets Manager secret using a separate
   restricted bootstrap process; set their exact ARNs in a local
   `terraform.tfvars` (never commit it).
3. Configure remote Terraform state in a separate versioned, encrypted,
   access-controlled backend with locking. This module deliberately does not
   manage its own state backend.
4. Use short-lived AWS identity federation, review `terraform plan`, and apply
   only from a protected environment with an authorized approver. Do not use
   long-lived access keys or run `terraform apply` from an untrusted pull
   request.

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
