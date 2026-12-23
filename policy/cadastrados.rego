# Requisitos dos arquivos de cadastrados/ (estágio "validar"). Entrada: arquivos .yaml (parser yaml do conftest).
package main

import rego.v1

required := ["repositorio", "glue_database"]

# O projeto e o data source são descobertos pelo database; estes campos só servem para desempatar ou fixar
opcionais_datazone := ["datazone_project", "datazone_project_id", "datazone_data_source_id"]

allowed := array.concat(array.concat(required, opcionais_datazone), ["branch", "glue_database_visao", "glue_regiao", "tabela_prefixo", "owner", "domain", "classification"])

classifications := {"public", "internal", "confidential", "restricted"}

deny contains msg if {
	some field in required
	not filled(object.get(input, field, ""))
	msg := sprintf("campo obrigatório ausente: %s", [field])
}

deny contains msg if {
	some field, _ in input
	not field in allowed
	msg := sprintf("campo desconhecido: %s", [field])
}

deny contains msg if {
	value := input.repositorio
	filled(value)
	not regex.match(`^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$`, sprintf("%v", [value]))
	msg := "repositorio deve estar no formato dono/repositorio"
}

deny contains msg if {
	some field in array.concat(required, opcionais_datazone)
	value := object.get(input, field, "")
	filled(value)
	regex.match(`^(x+|dono/.*|<.*)$`, sprintf("%v", [value]))
	msg := sprintf("%s ainda tem valor de exemplo: %v", [field, value])
}

deny contains msg if {
	value := input.glue_regiao
	filled(value)
	not regex.match(`^[a-z]{2}(-[a-z]+)+-[0-9]$`, value)
	msg := sprintf("glue_regiao inválida: %s", [value])
}

deny contains msg if {
	value := input.classification
	filled(value)
	not value in classifications
	msg := sprintf("classification inválida: %s", [value])
}

filled(value) if {
	value != null
	trim_space(sprintf("%v", [value])) != ""
}
