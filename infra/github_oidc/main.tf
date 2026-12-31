# Conta produtora: OIDC GitHub Actions -> AWS, a role que cria os pipelines (infra/pipeline) e a CMK do state.
# Aplicada À MÃO, uma vez (o deploy não a gerencia, para não poder alterar as próprias permissões).
terraform {
  required_version = ">= 1.11"
  required_providers {
    aws      = { source = "hashicorp/aws", version = "~> 5.60" }
    external = { source = "hashicorp/external", version = "~> 2.3" }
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
  default     = ""
  description = "Bucket do state, já existente. Vazio = buckets.state do config.yaml ou o nome padrão"
}

locals {
  cfg       = yamldecode(file("${path.module}/../../config.yaml"))
  project   = local.cfg.project
  region    = local.cfg.region
  account   = data.aws_caller_identity.current.account_id
  partition = data.aws_partition.current.partition
  arn       = "arn:${local.partition}"
  # mesmas keys do deploy.yml: o pipeline e a role de sincronização (governança)
  state_keys = ["${local.project}/pipeline.tfstate", "${local.project}/governance.tfstate"]
  # nomes dos buckets: mesmo cálculo de scripts/buckets.py
  bucket_config    = { for use in ["state", "artifacts", "data"] : use => try(trimspace(local.cfg.buckets[use]), "") }
  state_bucket     = coalesce(var.state_bucket, local.bucket_config.state, "${substr(local.project, 0, 20)}-state-${local.account}-${local.region}")
  artifacts_bucket = coalesce(local.bucket_config.artifacts, "${substr(local.project, 0, 20)}-artifacts-${local.account}-${local.region}")
  data_bucket      = coalesce(local.bucket_config.data, "${local.project}-data-${local.account}-${local.region}")
  subject          = var.github_subject_prefix != "" ? var.github_subject_prefix : "repo:${var.github_repository}"

  # O provedor OIDC é um só por conta. Se já existe e é de outro projeto, usa o existente; se não existe ou foi criado
  # por este projeto (tag project), este código o cria e continua gerenciando.
  oidc_url        = "token.actions.githubusercontent.com"
  oidc_existing   = data.external.oidc.result.exists == "true"
  create_provider = !local.oidc_existing || data.external.oidc.result.managed == "true"
  provider_arn    = local.create_provider ? aws_iam_openid_connect_provider.github[0].arn : data.external.oidc.result.arn

  # role -> environment do GitHub que pode assumi-la
  environments = {
    infra = "infra-prod"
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

# Consulta a conta (precisa de Python com boto3 e da mesma credencial do Terraform)
data "external" "oidc" {
  program = ["python", "${path.module}/../../scripts/oidc_provider.py"]
  query = {
    project = local.project
    url     = local.oidc_url
  }
}

resource "aws_iam_openid_connect_provider" "github" {
  count           = local.create_provider ? 1 : 0
  url             = "https://${local.oidc_url}"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1"] # a AWS valida o certificado do GitHub por conta própria
}

# ---------- CMK do state ----------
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
  description             = "CMK do state de ${local.project}"
  enable_key_rotation     = true
  deletion_window_in_days = 30
  policy                  = data.aws_iam_policy_document.key.json
}

resource "aws_kms_alias" "this" {
  name          = "alias/${local.project}"
  target_key_id = aws_kms_key.this.key_id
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


# ---------- infra: aplica infra/pipeline (CodePipeline, CodeBuild, roles e bucket de artefatos) ----------
# Só permissões (Allow), sempre limitadas aos recursos com o prefixo do projeto. Não acessa Glue, DataZone nem dados.
data "aws_iam_policy_document" "infra" {
  #checkov:skip=CKV_AWS_109:IAM limitado às roles do projeto (role/<project>-*)
  #checkov:skip=CKV_AWS_111:ações de escrita limitadas aos recursos do projeto; kms:CreateKey e codestar-connections:CreateConnection não aceitam ARN
  #checkov:skip=CKV_AWS_356:kms:CreateKey e kms:ListAliases não aceitam ARN de recurso
  statement {
    sid       = "StateList"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = ["${local.arn}:s3:::${local.state_bucket}"]
  }
  # o deploy cria o bucket do state se ele não existir (sem permissão de apagar)
  statement {
    sid       = "StateBucketCreate"
    actions   = ["s3:CreateBucket", "s3:PutBucketPublicAccessBlock", "s3:PutEncryptionConfiguration", "s3:PutBucketVersioning"]
    resources = ["${local.arn}:s3:::${local.state_bucket}"]
  }
  statement {
    sid       = "StateObject"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = [for k in local.state_keys : "${local.arn}:s3:::${local.state_bucket}/${k}"]
  }
  statement {
    sid       = "StateLock"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = [for k in local.state_keys : "${local.arn}:s3:::${local.state_bucket}/${k}.tflock"]
  }
  statement {
    sid       = "StateKey"
    actions   = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [aws_kms_key.this.arn]
  }

  statement {
    sid = "ProjectRoles"
    actions = [
      "iam:CreateRole", "iam:DeleteRole", "iam:GetRole", "iam:TagRole", "iam:UntagRole", "iam:ListRoleTags",
      "iam:UpdateAssumeRolePolicy", "iam:UpdateRole", "iam:PutRolePolicy", "iam:GetRolePolicy",
      "iam:DeleteRolePolicy", "iam:ListRolePolicies", "iam:ListAttachedRolePolicies", "iam:ListInstanceProfilesForRole",
    ]
    resources = ["${local.arn}:iam::${local.account}:role/${local.project}-*"]
  }
  statement {
    sid       = "PassProjectRoles"
    actions   = ["iam:PassRole"]
    resources = ["${local.arn}:iam::${local.account}:role/${local.project}-*"]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["codebuild.amazonaws.com", "codepipeline.amazonaws.com", "datazone.amazonaws.com"]
    }
  }

  statement {
    sid = "Pipelines"
    actions = [
      "codepipeline:CreatePipeline", "codepipeline:GetPipeline", "codepipeline:UpdatePipeline", "codepipeline:DeletePipeline",
      "codepipeline:ListTagsForResource", "codepipeline:TagResource", "codepipeline:UntagResource",
    ]
    resources = ["${local.arn}:codepipeline:${local.region}:${local.account}:${local.project}-*"]
  }
  statement {
    sid = "BuildProjects"
    actions = [
      "codebuild:CreateProject", "codebuild:BatchGetProjects", "codebuild:UpdateProject", "codebuild:DeleteProject",
    ]
    resources = ["${local.arn}:codebuild:${local.region}:${local.account}:project/${local.project}-*"]
  }
  statement {
    sid = "GitHubConnection"
    actions = [
      "codestar-connections:CreateConnection", "codestar-connections:GetConnection", "codestar-connections:DeleteConnection",
      "codestar-connections:ListTagsForResource", "codestar-connections:TagResource", "codestar-connections:UntagResource",
      "codestar-connections:PassConnection",
      "codeconnections:CreateConnection", "codeconnections:GetConnection", "codeconnections:DeleteConnection",
      "codeconnections:ListTagsForResource", "codeconnections:TagResource", "codeconnections:UntagResource",
      "codeconnections:PassConnection",
    ]
    resources = [
      "${local.arn}:codestar-connections:${local.region}:${local.account}:*",
      "${local.arn}:codeconnections:${local.region}:${local.account}:*",
    ]
  }

  # Provisionamento do catálogo (scripts/provisionar_catalogo.py): domínio, projeto, ambiente e data sources.
  # O IAM não oferece ARN por recurso para estas ações no momento da criação.
  statement {
    sid = "DataZoneCatalog"
    actions = [
      "datazone:CreateDomain", "datazone:GetDomain", "datazone:ListDomains", "datazone:TagResource",
      "datazone:ListEnvironmentBlueprints", "datazone:GetEnvironmentBlueprint",
      "datazone:GetEnvironmentBlueprintConfiguration", "datazone:PutEnvironmentBlueprintConfiguration",
      "datazone:CreateProject", "datazone:GetProject", "datazone:ListProjects",
      "datazone:CreateEnvironmentProfile", "datazone:GetEnvironmentProfile", "datazone:ListEnvironmentProfiles",
      "datazone:CreateEnvironment", "datazone:GetEnvironment", "datazone:ListEnvironments",
      "datazone:CreateDataSource", "datazone:GetDataSource", "datazone:ListDataSources",
      "datazone:CreateUserProfile", "datazone:GetUserProfile", "datazone:CreateProjectMembership",
      "datazone:ListProjectMemberships", "datazone:AddEntityOwner", "datazone:CreateDomainUnit",
      "datazone:ListDomainUnitsForParent", "datazone:GetDomainUnit",
    ]
    resources = ["*"]
  }

  # DATAZONE_DONOS: o DataZone confere no IAM, em nome do deploy, quem vai virar dono do projeto.
  statement {
    sid       = "ProjectOwnersLookup"
    actions   = ["iam:GetUser", "iam:GetRole"]
    resources = ["${local.arn}:iam::${local.account}:user/*", "${local.arn}:iam::${local.account}:role/*"]
  }

  statement {
    sid       = "CatalogRolePolicies"
    actions   = ["iam:AttachRolePolicy", "iam:DetachRolePolicy"]
    resources = ["${local.arn}:iam::${local.account}:role/${local.project}-*"]
    condition {
      test     = "ArnEquals"
      variable = "iam:PolicyARN"
      values = [
        "${local.arn}:iam::aws:policy/service-role/AmazonDataZoneDomainExecutionRolePolicy",
        "${local.arn}:iam::aws:policy/AmazonDataZoneRedshiftGlueProvisioningPolicy",
        "${local.arn}:iam::aws:policy/service-role/AmazonDataZoneGlueManageAccessRolePolicy",
      ]
    }
  }

  statement {
    sid       = "LakeFormationAdmins"
    actions   = ["lakeformation:GetDataLakeSettings", "lakeformation:PutDataLakeSettings"]
    resources = ["*"]
  }

  statement {
    sid = "CatalogBucket"
    actions = [
      "s3:CreateBucket", "s3:HeadBucket", "s3:ListBucket", "s3:GetBucketLocation", "s3:PutBucketPublicAccessBlock",
      "s3:PutEncryptionConfiguration", "s3:PutBucketVersioning", "s3:GetBucketVersioning",
    ]
    resources = ["${local.arn}:s3:::${local.data_bucket}"]
  }

  statement {
    sid       = "CatalogParameters"
    actions   = ["ssm:PutParameter", "ssm:GetParameter", "ssm:GetParameters", "ssm:DeleteParameter", "ssm:AddTagsToResource", "ssm:ListTagsForResource"]
    resources = ["${local.arn}:ssm:${local.region}:${local.account}:parameter/${local.project}/*"]
  }

  statement {
    sid       = "DescribeParameters"
    actions   = ["ssm:DescribeParameters"]
    resources = ["*"]
  }

  statement {
    sid       = "ArtifactBuckets"
    actions   = ["s3:*"]
    resources = ["${local.arn}:s3:::${local.artifacts_bucket}", "${local.arn}:s3:::${local.artifacts_bucket}/*"]
  }

  statement {
    sid       = "KeyCreate"
    actions   = ["kms:CreateKey", "kms:ListAliases"]
    resources = ["*"]
  }
  statement {
    sid = "PipelineKey"
    actions = [
      "kms:DescribeKey", "kms:GetKeyPolicy", "kms:PutKeyPolicy", "kms:GetKeyRotationStatus", "kms:EnableKeyRotation",
      "kms:DisableKeyRotation", "kms:ListResourceTags", "kms:TagResource", "kms:UntagResource", "kms:ScheduleKeyDeletion",
      "kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey",
    ]
    resources = ["${local.arn}:kms:${local.region}:${local.account}:key/*"]
  }
  statement {
    sid       = "PipelineKeyAlias"
    actions   = ["kms:CreateAlias", "kms:DeleteAlias", "kms:UpdateAlias"]
    resources = ["${local.arn}:kms:${local.region}:${local.account}:alias/${local.project}-*", "${local.arn}:kms:${local.region}:${local.account}:key/*"]
  }
}

resource "aws_iam_role_policy" "infra" {
  name   = "deploy-pipeline"
  role   = aws_iam_role.this["infra"].id
  policy = data.aws_iam_policy_document.infra.json
}

output "infra_role_arn" {
  description = "config.yaml: github_oidc.infra_role_arn (role que o deploy assume)"
  value       = aws_iam_role.this["infra"].arn
}

output "kms_key_arn" {
  description = "config.yaml: github_oidc.kms_key_arn (chave que criptografa o state)"
  value       = aws_kms_key.this.arn
}

output "oidc_provider_arn" {
  description = "Provedor OIDC usado (criado aqui ou já existente)"
  value       = local.provider_arn
}

output "config_yaml" {
  description = "Trecho para colar no config.yaml: terraform output -raw config_yaml"
  value       = <<-EOT
    github_oidc:
      infra_role_arn: "${aws_iam_role.this["infra"].arn}"
      kms_key_arn: "${aws_kms_key.this.arn}"
  EOT
}
