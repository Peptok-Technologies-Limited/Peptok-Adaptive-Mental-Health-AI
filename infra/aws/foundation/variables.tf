variable "aws_region" {
  description = "AWS region selected after data-residency and legal review."
  type        = string
}

variable "availability_zones" {
  description = "At least two available AZ names in aws_region."
  type        = list(string)

  validation {
    condition     = length(var.availability_zones) >= 2 && length(var.availability_zones) <= 8 && length(distinct(var.availability_zones)) == length(var.availability_zones)
    error_message = "Provide between two and eight unique availability zones."
  }
}

variable "name" {
  description = "Short environment name used in AWS resource names."
  type        = string
  default     = "pamha"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,14}$", var.name))
    error_message = "name must be 2-15 lowercase letters, digits, or hyphens and start with a letter."
  }
}

variable "vpc_cidr" {
  description = "Non-overlapping private IPv4 range reserved for this environment."
  type        = string
  default     = "10.64.0.0/16"

  validation {
    condition     = can(cidrnetmask(var.vpc_cidr)) && can(tonumber(split("/", var.vpc_cidr)[1]) >= 16 && tonumber(split("/", var.vpc_cidr)[1]) <= 20)
    error_message = "vpc_cidr must be a valid IPv4 CIDR between /16 and /20 so the subnet layout fits the selected AZ count."
  }
}

variable "ecr_repository_arn" {
  description = "Exact ECR repository ARN from which the future application task may pull its image."
  type        = string
}

variable "tenant_credentials_secret_arn" {
  description = "Existing Secrets Manager ARN containing the tenant credential JSON array. The secret value is never managed by this Terraform."
  type        = string
}

variable "tenant_credentials_kms_key_arn" {
  description = "Optional customer-managed KMS key ARN encrypting the tenant credentials secret."
  type        = string
  default     = null
}

variable "artifact_noncurrent_expiration_days" {
  description = "Days to retain noncurrent model-artifact versions; set according to approved recovery and retention policy."
  type        = number
  default     = 90

  validation {
    condition     = var.artifact_noncurrent_expiration_days >= 30 && var.artifact_noncurrent_expiration_days <= 3650
    error_message = "Artifact version retention must be between 30 and 3650 days."
  }
}

variable "audit_log_retention_days" {
  description = "CloudWatch retention for application and CloudTrail log groups. S3 audit objects are retained separately."
  type        = number
  default     = 365

  validation {
    condition     = contains([1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288, 3653], var.audit_log_retention_days)
    error_message = "audit_log_retention_days must be a supported CloudWatch Logs retention period."
  }
}

variable "flow_log_retention_days" {
  description = "Retention for VPC flow-log metadata in CloudWatch Logs."
  type        = number
  default     = 365

  validation {
    condition     = contains([1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288, 3653], var.flow_log_retention_days)
    error_message = "flow_log_retention_days must be a supported CloudWatch Logs retention period."
  }
}

variable "tags" {
  description = "Additional non-sensitive resource tags."
  type        = map(string)
  default     = {}
}
