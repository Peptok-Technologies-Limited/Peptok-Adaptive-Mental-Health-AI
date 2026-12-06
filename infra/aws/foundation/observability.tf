locals {
  database_alarm_metrics = {
    cpu = {
      metric_name         = "CPUUtilization"
      comparison_operator = "GreaterThanOrEqualToThreshold"
      statistic           = "Average"
      threshold           = var.database_alarm_thresholds.cpu_percent
      unit                = "Percent"
      description         = "RDS CPU utilization reached the approved threshold."
    }
    free_storage = {
      metric_name         = "FreeStorageSpace"
      comparison_operator = "LessThanOrEqualToThreshold"
      statistic           = "Minimum"
      threshold           = var.database_alarm_thresholds.free_storage_bytes
      unit                = "Bytes"
      description         = "RDS free storage reached the approved minimum."
    }
    connections = {
      metric_name         = "DatabaseConnections"
      comparison_operator = "GreaterThanOrEqualToThreshold"
      statistic           = "Maximum"
      threshold           = var.database_alarm_thresholds.database_connections
      unit                = "Count"
      description         = "RDS database connections reached the approved threshold."
    }
  }
}

resource "aws_sns_topic" "operations" {
  name              = "${var.name}-operational-alerts"
  kms_master_key_id = "alias/aws/sns"

  tags = {
    Name        = "${var.name}-operational-alerts"
    Environment = var.name
  }
}

data "aws_iam_policy_document" "operations_alerts" {
  statement {
    sid       = "AllowCloudWatchAlarmsFromThisEnvironment"
    effect    = "Allow"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.operations.arn]

    principals {
      type        = "Service"
      identifiers = ["cloudwatch.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }

    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values = [
        "arn:${data.aws_partition.current.partition}:cloudwatch:${var.aws_region}:${data.aws_caller_identity.current.account_id}:alarm:${var.name}-database-*",
        "arn:${data.aws_partition.current.partition}:cloudwatch:${var.aws_region}:${data.aws_caller_identity.current.account_id}:alarm:${var.name}-application-*",
      ]
    }
  }
}

resource "aws_sns_topic_policy" "operations" {
  arn    = aws_sns_topic.operations.arn
  policy = data.aws_iam_policy_document.operations_alerts.json
}

