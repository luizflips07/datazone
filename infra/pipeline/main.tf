# CodePipeline + CodeBuild. Aplicado À MÃO (o pipeline não gerencia as próprias permissões).
#   <project>-estrutura        código deste repositório: validar -> apply -> sync
#   <project>-origem-<nome>    um por repositório de origem: dispara só com mudança em tables/*.yaml
terraform {
  required_version = ">= 1.11"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.60" }
  }
  backend "s3" {}
}

locals {
  cfg       = yamldecode(file("${path.module}/../../config.yaml"))
  project   = local.cfg.project
  region    = local.cfg.region
  account   = data.aws_caller_identity.current.account_id
  arn       = "arn:${data.aws_partition.current.partition}"
  state_key = "${local.project}/producer.tfstate" # mesma key usada antes pelo deploy.yml
  logs      = "/aws/codebuild/${local.project}"

  connection_arn = var.connection_arn != "" ? var.connection_arn : aws_codestarconnections_connection.github[0].arn

  # variáveis de ambiente de cada projeto CodeBuild
  base_projects = {
    validar = { role = "validar", buildspec = "pipeline/validar.yml", env = {} }
    apply = {
      role      = "apply"
      buildspec = "pipeline/apply.yml"
      env = {
        TF_STATE_BUCKET      = var.state_bucket
        TF_STATE_KEY         = local.state_key
        TF_STATE_KMS_KEY_ARN = var.state_kms_key_arn
        TF_VAR_data_bucket   = var.data_bucket
      }
    }
    sync = {
      role      = "publicar"
      buildspec = "pipeline/sync.yml"
      env = {
        DATAZONE_DOMAIN_ID      = var.datazone_domain_id
        DATAZONE_DATA_SOURCE_ID = var.datazone_data_source_id
        DATAZONE_SYNC_ROLE_ARN  = var.datazone_sync_role_arn
      }
    }
  }
  origin_projects = {
    for name, o in var.origens : "origem-${name}" => {
      role      = "publicar"
      buildspec = "pipeline/origem.yml"
      env = merge(o.glue_database_visao == "" ? {} : { GLUE_DATABASE_VISAO = o.glue_database_visao }, {
        ORIGEM_NOME             = name
        GLUE_DATABASE           = o.glue_database
        GLUE_REGIAO             = o.glue_regiao != "" ? o.glue_regiao : local.region
        TABELA_PREFIXO          = o.tabela_prefixo
        PADRAO_OWNER            = o.owner
        PADRAO_DOMAIN           = o.domain
        PADRAO_CLASSIFICATION   = o.classification
        DATAZONE_DOMAIN_ID      = var.datazone_domain_id
        DATAZONE_PROJECT_ID     = o.datazone_project_id
        DATAZONE_DATA_SOURCE_ID = o.datazone_data_source_id
        DATAZONE_SYNC_ROLE_ARN  = var.datazone_sync_role_arn
      })
    }
  }
  projects = merge(local.base_projects, local.origin_projects)

  # tabelas Glue que o CodeBuild de publicação precisa enxergar
  glue_read = distinct(flatten([
    for o in values(var.origens) : [
      for suffix in flatten(["catalog", [for db in compact([o.glue_database, o.glue_database_visao]) : ["database/${db}", "table/${db}/*"]]]) :
      "${local.arn}:glue:${o.glue_regiao != "" ? o.glue_regiao : local.region}:${local.account}:${suffix}"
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
  bucket_prefix = "${substr(local.project, 0, 20)}-artefatos-"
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

# ---------- Roles do CodeBuild: uma por responsabilidade ----------
data "aws_iam_policy_document" "codebuild_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["codebuild.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "codebuild" {
  for_each           = toset(["validar", "apply", "publicar"])
  name               = "${local.project}-codebuild-${each.key}" # infra/governance confia na "publicar"
  assume_role_policy = data.aws_iam_policy_document.codebuild_trust.json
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

resource "aws_iam_role_policy" "codebuild_base" {
  for_each = aws_iam_role.codebuild
  name     = "base"
  role     = each.value.id
  policy   = data.aws_iam_policy_document.codebuild_base.json
}

data "aws_iam_policy_document" "apply" {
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
    sid       = "StateKey"
    actions   = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [var.state_kms_key_arn]
  }
  statement {
    sid = "GlueCatalog"
    actions = [
      "glue:GetDatabase", "glue:CreateDatabase", "glue:UpdateDatabase", "glue:DeleteDatabase",
      "glue:GetTable", "glue:GetTables", "glue:CreateTable", "glue:UpdateTable", "glue:DeleteTable",
      "glue:GetPartitionIndexes", "glue:GetTags", "glue:TagResource", "glue:UntagResource",
    ]
    resources = [
      for suffix in [
        "catalog",
        "database/${local.cfg.glue.database}",
        "table/${local.cfg.glue.database}/*",
        "userDefinedFunction/${local.cfg.glue.database}/*",
      ] : "${local.arn}:glue:${local.region}:${local.account}:${suffix}"
    ]
  }
}

resource "aws_iam_role_policy" "apply" {
  name   = "apply"
  role   = aws_iam_role.codebuild["apply"].id
  policy = data.aws_iam_policy_document.apply.json
}

data "aws_iam_policy_document" "publicar" {
  statement {
    sid       = "AssumeDataZoneSync"
    actions   = ["sts:AssumeRole"]
    resources = [var.datazone_sync_role_arn]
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
  name   = "publicar"
  role   = aws_iam_role.codebuild["publicar"].id
  policy = data.aws_iam_policy_document.publicar.json
}

# ---------- Projetos CodeBuild ----------
resource "aws_codebuild_project" "this" {
  for_each       = local.projects
  name           = "${local.project}-${each.key}"
  service_role   = aws_iam_role.codebuild[each.value.role].arn
  encryption_key = aws_kms_key.pipeline.arn
  build_timeout  = 60

  artifacts {
    type = "CODEPIPELINE"
  }

  source {
    type      = "CODEPIPELINE"
    buildspec = each.value.buildspec
  }

  environment {
    compute_type = "BUILD_GENERAL1_SMALL"
    image        = "aws/codebuild/standard:7.0"
    type         = "LINUX_CONTAINER"

    dynamic "environment_variable" {
      for_each = each.value.env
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

  depends_on = [aws_iam_role_policy.codebuild_base]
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

# ---------- Pipeline da estrutura (este repositório) ----------
resource "aws_codepipeline" "estrutura" {
  name           = "${local.project}-estrutura"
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

  trigger {
    provider_type = "CodeStarSourceConnection"
    git_configuration {
      source_action_name = "codigo"
      push {
        branches {
          includes = [var.branch]
        }
        file_paths {
          includes = ["infra/producer/**", "infra/modules/**", "config.yaml"]
        }
      }
    }
  }

  stage {
    name = "Source"
    action {
      name             = "codigo"
      category         = "Source"
      owner            = "AWS"
      provider         = "CodeStarSourceConnection"
      version          = "1"
      output_artifacts = ["codigo"]
      configuration = {
        ConnectionArn    = local.connection_arn
        FullRepositoryId = var.repositorio_datazone
        BranchName       = var.branch
      }
    }
  }

  dynamic "stage" {
    for_each = [
      { name = "Validar", project = "validar" },
      { name = "Apply", project = "apply" },
      { name = "SyncDataZone", project = "sync" },
    ]
    content {
      name = stage.value.name
      action {
        name            = stage.value.project
        category        = "Build"
        owner           = "AWS"
        provider        = "CodeBuild"
        version         = "1"
        input_artifacts = ["codigo"]
        configuration = {
          ProjectName = aws_codebuild_project.this[stage.value.project].name
        }
      }
    }
  }

  depends_on = [aws_iam_role_policy.pipeline]
}

# ---------- Um pipeline por repositório de origem ----------
resource "aws_codepipeline" "origem" {
  for_each       = var.origens
  name           = "${local.project}-origem-${each.key}"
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

  # só arquivo novo ou alterado em tables/ dispara
  trigger {
    provider_type = "CodeStarSourceConnection"
    git_configuration {
      source_action_name = "origem"
      push {
        branches {
          includes = [each.value.branch]
        }
        file_paths {
          includes = ["tables/*.yaml"]
        }
      }
    }
  }

  stage {
    name = "Source"
    action {
      name             = "origem"
      category         = "Source"
      owner            = "AWS"
      provider         = "CodeStarSourceConnection"
      version          = "1"
      output_artifacts = ["origem"]
      configuration = {
        ConnectionArn    = local.connection_arn
        FullRepositoryId = each.value.repositorio
        BranchName       = each.value.branch
      }
    }
    # o código vem deste repositório, mas um push nele não dispara o pipeline da origem
    action {
      name             = "codigo"
      category         = "Source"
      owner            = "AWS"
      provider         = "CodeStarSourceConnection"
      version          = "1"
      output_artifacts = ["codigo"]
      configuration = {
        ConnectionArn    = local.connection_arn
        FullRepositoryId = var.repositorio_datazone
        BranchName       = var.branch
        DetectChanges    = "false"
      }
    }
  }

  dynamic "stage" {
    for_each = [
      { name = "Validar", step = "validar" },
      { name = "PublicarDataZone", step = "publicar" },
    ]
    content {
      name = stage.value.name
      action {
        name            = stage.value.step
        category        = "Build"
        owner           = "AWS"
        provider        = "CodeBuild"
        version         = "1"
        input_artifacts = ["codigo", "origem"]
        configuration = {
          ProjectName          = aws_codebuild_project.this["origem-${each.key}"].name
          PrimarySource        = "codigo"
          EnvironmentVariables = jsonencode([{ name = "ETAPA", value = stage.value.step, type = "PLAINTEXT" }])
        }
      }
    }
  }

  depends_on = [aws_iam_role_policy.pipeline]
}
