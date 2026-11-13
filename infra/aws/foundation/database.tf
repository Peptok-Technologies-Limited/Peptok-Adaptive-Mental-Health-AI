locals {
  database_identifier = "${var.name}-postgres"
  database_log_group  = "/aws/rds/instance/${local.database_identifier}/postgresql"
}

resource "aws_kms_key" "database" {
  description             = "PAMHA RDS PostgreSQL storage and backup encryption"
  enable_key_rotation     = true
  deletion_window_in_days = 30

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "EnableAccountIAMPolicies"
      Effect    = "Allow"
      Principal = { AWS = "arn:${data.aws_partition.current.partition}:iam::${data.aws_caller_identity.current.account_id}:root" }
      Action    = "kms:*"
      Resource  = "*"
    }]
  })

  tags = {
    Name        = "${var.name}-database"
    DataClass   = "restricted"
    Environment = var.name
  }
}

resource "aws_kms_alias" "database" {
  name          = "alias/${var.name}-database"
  target_key_id = aws_kms_key.database.key_id
}

resource "aws_db_subnet_group" "database" {
  name       = "${var.name}-database"
  subnet_ids = [for subnet in aws_subnet.data : subnet.id]

  tags = {
    Name        = "${var.name}-database"
    DataClass   = "restricted"
    Environment = var.name
  }
}

resource "aws_db_parameter_group" "database" {
  name   = "${var.name}-postgres"
  family = "postgres${split(".", var.database_engine_version)[0]}"

  parameter {
    name         = "rds.force_ssl"
    value        = "1"
    apply_method = "pending-reboot"
  }

  parameter {
    name         = "log_connections"
    value        = "1"
    apply_method = "pending-reboot"
  }

  parameter {
    name         = "log_disconnections"
    value        = "1"
    apply_method = "pending-reboot"
  }

  tags = {
    Name        = "${var.name}-postgres"
    DataClass   = "restricted"
    Environment = var.name
  }
}

resource "aws_cloudwatch_log_group" "database" {
  name              = local.database_log_group
  retention_in_days = var.database_log_retention_days
  kms_key_id        = aws_kms_key.logs.arn

  lifecycle {
    precondition {
      condition     = var.database_log_retention_approved
      error_message = "Database log retention must be explicitly approved before apply."
    }
  }

  tags = {
    Name        = "${var.name}-postgres"
    DataClass   = "restricted"
    Environment = var.name
  }
}

resource "aws_db_instance" "database" {
  identifier                          = local.database_identifier
  engine                              = "postgres"
  engine_version                      = var.database_engine_version
  instance_class                      = var.database_instance_class
  db_name                             = var.database_name
  username                            = var.database_master_username
  manage_master_user_password         = true
  master_user_secret_kms_key_id       = aws_kms_key.database.arn
  iam_database_authentication_enabled = true
  allocated_storage                   = var.database_allocated_storage_gib
  max_allocated_storage               = var.database_max_allocated_storage_gib
  storage_type                        = "gp3"
  storage_encrypted                   = true
  kms_key_id                          = aws_kms_key.database.arn
  db_subnet_group_name                = aws_db_subnet_group.database.name
  vpc_security_group_ids              = [aws_security_group.data.id]
  parameter_group_name                = aws_db_parameter_group.database.name
  publicly_accessible                = false
  multi_az                            = true
  backup_retention_period             = var.database_backup_retention_days
  copy_tags_to_snapshot               = true
  deletion_protection                 = true
  skip_final_snapshot                 = false
  auto_minor_version_upgrade          = true
  apply_immediately                   = false
  enabled_cloudwatch_logs_exports     = ["postgresql"]

  lifecycle {
    prevent_destroy = true

    precondition {
      condition     = var.database_backup_retention_approved
      error_message = "Database backup retention must be explicitly approved before apply."
    }
    precondition {
      condition     = var.database_log_retention_approved
      error_message = "Database log retention must be explicitly approved before apply."
    }
  }

  depends_on = [aws_cloudwatch_log_group.database]

  tags = {
    Name        = local.database_identifier
    DataClass   = "restricted"
    Environment = var.name
  }
}