resource "aws_sns_topic_subscription" "operations_email" {
  topic_arn = aws_sns_topic.operations.arn
  protocol  = "email"
  endpoint  = var.operations_alert_email

  depends_on = [aws_sns_topic_policy.operations]

  lifecycle {
    precondition {
      condition     = var.operations_alerting_approved
      error_message = "Operational alert routing requires an explicitly approved on-call destination."
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "database" {
  for_each = local.database_alarm_metrics

  alarm_name          = "${var.name}-database-${each.key}"
  alarm_description   = each.value.description
  comparison_operator = each.value.comparison_operator
  evaluation_periods  = var.database_alarm_thresholds.evaluation_periods
  datapoints_to_alarm = var.database_alarm_thresholds.datapoints_to_alarm
  metric_name         = each.value.metric_name
  namespace           = "AWS/RDS"
  period              = 60
  statistic           = each.value.statistic
  threshold           = each.value.threshold
  unit                = each.value.unit
  treat_missing_data  = "missing"

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.database.id
  }

  alarm_actions             = [aws_sns_topic.operations.arn]
  ok_actions                = [aws_sns_topic.operations.arn]
  insufficient_data_actions = [aws_sns_topic.operations.arn]

  lifecycle {
    precondition {
      condition     = var.operations_alerting_approved
      error_message = "Database alarms require approved thresholds and an approved alert destination."
    }
  }

  tags = {
    Name        = "${var.name}-database-${each.key}"
    Environment = var.name
  }
}

resource "aws_cloudwatch_metric_alarm" "application_availability" {
  alarm_name          = "${var.name}-application-availability"
  alarm_description   = "Inference request availability is below the approved SLO target."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = var.application_slo_thresholds.evaluation_periods
  datapoints_to_alarm = var.application_slo_thresholds.datapoints_to_alarm
  threshold           = var.application_slo_thresholds.availability_target_percent
  treat_missing_data  = "missing"

  metric_query {
    id          = "total"
    return_data = false

    metric {
      metric_name = "InferenceRequestsTotal"
      namespace   = "PAMHA/Inference"
      period      = var.application_slo_thresholds.period_seconds
      stat        = "Sum"
      unit        = "Count"

      dimensions = {
        Service = "inference"
      }
    }
  }

  metric_query {
    id          = "good"
    return_data = false

    metric {
      metric_name = "InferenceRequestsGood"
      namespace   = "PAMHA/Inference"
      period      = var.application_slo_thresholds.period_seconds
      stat        = "Sum"
      unit        = "Count"

      dimensions = {
        Service = "inference"
      }
    }
  }

  metric_query {
    id          = "availability"
    expression  = "IF(total > 0, 100 * good / total, 100)"
    label       = "Inference request availability percent"
    return_data = true
  }

  alarm_actions             = [aws_sns_topic.operations.arn]
  ok_actions                = [aws_sns_topic.operations.arn]
  insufficient_data_actions = [aws_sns_topic.operations.arn]

  lifecycle {
    precondition {
      condition     = var.application_slo_approved
      error_message = "Application SLO alarms require owner-approved objectives and an approved alert destination."
    }
    precondition {
      condition     = var.operations_alerting_approved
      error_message = "Application SLO alarms require an approved operational alert destination."
    }
  }

  tags = {
    Name        = "${var.name}-application-availability"
    Environment = var.name
  }
}

resource "aws_cloudwatch_metric_alarm" "application_latency" {
  alarm_name          = "${var.name}-application-p95-latency"
  alarm_description   = "Inference request p95 latency is above the approved SLO threshold."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = var.application_slo_thresholds.evaluation_periods
  datapoints_to_alarm = var.application_slo_thresholds.datapoints_to_alarm
  extended_statistic  = "p95"
  metric_name         = "InferenceRequestLatencySeconds"
  namespace           = "PAMHA/Inference"
  period              = var.application_slo_thresholds.period_seconds
  threshold           = var.application_slo_thresholds.latency_p95_seconds
  unit                = "Seconds"
  treat_missing_data  = "missing"

  dimensions = {
    Service = "inference"
  }

  alarm_actions             = [aws_sns_topic.operations.arn]
  ok_actions                = [aws_sns_topic.operations.arn]
  insufficient_data_actions = [aws_sns_topic.operations.arn]

  lifecycle {
    precondition {
      condition     = var.application_slo_approved
      error_message = "Application SLO alarms require owner-approved objectives and an approved alert destination."
    }
    precondition {
      condition     = var.operations_alerting_approved
      error_message = "Application SLO alarms require an approved operational alert destination."
    }
  }

  tags = {
    Name        = "${var.name}-application-p95-latency"
    Environment = var.name
  }
}

resource "aws_cloudwatch_metric_alarm" "application_error_budget_burn" {
  alarm_name          = "${var.name}-application-error-budget-burn"
  alarm_description   = "Inference error-budget burn rate is above the approved threshold."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = var.application_slo_thresholds.evaluation_periods
  datapoints_to_alarm = var.application_slo_thresholds.datapoints_to_alarm
  threshold           = var.application_slo_thresholds.error_budget_burn_rate
  treat_missing_data  = "missing"

  metric_query {
    id          = "total"
    return_data = false

    metric {
      metric_name = "InferenceRequestsTotal"
      namespace   = "PAMHA/Inference"
      period      = var.application_slo_thresholds.period_seconds
      stat        = "Sum"
      unit        = "Count"

      dimensions = {
        Service = "inference"
      }
    }
  }

  metric_query {
    id          = "good"
    return_data = false

    metric {
      metric_name = "InferenceRequestsGood"
      namespace   = "PAMHA/Inference"
      period      = var.application_slo_thresholds.period_seconds
      stat        = "Sum"
      unit        = "Count"

      dimensions = {
        Service = "inference"
      }
    }
  }

  metric_query {
    id          = "burn"
    expression  = "IF(total > 0, ((total - good) / total) / ((100 - ${var.application_slo_thresholds.availability_target_percent}) / 100), 0)"
    label       = "Inference error-budget burn rate"
    return_data = true
  }

  alarm_actions             = [aws_sns_topic.operations.arn]
  ok_actions                = [aws_sns_topic.operations.arn]
  insufficient_data_actions = [aws_sns_topic.operations.arn]

  lifecycle {
    precondition {
      condition     = var.application_slo_approved
      error_message = "Application SLO alarms require owner-approved objectives and an approved alert destination."
    }
    precondition {
      condition     = var.operations_alerting_approved
      error_message = "Application SLO alarms require an approved operational alert destination."
    }
  }

  tags = {
    Name        = "${var.name}-application-error-budget-burn"
    Environment = var.name
  }
}
