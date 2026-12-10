# Conta produtora (Paraguai): database e tabelas do Glue Data Catalog.
# Uma tabela = um arquivo tabela_<nome>.tf nesta pasta, usando o módulo ../modules/glue_table.
terraform {
  required_version = ">= 1.11" # use_lockfile (lock nativo no S3)
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.60" }
  }
  backend "s3" {}
}

variable "data_bucket" {
  type        = string
  default     = ""
  description = "Bucket dos dados das tabelas (secret DATA_BUCKET do GitHub). Vazio = glue.data_bucket do config.yaml"
}

locals {
  cfg         = yamldecode(file("${path.module}/../../config.yaml"))
  data_bucket = var.data_bucket != "" ? var.data_bucket : local.cfg.glue.data_bucket
}

provider "aws" {
  region = local.cfg.region
  default_tags {
    tags = merge(local.cfg.tags, {
      project     = local.cfg.project
      environment = local.cfg.environment
      managed-by  = "terraform"
      layer       = "catalog"
    })
  }
}

resource "aws_glue_catalog_database" "this" {
  name = local.cfg.glue.database

  lifecycle {
    precondition {
      condition     = local.data_bucket != "meu-datalake-paraguai-001"
      error_message = "Defina o bucket de dados: secret DATA_BUCKET no GitHub (ou -var=\"data_bucket=...\")."
    }
  }
}
