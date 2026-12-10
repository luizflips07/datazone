terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.60" }
  }
}

variable "database_name" {
  type = string
}

variable "name" {
  type = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9_]*$", var.name))
    error_message = "Nome de tabela: minúsculas, números e _."
  }
}

variable "location" {
  type = string
}

variable "metadata" {
  description = "Metadados de governança, publicados como parâmetros da tabela"
  type = object({
    description    = string
    owner          = string
    domain         = string
    classification = string
  })
}

variable "columns" {
  type = list(object({ name = string, type = string, comment = string }))
}

variable "partition_keys" {
  type    = list(object({ name = string, type = string, comment = string }))
  default = []
}

locals {
  classifications = ["public", "internal", "confidential", "restricted"]
}

resource "aws_glue_catalog_table" "this" {
  name          = var.name
  database_name = var.database_name
  description   = var.metadata.description
  owner         = var.metadata.owner
  table_type    = "EXTERNAL_TABLE"

  parameters = {
    "classification"      = "parquet"
    "data_owner"          = var.metadata.owner
    "data_domain"         = var.metadata.domain
    "data_classification" = var.metadata.classification
  }

  dynamic "partition_keys" {
    for_each = var.partition_keys
    content {
      name    = partition_keys.value.name
      type    = partition_keys.value.type
      comment = partition_keys.value.comment
    }
  }

  storage_descriptor {
    location      = var.location
    input_format  = "org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat"
    output_format = "org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat"

    ser_de_info {
      serialization_library = "org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe"
    }

    dynamic "columns" {
      for_each = var.columns
      content {
        name    = columns.value.name
        type    = columns.value.type
        comment = columns.value.comment
      }
    }
  }

  # Segunda barreira (a primeira é o conftest): vale também para apply manual
  lifecycle {
    precondition {
      condition = alltrue([
        for v in [var.metadata.description, var.metadata.owner, var.metadata.domain] : length(trimspace(v)) > 0
      ])
      error_message = "Tabela ${var.name}: description, owner e domain são obrigatórios."
    }
    precondition {
      condition     = contains(local.classifications, var.metadata.classification)
      error_message = "Tabela ${var.name}: classification deve ser public, internal, confidential ou restricted."
    }
    precondition {
      condition     = length(var.columns) > 0 && alltrue([for c in concat(var.columns, var.partition_keys) : length(trimspace(c.comment)) > 0])
      error_message = "Tabela ${var.name}: declare ao menos uma coluna e um comment em cada coluna."
    }
  }
}

output "arn" {
  value = aws_glue_catalog_table.this.arn
}
