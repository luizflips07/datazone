# Exemplo. Os metadados abaixo são obrigatórios: sem eles o pipeline falha no estágio "validar".
module "tabela_vendas" {
  source        = "../modules/glue_table"
  database_name = aws_glue_catalog_database.this.name
  name          = "vendas"
  location      = "s3://${local.data_bucket}/vendas/"

  metadata = {
    description    = "Vendas realizadas no Paraguai, uma linha por pedido"
    owner          = "squad-dados"
    domain         = "comercial"
    classification = "confidential"
  }

  columns = [
    { name = "id_pedido", type = "string", comment = "Identificador único do pedido" },
    { name = "id_cliente", type = "string", comment = "Identificador do cliente" },
    { name = "valor_total", type = "decimal(18,2)", comment = "Valor total em guaranis" },
    { name = "criado_em", type = "timestamp", comment = "Data e hora do pedido (UTC)" },
  ]

  partition_keys = [
    { name = "dt", type = "string", comment = "Data da carga (yyyy-MM-dd)" },
  ]
}
