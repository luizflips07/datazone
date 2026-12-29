import json
import sys
from pathlib import Path

import boto3
import pytest
from botocore.stub import ANY, Stubber

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import publicar_metadados as pm  # noqa: E402

DEFAULTS = {"owner": "squad-dados", "domain": "comercial", "classification": "confidential"}
# mesmo formato dos arquivos do extract_dynamodb2, sem bloco metadata
SIMPLE = """
source: local
table_name: clientes
keys: [id]
columns:
  - { name: id,    dynamo: S }
  - { name: total, dynamo: N, type: "decimal(18,2)" }
"""
DOMAIN, PROJECT = "dzd-abc123def456", "proj123"


def _repo(tmp_path: Path, **files: str) -> Path:
    (tmp_path / "tables").mkdir()
    for name, text in files.items():
        (tmp_path / "tables" / f"{name}.yaml").write_text(text, encoding="utf-8")
    return tmp_path


def _table(**changes) -> pm.Table:
    data = {"table_name": "vendas", "metadata": {"description": "Vendas do mês"},
            "columns": [{"name": "ID_Pedido", "type": "string", "comment": "Número do pedido"},
                        {"name": "fora_do_glue", "type": "string", "comment": "só no arquivo"}]}
    return pm.parse_table("tables/vendas.yaml", data | changes, "loja", "", DEFAULTS)


def _asset(**changes) -> dict:
    glue = {"columns": [{"columnName": "id_pedido", "dataType": "string"}]}
    asset = {
        "id": "asset1", "name": "vendas", "typeIdentifier": "amazon.datazone.GlueTableAssetType",
        "typeRevision": "22", "revision": "1", "domainId": DOMAIN, "owningProjectId": PROJECT,
        "listing": {"listingId": "list1", "listingStatus": "ACTIVE"},
        "formsOutput": [
            {"formName": "GlueTableForm", "typeName": "amazon.datazone.GlueTableFormType",
             "typeRevision": "13", "content": json.dumps(glue)},
            {"formName": "AssetCommonDetailsForm", "typeName": "amazon.datazone.AssetCommonDetailsFormType",
             "typeRevision": "8", "content": json.dumps({"sourceIdentifier": "arn:x"})},
        ],
    }
    return asset | changes


def _client():
    client = boto3.client("datazone", region_name="sa-east-1", aws_access_key_id="x", aws_secret_access_key="x")
    return client, Stubber(client)


def test_accepts_the_current_source_format_using_defaults(tmp_path):
    [table] = pm.load_tables(_repo(tmp_path, clientes=SIMPLE), "dynamo", "dynamodb_", DEFAULTS)
    assert table.glue_table == "dynamodb_clientes"
    assert (table.owner, table.domain, table.classification) == ("squad-dados", "comercial", "confidential")
    assert table.description == "Tabela clientes da origem dynamo"
    assert [c["type"] for c in table.columns] == ["string", "decimal(18,2)"]


def test_file_metadata_wins_over_defaults(tmp_path):
    text = SIMPLE + "metadata: { description: Clientes, owner: crm, classification: restricted }\n"
    [table] = pm.load_tables(_repo(tmp_path, clientes=text), "dynamo", "", DEFAULTS)
    assert (table.description, table.owner, table.domain, table.classification) == (
        "Clientes", "crm", "comercial", "restricted")


def test_glue_table_in_the_file_wins_over_prefix(tmp_path):
    [table] = pm.load_tables(_repo(tmp_path, c=SIMPLE + "glue_table: outro_nome\n"), "o", "dynamodb_", DEFAULTS)
    assert table.glue_table == "outro_nome"


def test_ignores_subfolders(tmp_path):
    root = _repo(tmp_path, clientes=SIMPLE)
    (root / "tables" / "_examples").mkdir()
    (root / "tables" / "_examples" / "ruim.yaml").write_text("nada", encoding="utf-8")
    assert len(pm.load_tables(root, "o", "", DEFAULTS)) == 1


@pytest.mark.parametrize("text, message", [
    ("columns: [{name: a}]", "table_name"),
    ("table_name: x", "columns"),
    ("table_name: x\ncolumns: [{type: string}]", "name"),
    ("table_name: x\ncolumns: [{name: a}, {name: A}]", "duplicada"),
    ("table_name: x-y\ncolumns: [{name: a}]", "inválido"),
    ("table_name: x\ncolumns: [{name: a}]\nmetadata: {classification: secreta}", "secreta"),
    ("table_name: [", "YAML"),
])
def test_rejects_invalid_files(tmp_path, text, message):
    with pytest.raises(pm.ConfigError, match=message):
        pm.load_tables(_repo(tmp_path, x=text), "o", "", DEFAULTS)


