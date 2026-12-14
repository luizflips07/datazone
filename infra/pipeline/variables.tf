variable "repositorio_datazone" {
  type        = string
  description = "dono/repositorio com este código"
  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.repositorio_datazone))
    error_message = "Use o formato dono/repositorio."
  }
}

variable "branch" {
  type    = string
  default = "main"
}

variable "connection_arn" {
  type        = string
  default     = ""
  description = "Conexão CodeConnections com o GitHub já existente. Vazio = cria uma"
}

variable "state_bucket" {
  type        = string
  description = "Bucket do state do Terraform, já existente"
}

variable "state_kms_key_arn" {
  type        = string
  description = "Chave que criptografa o state (output kms_key_arn de infra/github_oidc)"
}

variable "data_bucket" {
  type        = string
  description = "Bucket dos dados das tabelas deste repositório"
}

variable "datazone_domain_id" {
  type = string
}

variable "datazone_data_source_id" {
  type        = string
  description = "Data source do database deste repositório (glue.database do config.yaml)"
}

variable "datazone_sync_role_arn" {
  type        = string
  description = "Output sync_role_arn de infra/governance"
}

variable "origens" {
  description = "Repositórios que disparam publicação quando tables/*.yaml muda. A chave é o nome da origem"
  type = map(object({
    repositorio             = string
    branch                  = optional(string, "main")
    glue_database           = string
    glue_database_visao     = optional(string, "") # visões tipadas (ex.: trusted)
    glue_regiao             = optional(string, "")
    tabela_prefixo          = optional(string, "")
    datazone_project_id     = string
    datazone_data_source_id = string
    owner                   = string
    domain                  = string
    classification          = string
  }))
  default = {}

  validation {
    condition     = alltrue([for name in keys(var.origens) : can(regex("^[a-z0-9-]{1,30}$", name))])
    error_message = "Nome da origem: até 30 caracteres, minúsculas, números e hífen."
  }
  validation {
    condition     = alltrue([for o in values(var.origens) : can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", o.repositorio))])
    error_message = "repositorio: use o formato dono/repositorio."
  }
  validation {
    condition     = alltrue([for o in values(var.origens) : contains(["public", "internal", "confidential", "restricted"], o.classification)])
    error_message = "classification: public, internal, confidential ou restricted."
  }
}

output "connection_arn" {
  description = "Autorize esta conexão no console antes da primeira execução"
  value       = local.connection_arn
}

output "pipelines" {
  value = concat([aws_codepipeline.estrutura.name], [for p in aws_codepipeline.origem : p.name])
}

output "codebuild_publicar_role_arn" {
  value = aws_iam_role.codebuild["publicar"].arn
}
