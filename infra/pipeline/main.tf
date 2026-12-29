# CodePipeline + CodeBuild que PUBLICAM metadados no DataZone. Este código só cria os recursos:
# UM pipeline para todos os repositórios de cadastrados/ e um projeto CodeBuild por arquivo. Quem publica é o
# pipeline, disparado por push em tables/*.yaml de qualquer repositório cadastrado. Nada aqui cria database ou tabela.
#
# Aplicado pelo workflow deploy (GitHub Actions, com aprovação) ou à mão.
terraform {
  required_version = ">= 1.11"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.60" }
  }
  backend "s3" {}
}

locals {
  cfg     = yamldecode(file("${path.module}/../../config.yaml"))
  project = local.cfg.project
  region  = local.cfg.region
  account = data.aws_caller_identity.current.account_id
  arn     = "arn:${data.aws_partition.current.partition}"
  logs    = "/aws/codebuild/${local.project}"

  # DataZone existente: datazone.domain_id preenchido no config.yaml. Senão, os IDs vêm do SSM,
  # gravados por scripts/provisionar_catalogo.py (rodado pelo deploy antes deste Terraform)
  domain_id_config    = try(trimspace(local.cfg.datazone.domain_id), "")
  datazone_existente  = local.domain_id_config != ""
  datazone_domain_id  = local.datazone_existente ? local.domain_id_config : data.aws_ssm_parameter.domain_id[0].value
  datazone_project_id = local.datazone_existente ? try(trimspace(local.cfg.datazone.project_id), "") : data.aws_ssm_parameter.project_id[0].value
  # role criada por infra/governance, na mesma conta
  datazone_sync_role_arn = "${local.arn}:iam::${local.account}:role/${local.project}-datazone-sync"

  connection_arn = var.connection_arn != "" ? var.connection_arn : aws_codestarconnections_connection.github[0].arn

  # cadastrados/<nome>.yaml -> uma origem. O nome do arquivo é o nome da origem.
  cadastrados_dir = "${path.module}/../../cadastrados"
  arquivos = {
    for f in fileset(local.cadastrados_dir, "*.yaml") :
    trimsuffix(f, ".yaml") => yamldecode(file("${local.cadastrados_dir}/${f}"))
  }
  origens = {
    for name, o in local.arquivos : name => {
      repositorio         = tostring(o.repositorio)
      branch              = tostring(try(o.branch, "main"))
      glue_database       = tostring(o.glue_database)
      glue_database_visao = tostring(try(o.glue_database_visao, ""))
      glue_regiao         = tostring(try(o.glue_regiao, local.region))
      tabela_prefixo      = tostring(try(o.tabela_prefixo, ""))
      datazone_project    = tostring(try(o.datazone_project, ""))
      # arquivo com datazone_project/ID fixa o projeto; senão vale o projeto criado pelo provisionamento
      datazone_project_id     = tostring(try(o.datazone_project_id, try(o.datazone_project, "") != "" ? "" : local.datazone_project_id))
      datazone_data_source_id = tostring(try(o.datazone_data_source_id, ""))
      owner                   = tostring(try(o.owner, ""))
      domain                  = tostring(try(o.domain, ""))
      classification          = tostring(try(o.classification, ""))
    }
  }

  # data source de cada origem, gravado no SSM pelo provisionamento (arquivo com datazone_data_source_id tem prioridade)
  data_sources = { for name, o in local.origens : name => o.datazone_data_source_id != "" ? o.datazone_data_source_id : (o.datazone_project != "" || local.datazone_existente ? "" : data.aws_ssm_parameter.data_source[name].value) }

  # variáveis de ambiente de cada projeto CodeBuild
  projects = {
    for name, o in local.origens : "source-${name}" => merge(
      o.glue_database_visao == "" ? {} : { GLUE_DATABASE_VISAO = o.glue_database_visao },
      {
        ORIGEM_NOME             = name
        ARTIFACT_ORIGEM         = "source_${replace(name, "-", "_")}" # pasta CODEBUILD_SRC_DIR_<artefato> do repositório
        GLUE_DATABASE           = o.glue_database
        GLUE_REGIAO             = o.glue_regiao
        TABELA_PREFIXO          = o.tabela_prefixo
        PADRAO_OWNER            = o.owner
        PADRAO_DOMAIN           = o.domain
        PADRAO_CLASSIFICATION   = o.classification
        DATAZONE_DOMAIN_ID      = local.datazone_domain_id
        DATAZONE_PROJECT        = o.datazone_project
        DATAZONE_PROJECT_ID     = o.datazone_project_id
        DATAZONE_DATA_SOURCE_ID = local.data_sources[name]
        DATAZONE_SYNC_ROLE_ARN  = local.datazone_sync_role_arn
      }
    )
  }

  # erros nos arquivos de cadastrados/ (a validação completa roda antes, em scripts/validar_cadastrados.py)
  origens_invalidas = flatten([
    for name, o in local.origens : concat(
      can(regex("^[a-z0-9-]{1,30}$", name)) ? [] : ["${name}.yaml: o nome do arquivo (origem) tem até 30 caracteres: minúsculas, números e hífen"],
      can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", o.repositorio)) ? [] : ["${name}.yaml: repositorio deve estar no formato dono/repositorio"],
      o.classification == "" || contains(["public", "internal", "confidential", "restricted"], o.classification) ? [] : ["${name}.yaml: classification inválida"],
    )
  ])

  # tabelas Glue que o CodeBuild de publicação precisa ler
  glue_read = distinct(flatten([
    for o in values(local.origens) : [
      for suffix in flatten(["catalog", [for db in compact([o.glue_database, o.glue_database_visao]) : ["database/${db}", "table/${db}/*"]]]) :
      "${local.arn}:glue:${o.glue_regiao}:${local.account}:${suffix}"
    ]
  ]))
}