def test_requires_metadata_when_there_is_no_default(tmp_path):
    with pytest.raises(pm.ConfigError, match="metadata.owner"):
        pm.load_tables(_repo(tmp_path, c=SIMPLE), "o", "", {})


def test_reports_all_bad_files_and_repeated_tables(tmp_path):
    root = _repo(tmp_path, a=SIMPLE, b=SIMPLE, c="table_name: x", d="columns: []")
    with pytest.raises(pm.ConfigError) as error:
        pm.load_tables(root, "o", "", DEFAULTS)
    assert all(part in str(error.value) for part in ("c.yaml", "d.yaml", "repetida"))


def test_forms_keep_technical_data_and_describe_only_existing_columns():
    forms = {f["formName"]: f for f in pm.build_forms(_asset(), _table(), "loja")}
    common = json.loads(forms["AssetCommonDetailsForm"]["content"])
    assert common["sourceIdentifier"] == "arn:x" and common["summary"] == "Vendas do mês"
    assert "squad-dados" in common["readMe"] and "confidential" in common["readMe"]
    columns = json.loads(forms["ColumnBusinessMetadataForm"]["content"])["columnsBusinessMetadata"]
    assert columns == [{"columnIdentifier": "id_pedido", "description": "Número do pedido"}]
    assert "GlueTableForm" in forms


def test_finds_the_asset_of_the_exact_table_across_pages():
    client, stub = _client()
    def item(identifier, table):
        return {"assetItem": {"domainId": DOMAIN, "identifier": identifier, "name": table,
                              "typeIdentifier": "t", "typeRevision": "1", "owningProjectId": PROJECT,
                              "externalIdentifier": f"arn:aws:glue:sa-east-1:123456789012:table/db/{table}"}}
    stub.add_response("search", {"items": [item("errado", "vendas_antiga.proj123")], "nextToken": "n"})
    stub.add_response("search", {"items": [item("certo", "vendas.proj123")]})
    with stub:
        assert pm.find_asset(client, DOMAIN, PROJECT, "db", "vendas") == "certo"


def test_missing_asset_is_an_error():
    client, stub = _client()
    stub.add_response("search", {"items": []})
    with stub, pytest.raises(pm.dz.SyncError, match="não encontrado"):
        pm.find_asset(client, DOMAIN, PROJECT, "db", "vendas")


def test_creates_revision_and_publishes():
    client, stub = _client()
    stub.add_response("get_asset", _asset(), {"domainIdentifier": DOMAIN, "identifier": "asset1"})
    stub.add_response("create_asset_revision",
                      {"id": "asset1", "name": "vendas", "typeIdentifier": "t", "typeRevision": "1",
                       "revision": "2", "domainId": DOMAIN, "owningProjectId": PROJECT, "formsOutput": []},
                      {"domainIdentifier": DOMAIN, "identifier": "asset1", "name": "vendas",
                       "description": "Vendas do mês", "formsInput": ANY})
    stub.add_response("create_listing_change_set",
                      {"listingId": "list1", "listingRevision": "2", "status": "CREATING"},
                      {"domainIdentifier": DOMAIN, "entityIdentifier": "asset1", "entityType": "ASSET",
                       "entityRevision": "2", "action": "PUBLISH"})
    stub.add_response("get_listing", {"domainId": DOMAIN, "id": "list1", "listingRevision": "2", "status": "ACTIVE"},
                      {"domainIdentifier": DOMAIN, "identifier": "list1", "listingRevision": "2"})
    with stub:
        assert pm.update_asset(client, DOMAIN, "asset1", _table(), "loja", sleep=lambda _: None) == "atualizado"
        stub.assert_no_pending_responses()


def test_second_run_changes_nothing():
    table = _table()
    forms = pm.build_forms(_asset(), table, "loja")
    published = _asset(description=table.description, formsOutput=[
        {"formName": f["formName"], "typeName": f["typeIdentifier"], "typeRevision": "1", "content": f["content"]}
        for f in forms])
    client, stub = _client()
    stub.add_response("get_asset", published)
    with stub:  # qualquer chamada de escrita falharia: não há resposta preparada
        assert pm.update_asset(client, DOMAIN, "asset1", table, "loja") == "sem mudança"


class _Glue:
    class exceptions:
        class EntityNotFoundException(Exception):
            pass

    def __init__(self, appear_after):
        self.calls, self.appear_after = 0, appear_after

    def get_table(self, **_):
        self.calls += 1
        if self.calls <= self.appear_after:
            raise self.exceptions.EntityNotFoundException()


