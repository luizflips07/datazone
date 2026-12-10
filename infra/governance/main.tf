# Conta de Governança (DataZone): role que o pipeline da produtora assume para disparar o sync.
# Aplicada À MÃO, uma vez, com credencial da conta de governança.
terraform {
  required_version = ">= 1.11"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.60" }
  }
  backend "s3" {}
}

locals {
  cfg       = yamldecode(file("${path.module}/../../config.yaml"))
  partition = data.aws_partition.current.partition
  # Mesmo nome usado em infra/github_oidc
  producer_sync_role = "arn:${local.partition}:iam::${var.producer_account_id}:role/gha-${local.cfg.project}-sync"
}

provider "aws" {
  region = local.cfg.region
  default_tags {
    tags = merge(local.cfg.tags, { project = local.cfg.project, managed-by = "terraform", layer = "governance" })
  }
}

data "aws_partition" "current" {}

variable "producer_account_id" {
  type        = string
  description = "Conta AWS produtora (Paraguai)"
  validation {
    condition     = can(regex("^[0-9]{12}$", var.producer_account_id))
    error_message = "Use os 12 dígitos da conta."
  }
}

data "aws_iam_policy_document" "trust" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]
    principals {
      type        = "AWS"
      identifiers = ["arn:${local.partition}:iam::${var.producer_account_id}:root"]
    }
    # Só a role de sync do pipeline, não a conta inteira
    condition {
      test     = "ArnEquals"
      variable = "aws:PrincipalArn"
      values   = [local.producer_sync_role]
    }
  }
}

resource "aws_iam_role" "sync" {
  name                 = "${local.cfg.project}-datazone-sync"
  assume_role_policy   = data.aws_iam_policy_document.trust.json
  max_session_duration = 3600
}

# O IAM não oferece ARN de data source (nem de domínio) para estas duas ações: Resource precisa ser "*".
# O limite a UM data source vem de: (1) a role ser membro apenas do projeto dono dele no DataZone;
# (2) os IDs fixos nos secrets do environment do GitHub.
data "aws_iam_policy_document" "sync" {
  statement {
    sid       = "DataSourceRunOnly"
    actions   = ["datazone:StartDataSourceRun", "datazone:GetDataSourceRun"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "sync" {
  name   = "datazone-sync"
  role   = aws_iam_role.sync.id
  policy = data.aws_iam_policy_document.sync.json
}

output "sync_role_arn" {
  description = "Secret DATAZONE_SYNC_ROLE_ARN. Adicione esta role ao projeto do DataZone dono do data source."
  value       = aws_iam_role.sync.arn
}
