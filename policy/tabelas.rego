# Metadados obrigatórios das tabelas (estágio "validar"). Entrada: arquivos .tf (parser hcl2).
package main

import rego.v1

required := ["description", "owner", "domain", "classification"]

classifications := {"public", "internal", "confidential", "restricted"}

# O parser hcl2 entrega cada bloco como lista; aceita também o objeto direto
blocks(value) := value if is_array(value)

blocks(value) := [value] if is_object(value)

tables contains [name, body] if {
	some name, value in input.module
	some body in blocks(value)
}

deny contains msg if {
	some name, _ in input.resource.aws_glue_catalog_table
	msg := sprintf("%s: não crie aws_glue_catalog_table direto; use o módulo ../modules/glue_table", [name])
}

deny contains msg if {
	some [name, body] in tables
	object.get(body, "source", "") != "../modules/glue_table"
	msg := sprintf("%s: só o módulo ../modules/glue_table é permitido", [name])
}

deny contains msg if {
	some [name, body] in tables
	some field in required
	not filled(object.get(body, ["metadata", field], ""))
	msg := sprintf("%s: metadado obrigatório ausente: %s", [name, field])
}

deny contains msg if {
	some [name, body] in tables
	value := body.metadata.classification
	filled(value)
	not value in classifications
	msg := sprintf("%s: classification inválida: %s", [name, value])
}

deny contains msg if {
	some [name, body] in tables
	not has_columns(body)
	msg := sprintf("%s: declare ao menos uma coluna em columns", [name])
}

deny contains msg if {
	some [name, body] in tables
	some list in ["columns", "partition_keys"]
	some column in object.get(body, list, [])
	not filled(object.get(column, "comment", ""))
	msg := sprintf("%s: coluna sem comment: %s", [name, object.get(column, "name", "?")])
}

filled(value) if {
	is_string(value)
	trim_space(value) != ""
}

has_columns(body) if {
	is_array(body.columns)
	count(body.columns) > 0
}