def test_waits_for_the_table_to_appear_in_glue():
    glue = _Glue(appear_after=2)
    pm.wait_glue_tables(glue, "db", [_table()], timeout=100, sleep=lambda _: None, clock=lambda: 0)
    assert glue.calls == 3


def test_gives_up_when_the_table_never_appears():
    ticks = iter(range(0, 1000, 60))
    with pytest.raises(pm.dz.SyncError, match="vendas"):
        pm.wait_glue_tables(_Glue(appear_after=999), "db", [_table()], timeout=100,
                            sleep=lambda _: None, clock=lambda: next(ticks))


def test_validate_command_needs_no_aws(tmp_path, monkeypatch):
    monkeypatch.setenv("ORIGEM_NOME", "dynamo")
    monkeypatch.setenv("ORIGEM_DIR", str(_repo(tmp_path, clientes=SIMPLE)))
    for key, value in DEFAULTS.items():
        monkeypatch.setenv(f"PADRAO_{key.upper()}", value)
    assert pm.main(["validar"]) == 0
    monkeypatch.delenv("PADRAO_OWNER")
    assert pm.main(["validar"]) == 1


def test_column_description_field_is_accepted(tmp_path):
    text = SIMPLE.replace("dynamo: S }", "dynamo: S, description: Chave do cliente }")
    assert text != SIMPLE
    [table] = pm.load_tables(_repo(tmp_path, clientes=text), "dynamo", "", DEFAULTS)
    assert table.columns[0]["comment"] == "Chave do cliente"


def test_view_gets_the_file_columns_and_raw_gets_the_envelope(tmp_path):
    [table] = pm.load_tables(_repo(tmp_path, clientes=SIMPLE), "dynamo", "dynamodb_", DEFAULTS,
                             views=True)
    (raw_db, raw), (view_db, view) = pm.targets("raw", "trusted", table)
    assert (raw_db, raw.glue_table, view_db, view.glue_table) == ("raw", "dynamodb_clientes", "trusted",
                                                                   "local_clientes")
    assert "newimage" in raw.technical and "_changed_at" in view.technical
    glue = {"columns": [{"columnName": "eventid"}, {"columnName": "_changed_at"}]}
    asset = _asset(formsOutput=[{"formName": "GlueTableForm", "typeName": "t", "typeRevision": "1",
                                 "content": json.dumps(glue)}])
    forms = {f["formName"]: json.loads(f["content"]) for f in pm.build_forms(asset, raw, "dynamo")}
    described = forms["ColumnBusinessMetadataForm"]["columnsBusinessMetadata"]
    assert [c["columnIdentifier"] for c in described] == ["eventid"]
    assert pm.targets("raw", "", table) == [("raw", table)]


def test_view_needs_the_source_field(tmp_path):
    with pytest.raises(pm.ConfigError, match="source é obrigatório"):
        pm.load_tables(_repo(tmp_path, clientes=SIMPLE.replace("source: local\n", "")), "dynamo", "", DEFAULTS,
                       views=True)


def test_view_assets_keep_their_columns_in_another_form():
    glue = {"columns": [{"columnName": "id_pedido", "dataType": "string"}]}
    asset = _asset(formsOutput=[{"formName": "GlueViewForm", "typeName": "amazon.datazone.GlueViewFormType",
                                 "typeRevision": "12", "content": json.dumps(glue)}])
    forms = {f["formName"]: json.loads(f["content"]) for f in pm.build_forms(asset, _table(), "loja")}
    described = forms["ColumnBusinessMetadataForm"]["columnsBusinessMetadata"]
    assert [c["columnIdentifier"] for c in described] == ["id_pedido"]


def test_personal_data_and_frequency_reach_the_catalog():
    table = _table(metadata={"description": "Vendas", "update_frequency": "diaria"}, keys=["ID_Pedido"],
                   columns=[{"name": "ID_Pedido", "comment": "Número do pedido", "personal_data": True},
                            {"name": "total", "comment": "Valor", "personal_data": False}])
    forms = {f["formName"]: json.loads(f["content"]) for f in pm.build_forms(_asset(), table, "loja")}
    text = forms["AssetCommonDetailsForm"]["readMe"]
    assert "**Frequência de atualização:** Diária" in text and "**Dados pessoais:** ID_Pedido" in text
    [column] = forms["ColumnBusinessMetadataForm"]["columnsBusinessMetadata"]
    assert column["description"] == "Número do pedido (dado pessoal)"
    (_, raw), _ = pm.targets("raw", "trusted", table)
    assert all(raw.technical[name].endswith(pm.PERSONAL_MARK) for name in ("newimage", "oldimage", "keys"))
    assert pm.raw_columns(_table()) == pm.RAW_COLUMNS


