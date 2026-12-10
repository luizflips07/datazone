package main

import rego.v1

good := {
	"source": "../modules/glue_table",
	"metadata": {"description": "d", "owner": "o", "domain": "x", "classification": "internal"},
	"columns": [{"name": "id", "type": "string", "comment": "c"}],
}

check(body) := messages if {
	messages := deny with input as {"module": {"t": body}}
}

test_valid_table if {
	count(check(good)) == 0
}

test_missing_owner if {
	body := json.remove(good, ["/metadata/owner"])
	"t: metadado obrigatório ausente: owner" in check(body)
}

test_invalid_classification if {
	body := json.patch(good, [{"op": "replace", "path": "/metadata/classification", "value": "secreta"}])
	"t: classification inválida: secreta" in check(body)
}

test_column_without_comment if {
	body := json.patch(good, [{"op": "remove", "path": "/columns/0/comment"}])
	"t: coluna sem comment: id" in check(body)
}

test_no_columns if {
	body := json.remove(good, ["/columns"])
	"t: declare ao menos uma coluna em columns" in check(body)
}

test_direct_resource_denied if {
	count(deny) > 0 with input as {"resource": {"aws_glue_catalog_table": {"x": [{}]}}}
}