provider "aws" {
  region = local.region
  default_tags {
    tags = merge(local.cfg.tags, { project = local.project, managed-by = "terraform", layer = "pipeline" })
  }
}

data "aws_caller_identity" "current" {}

# IDs criados pelo provisionamento do catálogo (scripts/provisionar_catalogo.py)
data "aws_ssm_parameter" "domain_id" {
  count = local.datazone_existente ? 0 : 1
  name  = "/${local.project}/datazone/domain_id"
}

data "aws_ssm_parameter" "project_id" {
  count = local.datazone_existente ? 0 : 1
  name  = "/${local.project}/datazone/project_id"
}

data "aws_ssm_parameter" "data_source" {
  for_each = { for n, o in local.origens : n => o if o.datazone_data_source_id == "" && o.datazone_project == "" && !local.datazone_existente }
  name     = "/${local.project}/datazone/data_source/${each.key}"
}
data "aws_partition" "current" {}

# ---------- Conexão com o GitHub ----------
# Nasce PENDING: autorize no console (Developer Tools > Settings > Connections).
resource "aws_codestarconnections_connection" "github" {
  count         = var.connection_arn == "" ? 1 : 0
  name          = substr("${local.project}-github", 0, 32)
  provider_type = "GitHub"
}

# ---------- Artefatos ----------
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

resource "aws_kms_key" "pipeline" {
  description             = "Artefatos do CodePipeline de ${local.project}"
  enable_key_rotation     = true
  deletion_window_in_days = 30
  policy                  = data.aws_iam_policy_document.key.json
}

resource "aws_kms_alias" "pipeline" {
  name          = "alias/${local.project}-pipeline"
  target_key_id = aws_kms_key.pipeline.key_id
}

