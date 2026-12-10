# Conta produtora: OIDC GitHub Actions -> AWS, roles do pipeline e a CMK do state/catálogo.
# Aplicada À MÃO, uma vez (o pipeline não a gerencia, para não poder alterar as próprias permissões).
terraform {
  required_version = ">= 1.11"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.60" }
  }
  backend "s3" {}
}

variable "github_repository" {
  type        = string
  description = "dono/repositorio autorizado a assumir as roles"
  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "Use o formato dono/repositorio (sem curingas)."
  }
}

variable "github_subject_prefix" {
  type        = string
  default     = ""
  description = "Início do `sub` do token quando o repositório usa subject imutável (com IDs). Vazio = repo:<dono>/<repositorio>"
  validation {
    condition     = var.github_subject_prefix == "" || can(regex("^repo:[A-Za-z0-9_.-]+@[0-9]+/[A-Za-z0-9_.-]+@[0-9]+$", var.github_subject_prefix))
    error_message = "Use repo:<dono>@<id>/<repositorio>@<id> (sem curingas)."
  }
}

variable "state_bucket" {
  type        = string
  description = "Bucket do state do Terraform, já existente (o mesmo de TFSTATE_BUCKET)"
}

variable "datazone_sync_role_arn" {
  type        = string
  description = "ARN da role de sync na conta de governança (output sync_role_arn de infra/governance)"
}

variable "create_oidc_provider" {
  type        = bool
  default     = true
  description = "false se a conta já tem o provedor token.actions.githubusercontent.com"
}

variable "encrypt_glue_catalog" {
  type        = bool
  default     = false
  description = "Criptografa o Data Catalog com a CMK. Vale para a CONTA inteira na região: confirme antes."
}

locals {
  cfg       = yamldecode(file("${path.module}/../../config.yaml"))
  project   = local.cfg.project
  region    = local.cfg.region
  account   = data.aws_caller_identity.current.account_id
  partition = data.aws_partition.current.partition
  arn       = "arn:${local.partition}"
  here      = "${local.region}:${local.account}"
  glue_db   = local.cfg.glue.database
  state_key = "${local.project}/producer.tfstate" # mesma key do deploy.yml
  subject   = var.github_subject_prefix != "" ? var.github_subject_prefix : "repo:${var.github_repository}"

  provider_arn = var.create_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : "${local.arn}:iam::${local.account}:oidc-provider/token.actions.githubusercontent.com"

  # role -> environment do GitHub que pode assumi-la
  environments = {
    producer = "producer-prod"
    sync     = "datazone-sync"
  }
}

provider "aws" {
  region = local.region
  default_tags {
    tags = merge(local.cfg.tags, { project = local.project, managed-by = "terraform", layer = "ci" })
  }
}

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

resource "aws_iam_openid_connect_provider" "github" {
  count           = var.create_oidc_provider ? 1 : 0
  url             = "https://token.actions.githubusercontent.com"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1"] # a AWS valida o certificado do GitHub por conta própria
}

# ---------- CMK do state e do catálogo ----------
data "aws_iam_policy_document" "key" {
  #checkov:skip=CKV_AWS_109:política de chave KMS, Resource "*" é a própria chave
  #checkov:skip=CKV_AWS_111:política de chave KMS, Resource "*" é a própria chave
  #checkov:skip=CKV_AWS_356:política de chave KMS, Resource "*" é a própria chave
  statement {
    sid       = "AdminAccount"
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["${local.arn}:iam::${local.account}:root"]
    }
  }
}

resource "aws_kms_key" "this" {
  description             = "CMK do state e do Data Catalog de ${local.project}"
  enable_key_rotation     = true
  deletion_window_in_days = 30
  policy                  = data.aws_iam_policy_document.key.json
}

resource "aws_kms_alias" "this" {
  name          = "alias/${local.project}"
  target_key_id = aws_kms_key.this.key_id
}

resource "aws_glue_data_catalog_encryption_settings" "this" {
  count = var.encrypt_glue_catalog ? 1 : 0
  data_catalog_encryption_settings {
    encryption_at_rest {
      catalog_encryption_mode = "SSE-KMS"
      sse_aws_kms_key_id      = aws_kms_key.this.arn
    }
    connection_password_encryption {
      return_connection_password_encrypted = true
      aws_kms_key_id                       = aws_kms_key.this.arn
    }
  }
}

# ---------- Quem pode assumir: só este repositório, cada role no seu environment ----------
data "aws_iam_policy_document" "trust" {
  for_each = local.environments

  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.provider_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["${local.subject}:environment:${each.value}"]
    }
  }
}

# Prefixo "gha-" como no padrão: separa as roles do CI das roles da aplicação
resource "aws_iam_role" "this" {
  for_each             = local.environments
  name                 = "gha-${local.project}-${each.key}"
  assume_role_policy   = data.aws_iam_policy_document.trust[each.key].json
  max_session_duration = 3600
}

# ---------- apply: state próprio, CMK e o database do Glue. Nenhum acesso à governança ----------
data "aws_iam_policy_document" "producer" {
  statement {
    sid       = "StateList"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = ["${local.arn}:s3:::${var.state_bucket}"]
  }
  statement {
    sid       = "StateObject"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${local.arn}:s3:::${var.state_bucket}/${local.state_key}"]
  }
  statement {
    sid       = "StateLock"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${local.arn}:s3:::${var.state_bucket}/${local.state_key}.tflock"]
  }
  statement {
    sid       = "ProjectKey"
    actions   = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [aws_kms_key.this.arn]
  }
  statement {
    sid = "GlueCatalog"
    actions = [
      "glue:GetDatabase", "glue:CreateDatabase", "glue:UpdateDatabase", "glue:DeleteDatabase",
      "glue:GetTable", "glue:GetTables", "glue:CreateTable", "glue:UpdateTable", "glue:DeleteTable",
      "glue:GetPartitionIndexes", "glue:GetTags", "glue:TagResource", "glue:UntagResource",
    ]
    resources = [
      "${local.arn}:glue:${local.here}:catalog",
      "${local.arn}:glue:${local.here}:database/${local.glue_db}",
      "${local.arn}:glue:${local.here}:table/${local.glue_db}/*",
      "${local.arn}:glue:${local.here}:userDefinedFunction/${local.glue_db}/*", # exigido por DeleteDatabase
    ]
  }
}

# ---------- sync: a única coisa que faz é assumir a role da governança ----------
data "aws_iam_policy_document" "sync" {
  statement {
    sid       = "AssumeDataZoneSync"
    actions   = ["sts:AssumeRole"]
    resources = [var.datazone_sync_role_arn]
  }
}

resource "aws_iam_role_policy" "producer" {
  name   = "deploy"
  role   = aws_iam_role.this["producer"].id
  policy = data.aws_iam_policy_document.producer.json
}

resource "aws_iam_role_policy" "sync" {
  name   = "assume-datazone-sync"
  role   = aws_iam_role.this["sync"].id
  policy = data.aws_iam_policy_document.sync.json
}

output "producer_role_arn" {
  description = "Secret PRODUCER_DEPLOY_ROLE_ARN (environment producer-prod)"
  value       = aws_iam_role.this["producer"].arn
}

output "sync_role_arn" {
  description = "Secret PRODUCER_SYNC_ROLE_ARN (environment datazone-sync)"
  value       = aws_iam_role.this["sync"].arn
}

output "kms_key_arn" {
  description = "Secret TFSTATE_KMS_KEY_ARN"
  value       = aws_kms_key.this.arn
}
