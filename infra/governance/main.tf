# Conta de Governança (DataZone): role que os pipelines de publicação da produtora assumem para gravar metadados.
# Aplicada pelo workflow deploy, na mesma conta do pipeline (outra conta não é suportada pelo deploy).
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
  # Mesmo nome usado em infra/pipeline: a role do CodeBuild que publica
  producer_roles = ["arn:${local.partition}:iam::${var.producer_account_id}:role/${local.cfg.project}-codebuild-publish"]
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
  description = "Conta AWS produtora"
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
    # Só a role de publicação do CodeBuild, não a conta inteira
    condition {
      test     = "ArnEquals"
      variable = "aws:PrincipalArn"
      values   = local.producer_roles
    }
  }
}

resource "aws_iam_role" "sync" {
  name                 = "${local.cfg.project}-datazone-sync"
  assume_role_policy   = data.aws_iam_policy_document.trust.json
  max_session_duration = 3600
}

# O IAM não oferece ARN de data source (nem de domínio) para estas ações: Resource precisa ser "*".
# O limite vem de a role ser membro apenas dos projetos donos dos data sources no DataZone.
data "aws_iam_policy_document" "sync" {
  statement {
    sid       = "DataSourceRun"
    actions   = ["datazone:StartDataSourceRun", "datazone:GetDataSourceRun"]
    resources = ["*"]
  }
  # metadados dos arquivos tables/*.yaml gravados no asset e republicados
  statement {
    sid = "AssetMetadata"
    actions = [
      "datazone:ListProjects", "datazone:ListDataSources", "datazone:GetDataSource",
      "datazone:Search", "datazone:GetAsset", "datazone:CreateAssetRevision",
      "datazone:CreateListingChangeSet", "datazone:GetListing",
      "datazone:ListAssetFilters", "datazone:GetAssetFilter",
      "datazone:CreateAssetFilter", "datazone:UpdateAssetFilter",
    ]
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
