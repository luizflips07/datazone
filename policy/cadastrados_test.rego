package main

import rego.v1

good := {
	"repositorio": "acme/dados",
	"glue_database": "raw",
}

check(body) := messages if {
	messages := deny with input as body
}

test_valid_file if {
	count(check(good)) == 0
}

test_valid_file_with_optional_fields if {
	body := object.union(good, {"branch": "main", "glue_regiao": "us-east-1", "classification": "internal", "owner": "x"})
	count(check(body)) == 0
}

test_missing_database if {
	body := json.remove(good, ["/glue_database"])
	"campo obrigatório ausente: glue_database" in check(body)
}

test_datazone_fields_are_optional if {
	body := object.union(good, {"datazone_project": "produtor", "datazone_project_id": "abc123", "datazone_data_source_id": "def456"})
	count(check(body)) == 0
}

test_empty_repository if {
	body := object.union(good, {"repositorio": "  "})
	"campo obrigatório ausente: repositorio" in check(body)
}

test_unknown_field if {
	body := object.union(good, {"extra": 1})
	"campo desconhecido: extra" in check(body)
}

test_repository_format if {
	body := object.union(good, {"repositorio": "semdono"})
	"repositorio deve estar no formato dono/repositorio" in check(body)
}

test_example_value if {
	body := object.union(good, {"datazone_data_source_id": "xxxxxxxxxxxxxx"})
	"datazone_data_source_id ainda tem valor de exemplo: xxxxxxxxxxxxxx" in check(body)
}

test_invalid_region if {
	body := object.union(good, {"glue_regiao": "brasil"})
	"glue_regiao inválida: brasil" in check(body)
}

test_invalid_classification if {
	body := object.union(good, {"classification": "secreta"})
	"classification inválida: secreta" in check(body)
}
