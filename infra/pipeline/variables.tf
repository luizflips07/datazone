variable "repositorio_datazone" {
  type        = string
  description = "dono/repositorio com este código (buildspec e scripts de publicação)"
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

variable "datazone_domain_id" {
  type        = string
  description = "ID do domínio do DataZone (dzd-...)"
}

variable "datazone_sync_role_arn" {
  type        = string
  description = "Output sync_role_arn de infra/governance"
}

output "connection_arn" {
  description = "Autorize esta conexão no console antes da primeira execução"
  value       = local.connection_arn
}

output "pipelines" {
  value = [for p in aws_codepipeline.origem : p.name]
}

output "codebuild_publicar_role_arn" {
  value = aws_iam_role.publicar.arn
}