@pytest.mark.parametrize("extra, message", [
    ("metadata: {update_frequency: as_vezes}", "update_frequency"),
    ("columns: [{name: a, personal_data: talvez}]", "personal_data"),
])
def test_rejects_invalid_new_fields(tmp_path, extra, message):
    text = "table_name: x\n" + ("" if extra.startswith("columns") else "columns: [{name: a}]\n") + extra
    with pytest.raises(pm.ConfigError, match=message):
        pm.load_tables(_repo(tmp_path, x=text), "o", "", DEFAULTS)


def test_without_a_sync_role_uses_the_current_credentials(monkeypatch):
    calls = []
    monkeypatch.setattr(boto3, "client", lambda service, **kwargs: calls.append((service, sorted(kwargs))))
    pm.datazone_client("sa-east-1", "")
    assert calls == [("datazone", ["config", "region_name"])]


def _filter(columns, **changes):
    return {"id": "f1", "name": pm.PERSONAL_FILTER, "assetId": "asset1", "domainId": DOMAIN,
            "configuration": {"columnConfiguration": {"includedColumnNames": columns}}, "status": "VALID"} | changes


def test_raw_hides_the_envelope_columns_that_carry_personal_data():
    table = _table(columns=[{"name": "id", "type": "string", "personal_data": True}], keys=["id"])
    raw = pm.targets("raw", "trusted", table)[0][1]
    assert pm.personal_columns(raw) == {"id", "newimage", "oldimage", "keys"}


def test_creates_the_filter_without_the_personal_columns():
    client, stub = _client()
    asset = {"domainIdentifier": DOMAIN, "assetIdentifier": "asset1"}
    stub.add_response("list_asset_filters", {"items": []}, asset)
    stub.add_response("create_asset_filter", _filter(["total"]), asset | {
        "name": pm.PERSONAL_FILTER, "description": ANY,
        "configuration": {"columnConfiguration": {"includedColumnNames": ["total"]}}})
    with stub:
        assert pm.apply_column_filter(client, DOMAIN, "asset1", ["Email", "total"], {"email"}) == "criado"
        stub.assert_no_pending_responses()


@pytest.mark.parametrize("current,expected", [(["total"], "sem mudança"), (["total", "email"], "atualizado")])
def test_keeps_or_updates_an_existing_filter(current, expected):
    client, stub = _client()
    listed = {k: v for k, v in _filter(current).items() if k != "configuration"}
    stub.add_response("list_asset_filters", {"items": [listed]})
    stub.add_response("get_asset_filter", _filter(current))
    if expected == "atualizado":
        stub.add_response("update_asset_filter", _filter(["total"]))
    with stub:
        assert pm.apply_column_filter(client, DOMAIN, "asset1", ["email", "total"], {"email"}) == expected
        stub.assert_no_pending_responses()


def test_invalid_filter_is_an_error():
    client, stub = _client()
    stub.add_response("list_asset_filters", {"items": []})
    stub.add_response("create_asset_filter", _filter(["total"], status="INVALID", errorMessage="sem Lake Formation"))
    with stub, pytest.raises(pm.dz.SyncError, match="sem Lake Formation"):
        pm.apply_column_filter(client, DOMAIN, "asset1", ["email", "total"], {"email"})


def test_no_filter_without_personal_columns_and_never_an_empty_one():
    client, stub = _client()
    with stub:  # nenhuma chamada esperada
        assert pm.apply_column_filter(client, DOMAIN, "asset1", ["total"], set()) == "sem coluna pessoal"
        with pytest.raises(pm.dz.SyncError, match="vazio"):
            pm.apply_column_filter(client, DOMAIN, "asset1", ["email"], {"email"})


@pytest.mark.parametrize("columns,expected", [
    (["eventname", "keys", "NewImage", "oldimage"], {"id", "newimage", "oldimage", "keys"}),
    (["id", "keys", "total"], {"id"}),  # tabela comum: uma coluna "keys" não é o envelope
])
def test_raw_without_a_view_is_recognised_by_its_columns(columns, expected):
    table = _table(columns=[{"name": "id", "type": "string", "personal_data": True}], keys=["id"])
    assert pm.personal_columns(table, columns) == expected


def test_raw_without_personal_data_hides_nothing():
    table = _table(columns=[{"name": "id", "type": "string", "personal_data": False}], keys=["id"])
    assert pm.personal_columns(table, ["keys", "newimage", "oldimage"]) == set()

