variable "region" {
  type    = string
  default = "ap-south-1"
  validation {
    condition     = can(regex("^[a-z]{2}-[a-z]+-[1-9]$", var.region))
    error_message = "Use a commercial AWS region."
  }
}

variable "subnet_id" {
  type        = string
  description = "Existing private subnet with outbound HTTPS to SSM, S3, Amazon Linux and PyPI."
  validation {
    condition     = can(regex("^subnet-[0-9a-f]+$", var.subnet_id))
    error_message = "Provide a private subnet ID."
  }
}

variable "github_repository" {
  type    = string
  default = "iam-shivam/Edge-Desk"
  validation {
    condition     = can(regex("^[A-Za-z0-9-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "Use an exact owner/repository."
  }
}

data "aws_subnet" "private" {
  id = var.subnet_id
}

data "aws_iam_openid_connect_provider" "github" {
  url = "https://token.actions.githubusercontent.com"
}

data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

resource "aws_s3_bucket" "releases" {
  bucket_prefix = "edge-paper-releases-"
  force_destroy = false
}

resource "aws_s3_bucket_public_access_block" "private" {
  bucket                  = aws_s3_bucket.releases.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "history" {
  bucket = aws_s3_bucket.releases.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "encrypted" {
  bucket = aws_s3_bucket.releases.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_policy" "tls" {
  bucket = aws_s3_bucket.releases.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Deny", Principal = "*", Action = "s3:*"
      Resource  = [aws_s3_bucket.releases.arn, "${aws_s3_bucket.releases.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}

resource "aws_security_group" "stage" {
  name_prefix = "edge-paper-"
  vpc_id      = data.aws_subnet.private.vpc_id
  description = "No incoming connections. Use SSM Run Command."
}

resource "aws_vpc_security_group_egress_rule" "https" {
  security_group_id = aws_security_group.stage.id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_iam_role" "host" {
  name_prefix = "edge-paper-host-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action = "sts:AssumeRole", Effect = "Allow", Principal = { Service = "ec2.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "host" {
  role = aws_iam_role.host.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["ssm:UpdateInstanceInformation", "ssmmessages:CreateControlChannel",
      "ssmmessages:CreateDataChannel", "ssmmessages:OpenControlChannel", "ssmmessages:OpenDataChannel"], Resource = "*" },
      { Effect = "Allow", Action = ["s3:GetObject"], Resource = "${aws_s3_bucket.releases.arn}/packages/*.zip" }
    ]
  })
}

resource "aws_iam_instance_profile" "host" {
  name_prefix = "edge-paper-"
  role        = aws_iam_role.host.name
}

locals {
  bootstrap = templatefile("${path.module}/bootstrap.sh.tftpl", {
    manager = base64gzip(file("${path.module}/../../deploy/release.py"))
    wrapper = base64gzip(file("${path.module}/../../deploy/host.sh"))
    unit    = base64encode(file("${path.module}/../../deploy/edgedesk.service"))
    bucket  = aws_s3_bucket.releases.id
    region  = var.region
  })
}

resource "aws_instance" "stage" {
  ami                         = nonsensitive(data.aws_ssm_parameter.al2023.value)
  instance_type               = "t3.small"
  subnet_id                   = var.subnet_id
  associate_public_ip_address = false
  vpc_security_group_ids      = [aws_security_group.stage.id]
  iam_instance_profile        = aws_iam_instance_profile.host.name
  user_data                   = local.bootstrap
  user_data_replace_on_change = true
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  root_block_device {
    encrypted   = true
    volume_type = "gp3"
    volume_size = 20
  }
  tags       = { Name = "edge-paper-staging" }
  depends_on = [aws_iam_role_policy.host, aws_vpc_security_group_egress_rule.https]
  lifecycle {
    precondition {
      condition     = !data.aws_subnet.private.map_public_ip_on_launch && length(local.bootstrap) <= 16384
      error_message = "Use a subnet without auto-assigned public IPs and keep user data within the EC2 limit."
    }
    # A refreshed base AMI must not silently replace a staging book.
    ignore_changes = [ami]
  }
}

resource "aws_ssm_document" "release" {
  name            = "EdgeDesk-${aws_instance.stage.id}"
  document_type   = "Command"
  document_format = "JSON"
  content = jsonencode({
    schemaVersion = "2.2"
    description   = "Run the fixed Edge Desk release manager on staging"
    parameters = {
      Action   = { type = "String", allowedValues = ["deploy", "rollback", "status"], interpolationType = "ENV_VAR" }
      Expected = { type = "String", allowedPattern = "^(empty|[a-f0-9]{32})$", interpolationType = "ENV_VAR" }
      Digest   = { type = "String", allowedPattern = "^(none|[a-f0-9]{64})$", interpolationType = "ENV_VAR" }
      Commit   = { type = "String", allowedPattern = "^(none|[a-f0-9]{40})$", interpolationType = "ENV_VAR" }
    }
    mainSteps = [{
      action = "aws:runShellScript", name = "release"
      inputs = { timeoutSeconds = "1500", runCommand = ["exec /opt/edge-manager/host.sh"] }
    }]
  })
}

resource "aws_iam_role" "publisher" {
  name_prefix = "edge-paper-publisher-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow", Action = "sts:AssumeRoleWithWebIdentity"
      Principal = { Federated = data.aws_iam_openid_connect_provider.github.arn }
      Condition = { StringEquals = {
        "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
        "token.actions.githubusercontent.com:sub" = "repo:${var.github_repository}:environment:paper-staging"
      } }
    }]
  })
}

resource "aws_iam_role_policy" "publisher" {
  role = aws_iam_role.publisher.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "s3:PutObject", Resource = "${aws_s3_bucket.releases.arn}/packages/*.zip" },
      { Effect = "Allow", Action = "ssm:SendCommand", Resource = [aws_instance.stage.arn, aws_ssm_document.release.arn] },
      { Effect = "Allow", Action = "ssm:GetCommandInvocation", Resource = "*" }
    ]
  })
}

output "staging_variables" {
  description = "Non-secret settings for the approved paper-staging GitHub environment"
  value = {
    EDGE_AWS_REGION   = var.region
    EDGE_AWS_ROLE     = aws_iam_role.publisher.arn
    EDGE_AWS_BUCKET   = aws_s3_bucket.releases.id
    EDGE_AWS_INSTANCE = aws_instance.stage.id
    EDGE_AWS_DOCUMENT = aws_ssm_document.release.name
  }
}
