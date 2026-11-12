data "aws_iam_policy_document" "ecs_tasks_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:${data.aws_partition.current.partition}:ecs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:*"]
    }
  }
}

resource "aws_iam_role" "application_task" {
  name               = "${var.name}-application-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume_role.json
  description        = "PAMHA application task identity; intentionally has no AWS data permissions."
}

data "aws_iam_policy_document" "task_execution" {
  statement {
    sid       = "ECRAuthorizationToken"
    effect    = "Allow"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  statement {
    sid    = "PullOnlyConfiguredImageRepository"
    effect = "Allow"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:GetDownloadUrlForLayer",
    ]
    resources = [var.ecr_repository_arn]
  }

  statement {
    sid       = "WriteOnlyApplicationLogGroup"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.application.arn}:*"]
  }

  statement {
    sid       = "ReadOnlyTenantCredentialSecret"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [var.tenant_credentials_secret_arn]
  }

  dynamic "statement" {
    for_each = var.tenant_credentials_kms_key_arn == null ? [] : [var.tenant_credentials_kms_key_arn]
    content {
      sid       = "DecryptTenantCredentialSecretOnlyViaSecretsManager"
      effect    = "Allow"
      actions   = ["kms:Decrypt"]
      resources = [statement.value]
      condition {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = ["secretsmanager.${var.aws_region}.amazonaws.com"]
      }
    }
  }
}

resource "aws_iam_role" "application_execution" {
  name               = "${var.name}-application-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume_role.json
  description        = "ECS agent permissions limited to one ECR repository, log group, and credential secret."
}

resource "aws_iam_role_policy" "application_execution" {
  name   = "${var.name}-application-execution"
  role   = aws_iam_role.application_execution.id
  policy = data.aws_iam_policy_document.task_execution.json
}
