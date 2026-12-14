# Tabelas de exemplo, para testes. Aplicação MANUAL: nenhum pipeline aplica esta stack.
# O state é separado, então o pipeline da estrutura não cria, altera nem apaga estas tabelas.
# O database precisa existir antes (criado por infra/producer). Ver docs/COMO_EXECUTAR.md.
terraform {
  required_version = ">= 1.11" # use_lockfile (lock nativo no S3)
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.60" }
  }
  backend "s3" {}
}

variable "data_bucket" {
  type        = string
  description = "Bucket dos dados das tabelas de exemplo"
}

locals {
  cfg         = yamldecode(file("${path.module}/../../config.yaml"))
  data_bucket = var.data_bucket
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