resource "aws_s3_bucket" "artifacts" {
  #checkov:skip=CKV_AWS_18:bucket só de artefatos temporários, sem log de acesso
  #checkov:skip=CKV_AWS_144:artefatos são recriados a cada execução, sem replicação
  #checkov:skip=CKV2_AWS_62:não há consumidor de eventos deste bucket
  bucket_prefix = "${substr(local.project, 0, 20)}-artifacts-"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "artifacts" {
  bucket                  = aws_s3_bucket.artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.pipeline.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_versioning" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  rule {
    id     = "expirar"
    status = "Enabled"
    filter {}
    expiration {
      days = 30
    }
    noncurrent_version_expiration {
      noncurrent_days = 7
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

# ---------- Role do CodeBuild: só lê o Glue e assume a role da governança ----------
data "aws_iam_policy_document" "codebuild_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["codebuild.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "publicar" {
  name               = "${local.project}-codebuild-publish" # infra/governance confia nesta role
  assume_role_policy = data.aws_iam_policy_document.codebuild_trust.json
}

moved {
  from = aws_iam_role.codebuild["publicar"]
  to   = aws_iam_role.publicar
}

data "aws_iam_policy_document" "codebuild_base" {
  statement {
    sid     = "Logs"
    actions = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"]
    resources = [
      "${local.arn}:logs:${local.region}:${local.account}:log-group:${local.logs}",
      "${local.arn}:logs:${local.region}:${local.account}:log-group:${local.logs}:*",
    ]
  }
  statement {
    sid       = "Artifacts"
    actions   = ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"]
    resources = ["${aws_s3_bucket.artifacts.arn}/*"]
  }
  statement {
    sid       = "ArtifactsKey"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [aws_kms_key.pipeline.arn]
  }
}

resource "aws_iam_role_policy" "base" {
  name   = "base"
  role   = aws_iam_role.publicar.id
  policy = data.aws_iam_policy_document.codebuild_base.json
}

moved {
  from = aws_iam_role_policy.codebuild_base["publicar"]
  to   = aws_iam_role_policy.base
}

data "aws_iam_policy_document" "publicar" {
  statement {
    sid       = "AssumeDataZoneSync"
    actions   = ["sts:AssumeRole"]
    resources = [local.datazone_sync_role_arn]
  }
  dynamic "statement" {
    for_each = length(local.glue_read) > 0 ? [1] : []
    content {
      sid       = "ReadSourceTables"
      actions   = ["glue:GetTable"]
      resources = local.glue_read
    }
  }
}

resource "aws_iam_role_policy" "publicar" {
  name   = "publish"
  role   = aws_iam_role.publicar.id
  policy = data.aws_iam_policy_document.publicar.json
}

# ---------- Projetos CodeBuild ----------
resource "aws_codebuild_project" "this" {
  for_each       = local.projects
  name           = "${local.project}-${each.key}"
  service_role   = aws_iam_role.publicar.arn
  encryption_key = aws_kms_key.pipeline.arn
  build_timeout  = 60

  artifacts {
    type = "CODEPIPELINE"
  }

  source {
    type      = "CODEPIPELINE"
    buildspec = "pipeline/origem.yml"
  }

  environment {
    compute_type = "BUILD_GENERAL1_SMALL"
    image        = "aws/codebuild/standard:7.0"
    type         = "LINUX_CONTAINER"

    dynamic "environment_variable" {
      for_each = each.value
      content {
        name  = environment_variable.key
        value = environment_variable.value
      }
    }
  }

  logs_config {
    cloudwatch_logs {
      group_name  = local.logs
      stream_name = each.key
    }
  }

  depends_on = [aws_iam_role_policy.base]
}

# ---------- Role do CodePipeline ----------
data "aws_iam_policy_document" "pipeline_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["codepipeline.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "pipeline" {
  name               = "${local.project}-codepipeline"
  assume_role_policy = data.aws_iam_policy_document.pipeline_trust.json
}

data "aws_iam_policy_document" "pipeline" {
  statement {
    sid       = "Artifacts"
    actions   = ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"]
    resources = ["${aws_s3_bucket.artifacts.arn}/*"]
  }
  statement {
    sid       = "ArtifactsBucket"
    actions   = ["s3:GetBucketVersioning", "s3:GetBucketLocation"]
    resources = [aws_s3_bucket.artifacts.arn]
  }
  statement {
    sid       = "ArtifactsKey"
    actions   = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [aws_kms_key.pipeline.arn]
  }
  statement {
    sid       = "GitHub"
    actions   = ["codestar-connections:UseConnection"]
    resources = [local.connection_arn]
  }
  statement {
    sid       = "Build"
    actions   = ["codebuild:StartBuild", "codebuild:BatchGetBuilds"]
    resources = [for p in aws_codebuild_project.this : p.arn]
  }
}

resource "aws_iam_role_policy" "pipeline" {
  name   = "pipeline"
  role   = aws_iam_role.pipeline.id
  policy = data.aws_iam_policy_document.pipeline.json
}

# ---------- Um único pipeline para todos os repositórios de cadastrados/ ----------
# Source: este repositório (código) + um repositório por arquivo. Publicar: um CodeBuild por arquivo, em paralelo.
# Um push em tables/*.yaml de qualquer repositório cadastrado inicia uma execução; a publicação é idempotente,
# então os demais repositórios terminam sem mudança. Uma falha num repositório não impede os outros de publicar.
resource "aws_codepipeline" "publicar" {
  count          = length(local.origens) > 0 ? 1 : 0
  name           = "${local.project}-publish"
  role_arn       = aws_iam_role.pipeline.arn
  pipeline_type  = "V2"
  execution_mode = "QUEUED"

  artifact_store {
    location = aws_s3_bucket.artifacts.id
    type     = "S3"
    encryption_key {
      id   = aws_kms_key.pipeline.arn
      type = "KMS"
    }
  }

  # só arquivo novo ou alterado em tables/ do repositório de cada origem dispara
  dynamic "trigger" {
    for_each = local.origens
    content {
      provider_type = "CodeStarSourceConnection"
      git_configuration {
        source_action_name = "source-${trigger.key}"
        push {
          branches {
            includes = [trigger.value.branch]
          }
          file_paths {
            includes = ["tables/*.yaml"]
          }
        }
      }
    }
  }

  stage {
    name = "Source"

    # o código vem deste repositório, mas um push nele não dispara o pipeline
    action {
      name             = "code"
      category         = "Source"
      owner            = "AWS"
      provider         = "CodeStarSourceConnection"
      version          = "1"
      output_artifacts = ["code"]
      configuration = {
        ConnectionArn    = local.connection_arn
        FullRepositoryId = var.repositorio_datazone
        BranchName       = var.branch
        DetectChanges    = "false"
      }
    }

    dynamic "action" {
      for_each = local.origens
      content {
        name             = "source-${action.key}"
        category         = "Source"
        owner            = "AWS"
        provider         = "CodeStarSourceConnection"
        version          = "1"
        output_artifacts = ["source_${replace(action.key, "-", "_")}"]
        configuration = {
          ConnectionArn    = local.connection_arn
          FullRepositoryId = action.value.repositorio
          BranchName       = action.value.branch
        }
      }
    }
  }

  stage {
    name = "Publish"

    dynamic "action" {
      for_each = local.origens
      content {
        name            = "publish-${action.key}"
        category        = "Build"
        owner           = "AWS"
        provider        = "CodeBuild"
        version         = "1"
        input_artifacts = ["code", "source_${replace(action.key, "-", "_")}"]
        configuration = {
          ProjectName   = aws_codebuild_project.this["source-${action.key}"].name
          PrimarySource = "code"
        }
      }
    }
  }

  lifecycle {
    precondition {
      condition     = length(local.origens_invalidas) == 0
      error_message = "cadastrados/: ${join("; ", local.origens_invalidas)}"
    }
  }

  depends_on = [aws_iam_role_policy.pipeline]
}
