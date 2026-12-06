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
  description = "Existing Secrets Manager ARN referenced by the future workload execution role. The secret value is never managed by this Terraform."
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

variable "operations_alert_email" {
  description = "Approved operational on-call email; the SNS subscription must be confirmed before alerting is relied upon."
  type        = string

  validation {
    condition     = can(regex("^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$", var.operations_alert_email))
    error_message = "operations_alert_email must be a valid email address for an approved on-call destination."
  }
}

variable "operations_alerting_approved" {
  description = "Explicit approval that the on-call destination and database alarm thresholds are reviewed."
  type        = bool
  default     = false
}

variable "application_slo_approved" {
  description = "Explicit approval that inference SLO targets and alert windows are reviewed against an operating baseline."
  type        = bool
  default     = false
}

variable "application_slo_thresholds" {
  description = "Owner-selected inference availability, p95 latency, error-budget burn, and CloudWatch evaluation window."
  type = object({
    availability_target_percent = number
    latency_p95_seconds         = number
    error_budget_burn_rate      = number
    period_seconds              = number
    evaluation_periods          = number
    datapoints_to_alarm         = number
  })

  validation {
    condition = (
      var.application_slo_thresholds.availability_target_percent > 0 &&
      var.application_slo_thresholds.availability_target_percent < 100 &&
      var.application_slo_thresholds.latency_p95_seconds > 0 &&
      var.application_slo_thresholds.error_budget_burn_rate > 0 &&
      var.application_slo_thresholds.period_seconds >= 60 &&
      floor(var.application_slo_thresholds.period_seconds / 60) == var.application_slo_thresholds.period_seconds / 60 &&
      var.application_slo_thresholds.evaluation_periods >= 1 &&
      floor(var.application_slo_thresholds.evaluation_periods) == var.application_slo_thresholds.evaluation_periods &&
      var.application_slo_thresholds.period_seconds * var.application_slo_thresholds.evaluation_periods <= 604800 &&
      var.application_slo_thresholds.datapoints_to_alarm >= 1 &&
      floor(var.application_slo_thresholds.datapoints_to_alarm) == var.application_slo_thresholds.datapoints_to_alarm &&
      var.application_slo_thresholds.datapoints_to_alarm <= var.application_slo_thresholds.evaluation_periods
    )
    error_message = "Application SLO thresholds must be positive, availability below 100%, periods whole minutes, alarm windows no longer than seven days, and datapoints within the evaluation window."
  }
}

variable "database_alarm_thresholds" {
  description = "Owner-approved RDS alarm thresholds and evaluation window, selected from the measured deployment baseline."
  type = object({
    cpu_percent          = number
    free_storage_bytes   = number
    database_connections = number
    evaluation_periods   = number
    datapoints_to_alarm  = number
  })

  validation {
    condition = (
      var.database_alarm_thresholds.cpu_percent > 0 &&
      var.database_alarm_thresholds.cpu_percent <= 100 &&
      var.database_alarm_thresholds.free_storage_bytes > 0 &&
      var.database_alarm_thresholds.database_connections > 0 &&
      var.database_alarm_thresholds.evaluation_periods >= 1 &&
      floor(var.database_alarm_thresholds.evaluation_periods) == var.database_alarm_thresholds.evaluation_periods &&
      var.database_alarm_thresholds.datapoints_to_alarm >= 1 &&
      floor(var.database_alarm_thresholds.datapoints_to_alarm) == var.database_alarm_thresholds.datapoints_to_alarm &&
      var.database_alarm_thresholds.datapoints_to_alarm <= var.database_alarm_thresholds.evaluation_periods
    )
    error_message = "Alarm thresholds must be positive, CPU must not exceed 100%, and alarm datapoints must fit the evaluation window."
  }
}

variable "database_engine_version" {
  description = "Explicitly selected supported PostgreSQL major/minor version."
  type        = string

  validation {
    condition     = can(regex("^[0-9]+\\.[0-9]+$", var.database_engine_version))
    error_message = "database_engine_version must be an explicit major.minor value."
  }
}

variable "database_instance_class" {
  description = "RDS instance class selected after capacity and cost review."
  type        = string

  validation {
    condition     = can(regex("^db\\.[a-z0-9-]+\\.[a-z0-9]+$", var.database_instance_class))
    error_message = "database_instance_class must be an RDS db.* instance class."
  }
}

variable "database_name" {
  description = "Initial PostgreSQL database name."
  type        = string
  default     = "pamha"

  validation {
    condition     = can(regex("^[a-z][a-z0-9_]{0,62}$", var.database_name))
    error_message = "database_name must be a PostgreSQL identifier beginning with a lowercase letter."
  }
}

variable "database_master_username" {
  description = "Restricted bootstrap administrator; application services must use tenant-specific roles."
  type        = string
  default     = "pamha_admin"

  validation {
    condition     = can(regex("^[a-z][a-z0-9_]{0,62}$", var.database_master_username)) && var.database_master_username != "postgres"
    error_message = "database_master_username must be a non-reserved PostgreSQL identifier."
  }
}

variable "database_allocated_storage_gib" {
  description = "Initial encrypted gp3 storage capacity; select from measured capacity planning."
  type        = number

  validation {
    condition     = var.database_allocated_storage_gib >= 20 && var.database_allocated_storage_gib <= 65536 && floor(var.database_allocated_storage_gib) == var.database_allocated_storage_gib
    error_message = "database_allocated_storage_gib must be a whole number between 20 and 65536."
  }
}

variable "database_max_allocated_storage_gib" {
  description = "Maximum autoscaled gp3 storage capacity selected from capacity planning."
  type        = number

  validation {
    condition     = var.database_max_allocated_storage_gib >= var.database_allocated_storage_gib && var.database_max_allocated_storage_gib <= 65536 && floor(var.database_max_allocated_storage_gib) == var.database_max_allocated_storage_gib
    error_message = "database_max_allocated_storage_gib must be a whole number at least the initial storage and at most 65536."
  }
}

variable "database_backup_retention_days" {
  description = "Approved RDS backup retention period. No value is selected by default."
  type        = number

  validation {
    condition     = var.database_backup_retention_days >= 1 && var.database_backup_retention_days <= 35 && floor(var.database_backup_retention_days) == var.database_backup_retention_days
    error_message = "database_backup_retention_days must be a whole number between 1 and 35 after approval."
  }
}

variable "database_backup_retention_approved" {
  description = "Explicit approval gate for the selected RDS backup retention period."
  type        = bool
  default     = false
}

variable "database_log_retention_days" {
  description = "Approved CloudWatch retention for PostgreSQL logs. No value is selected by default."
  type        = number

  validation {
    condition     = contains([1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288, 3653], var.database_log_retention_days)
    error_message = "database_log_retention_days must be a supported, approved CloudWatch Logs retention period."
  }
}

variable "database_log_retention_approved" {
  description = "Explicit approval gate for the selected PostgreSQL log retention period."
  type        = bool
  default     = false
}

variable "tags" {
  description = "Additional non-sensitive resource tags."
  type        = map(string)
  default     = {}
}
