output "vpc_id" {
  description = "Private PAMHA VPC ID."
  value       = aws_vpc.main.id
}

output "application_subnet_ids" {
  description = "Private subnets for a future application service."
  value       = { for az, subnet in aws_subnet.application : az => subnet.id }
}

output "isolated_data_subnet_ids" {
  description = "Isolated subnets for future managed data services."
  value       = { for az, subnet in aws_subnet.data : az => subnet.id }
}

output "application_security_group_id" {
  description = "No-ingress application security group with endpoint-only egress and reserved PostgreSQL egress."
  value       = aws_security_group.application.id
}

output "data_security_group_id" {
  description = "Data security group accepting PostgreSQL only from the application security group."
  value       = aws_security_group.data.id
}

output "database_endpoint" {
  description = "Private RDS PostgreSQL endpoint; application access still requires a tenant-role credential provider."
  value       = aws_db_instance.database.address
}

output "database_port" {
  description = "RDS PostgreSQL TLS port."
  value       = aws_db_instance.database.port
}

output "database_resource_id" {
  description = "RDS resource identifier for narrowly scoped IAM database authentication policies."
  value       = aws_db_instance.database.resource_id
}

output "database_master_secret_arn" {
  description = "RDS-managed bootstrap administrator secret; never use this credential for application traffic."
  value       = aws_db_instance.database.master_user_secret[0].secret_arn
}

output "database_kms_key_arn" {
  description = "Customer-managed KMS key encrypting RDS storage and RDS-managed master credentials."
  value       = aws_kms_key.database.arn
}

output "artifact_bucket_name" {
  description = "Private versioned model-artifact bucket; current inference code does not yet read from it."
  value       = aws_s3_bucket.artifacts.id
}

output "artifact_kms_key_arn" {
  description = "Customer-managed KMS key for model artifact objects."
  value       = aws_kms_key.artifacts.arn
}

output "cloudtrail_bucket_name" {
  description = "Private CloudTrail bucket with separate KMS encryption."
  value       = aws_s3_bucket.audit.id
}

output "s3_access_log_bucket_name" {
  description = "Dedicated S3 server-access-log sink using SSE-S3 as required for log delivery."
  value       = aws_s3_bucket.access_logs.id
}

output "cloudtrail_arn" {
  description = "Multi-region CloudTrail management and model-artifact data-event trail."
  value       = aws_cloudtrail.security.arn
}

output "security_events_topic_arn" {
  description = "Encrypted SNS topic for CloudTrail delivery and S3 object-change notifications. No subscriber is created."
  value       = aws_sns_topic.security_events.arn
}

output "operational_alerts_topic_arn" {
  description = "Encrypted SNS topic for approved RDS operational alarms; its email subscription requires confirmation."
  value       = aws_sns_topic.operations.arn
}

output "database_alarm_names" {
  description = "RDS CPU, free-storage, and connection alarm names routed to the operational alerts topic."
  value       = [for alarm in aws_cloudwatch_metric_alarm.database : alarm.alarm_name]
}

output "application_task_role_arn" {
  description = "Empty-by-default workload task role; add narrowly scoped permissions only as integrations are implemented."
  value       = aws_iam_role.application_task.arn
}

output "application_execution_role_arn" {
  description = "ECS execution role for exact image repository, log group, and tenant credential secret."
  value       = aws_iam_role.application_execution.arn
}

output "application_log_group_name" {
  description = "CloudWatch Logs group reserved for the future application task."
  value       = aws_cloudwatch_log_group.application.name
}

output "vpc_flow_log_group_name" {
  description = "Encrypted CloudWatch Logs group receiving all VPC flow-log metadata."
  value       = aws_cloudwatch_log_group.flow_logs.name
}
