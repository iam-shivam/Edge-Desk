mock_provider "aws" {
  mock_data "aws_subnet" {
    defaults = {
      map_public_ip_on_launch = false
      vpc_id                  = "vpc-0123456789abcdef0"
    }
  }
  mock_data "aws_ssm_parameter" {
    defaults = { value = "ami-0123456789abcdef0" }
  }
  mock_data "aws_iam_openid_connect_provider" {
    defaults = { arn = "arn:aws:iam::123456789012:oidc-provider/token.actions.githubusercontent.com" }
  }
}

variables {
  subnet_id = "subnet-0123456789abcdef0"
}

run "private_staging" {
  command = plan
  assert {
    condition     = !aws_instance.stage.associate_public_ip_address && aws_instance.stage.metadata_options[0].http_tokens == "required" && aws_instance.stage.root_block_device[0].encrypted
    error_message = "Require private networking, IMDSv2 and disk encryption."
  }
  assert {
    condition     = aws_s3_bucket_public_access_block.private.block_public_policy && !aws_s3_bucket.releases.force_destroy
    error_message = "Protect release objects from public access and accidental removal."
  }
  assert {
    condition     = jsondecode(aws_iam_role.publisher.assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == "repo:iam-shivam/Edge-Desk:environment:paper-staging"
    error_message = "Deployment credentials must bind to the protected environment."
  }
  assert {
    condition     = jsondecode(aws_ssm_document.release.content).mainSteps[0].inputs.runCommand[0] == "exec /opt/edge-manager/host.sh"
    error_message = "Never accept an arbitrary remote command."
  }
}

run "reject_public_subnet" {
  command = plan
  override_data {
    target = data.aws_subnet.private
    values = { map_public_ip_on_launch = true }
  }
  expect_failures = [aws_instance.stage]
}
