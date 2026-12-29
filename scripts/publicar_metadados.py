"""Leva os metadados dos arquivos tables/*.yaml de um repositório de origem para os assets do DataZone.

Uso: python scripts/publicar_metadados.py validar | publicar

  validar    só confere os arquivos (não acessa a AWS)
  publicar   espera as tabelas no Glue, roda o data source e grava os metadados em cada asset

Variáveis de ambiente (definidas pelo Terraform em infra/pipeline):
  ORIGEM_NOME, ORIGEM_DIR            nome da origem e pasta do repositório baixado
  GLUE_DATABASE, GLUE_REGIAO         onde a origem cria as tabelas
  TABELA_PREFIXO                     tabela Glue = glue_table do arquivo, ou <prefixo><table_name>
  PADRAO_OWNER, PADRAO_DOMAIN, PADRAO_CLASSIFICATION   usados quando o arquivo não informa
  DATAZONE_DOMAIN_ID
  DATAZONE_PROJECT, DATAZONE_PROJECT_ID, DATAZONE_DATA_SOURCE_ID   opcionais: sem eles, o projeto e o data source
                                     são descobertos pelo GLUE_DATABASE
  DATAZONE_SYNC_ROLE_ARN             vazio = usa a sua credencial (execução manual, sem pipeline)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))

import datazone_sync as dz  # noqa: E402

CLASSIFICATIONS = ("public", "internal", "confidential", "restricted")
FREQUENCIES = {"tempo_real": "Tempo real", "horaria": "Horária", "diaria": "Diária", "semanal": "Semanal",
               "mensal": "Mensal", "sob_demanda": "Sob demanda"}
PERSONAL_MARK = " (dado pessoal)"
PERSONAL_FILTER = "without_personal_data"  # filtro de colunas criado no asset
IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")
DYNAMO_TYPES = {"S": "string", "N": "double", "BOOL": "boolean", "JSON": "string"}
COMMON_FORM = "AssetCommonDetailsForm"
COLUMN_FORM = "ColumnBusinessMetadataForm"

# Origens com visão (CDC): colunas técnicas, que o arquivo da tabela não lista
RAW_COLUMNS = {
    "eventid": "Identificador único do evento de alteração no stream",
    "eventname": "Tipo da alteração: INSERT, MODIFY ou REMOVE",
    "keys": "Chave primária do item alterado, em formato JSON do DynamoDB",
    "newimage": "Item completo depois da alteração, em formato JSON do DynamoDB",
    "oldimage": "Item completo antes da alteração, em formato JSON do DynamoDB",
    "sequencenumber": "Número de sequência do evento dentro do stream",
    "approximatecreationdatetime": "Momento aproximado da alteração, em segundos desde 1970",
    "sizebytes": "Tamanho em bytes do registro de alteração no stream",
    "_source": "Nome da fonte que gravou o registro na camada RAW",
    "_table": "Nome da tabela de origem do registro na camada RAW",
    "_ingested_at": "Data e hora em que o registro foi gravado na camada RAW",
    "dt": "Data da gravação do arquivo na camada RAW (partição)",
    "hh": "Hora da gravação do arquivo na camada RAW (partição)",
}
VIEW_COLUMNS = {
    "_changed_at": "Data e hora da última alteração do registro na origem, em UTC",
    "_sequence": "Número de sequência do evento que gerou a versão atual da linha",
}


class ConfigError(Exception):
    pass


@dataclass
class Table:
    file: str
    glue_table: str
    description: str
    owner: str
    domain: str
    classification: str
    keys: list
    partition_by: str
    columns: list  # [{"name", "type", "comment", "personal": True, False ou None (não informado)}]
    view: str = ""  # tabela da visão tipada, quando a origem tem uma
    technical: dict = field(default_factory=dict)  # descrições de colunas fora do arquivo
    frequency: str = ""


def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def parse_table(file: str, data, origin: str, prefix: str, defaults: dict, views: bool = False) -> Table:
    """Aplica o padrão do arquivo de configuração. Levanta ConfigError com todos os problemas."""
    if not isinstance(data, dict):
        raise ConfigError(f"{file}: o arquivo precisa ser um mapa YAML")
    errors = []
    table_name = _text(data.get("table_name"))
    if not table_name:
        errors.append("table_name é obrigatório")
    glue_table = _text(data.get("glue_table")) or f"{prefix}{table_name}".lower()
    if table_name and not IDENT.match(glue_table):
        errors.append(f"nome de tabela Glue inválido: {glue_table}")

    metadata = data.get("metadata") or {}
    if not isinstance(metadata, dict):
        errors.append("metadata precisa ser um mapa")
        metadata = {}
    values = {key: _text(metadata.get(key)) or _text(defaults.get(key)) for key in ("owner", "domain", "classification")}
    for key, value in values.items():
        if not value:
            errors.append(f"metadata.{key} ausente no arquivo e sem padrão para a origem")
    if values["classification"] and values["classification"] not in CLASSIFICATIONS:
        errors.append(f"classification inválida: {values['classification']} (use {', '.join(CLASSIFICATIONS)})")

    frequency = _text(metadata.get("update_frequency"))
    if frequency and frequency not in FREQUENCIES:
        errors.append(f"update_frequency inválida: {frequency} (use {', '.join(FREQUENCIES)})")

    columns, seen = [], set()
    raw_columns = data.get("columns")
    if not isinstance(raw_columns, list) or not raw_columns:
        errors.append("columns precisa ter ao menos uma coluna")
        raw_columns = []
    for column in raw_columns:
        name = _text(column.get("name")) if isinstance(column, dict) else ""
        if not name:
            errors.append("toda coluna precisa de name")
            continue
        if name.lower() in seen:
            errors.append(f"coluna duplicada: {name}")
        seen.add(name.lower())
        kind = _text(column.get("type")) or DYNAMO_TYPES.get(_text(column.get("dynamo")), "")
        comment = _text(column.get("description")) or _text(column.get("comment"))
        personal = column.get("personal_data")
        if personal is not None and not isinstance(personal, bool):
            errors.append(f"coluna {name}: personal_data deve ser true ou false")
        columns.append({"name": name, "type": kind, "comment": comment, "personal": personal})

    view = ""
    if views:
        view = f"{_text(data.get('source'))}_{table_name}".replace("-", "_").lower()
        if not _text(data.get("source")) or not IDENT.match(view):
            errors.append("source é obrigatório para montar o nome da visão")

    if errors:
        raise ConfigError(f"{file}: " + "; ".join(errors))
    return Table(
        file=file, glue_table=glue_table, view=view,
        description=(_text(metadata.get("description")) or f"Tabela {table_name} da origem {origin}")[:2048],
        keys=[_text(k) for k in data.get("keys") or []],
        partition_by=_text(data.get("partition_by")), columns=columns, frequency=frequency, **values)


def load_tables(root: Path, origin: str, prefix: str, defaults: dict, views: bool = False) -> list[Table]:
    """Lê só tables/*.yaml: subpastas (como _examples) ficam de fora."""
    files = sorted((root / "tables").glob("*.yaml"))
    if not files:
        raise ConfigError(f"nenhum arquivo em {root / 'tables'}")
    tables, errors = [], []
    for path in files:
        name = f"tables/{path.name}"
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            tables.append(parse_table(name, data, origin, prefix, defaults, views))
        except yaml.YAMLError as exc:
            errors.append(f"{name}: YAML inválido ({exc.__class__.__name__})")
        except ConfigError as exc:
            errors.append(str(exc))
    names = [t.glue_table for t in tables]
    errors += [f"tabela Glue repetida em dois arquivos: {n}" for n in sorted({n for n in names if names.count(n) > 1})]
    if errors:
        raise ConfigError("\n".join(errors))
    return tables


def readme(table: Table, origin: str) -> str:
    """Texto exibido na página do asset."""
    lines = [
        table.description, "",
        f"- **Dono:** {table.owner}",
        f"- **Domínio:** {table.domain}",
        f"- **Classificação:** {table.classification}",
        f"- **Origem:** {origin} (`{table.file}`)",
    ]
    if table.frequency:
        lines.append(f"- **Frequência de atualização:** {FREQUENCIES[table.frequency]}")
    if any(c["personal"] is not None for c in table.columns):
        names = [c["name"] for c in table.columns if c["personal"]]
        lines.append(f"- **Dados pessoais:** {', '.join(names) or 'nenhum'}")
    if table.keys:
        lines.append(f"- **Chave:** {', '.join(table.keys)}")
    if table.partition_by:
        lines.append(f"- **Particionada por:** {table.partition_by}")
    lines += ["", "| Coluna | Tipo | Dado pessoal | Descrição |", "|---|---|---|---|"]
    mark = {True: "sim", False: "não", None: "-"}
    lines += [f"| {c['name']} | {c['type']} | {mark[c['personal']]} | {c['comment'].replace('|', '/')} |"
              for c in table.columns]
    return "\n".join(lines)[:10240]


def build_forms(asset: dict, table: Table, origin: str) -> list[dict]:
    """Mantém os formulários do asset e atualiza os de metadados de negócio."""
    forms = {
        f["formName"]: {"formName": f["formName"], "typeIdentifier": f["typeName"],
                        "typeRevision": f["typeRevision"], "content": f["content"]}
        for f in asset.get("formsOutput", [])
    }

    common = forms.setdefault(COMMON_FORM, {
        "formName": COMMON_FORM, "typeIdentifier": "amazon.datazone.AssetCommonDetailsFormType", "content": "{}"})
    content = json.loads(common.get("content") or "{}")
    content.update(summary=table.description, readMe=readme(table, origin))
    common["content"] = json.dumps(content, ensure_ascii=False)

    # descrição por coluna: só para colunas que existem na tabela Glue
    glue_form = forms.get("GlueTableForm") or forms.get("GlueViewForm")  # view tem formulário próprio
    existing = {}
    if glue_form:
        existing = {c["columnName"].lower(): c["columnName"]
                    for c in json.loads(glue_form["content"]).get("columns", [])}
    comments = table.technical | {c["name"].lower(): c["comment"] + (PERSONAL_MARK if c["personal"] else "")
                                  for c in table.columns if c["comment"]}
    described = [{"columnIdentifier": existing[name], "description": text}
                 for name, text in comments.items() if name in existing]
    if described:
        form = forms.setdefault(COLUMN_FORM, {
            "formName": COLUMN_FORM, "typeIdentifier": "amazon.datazone.ColumnBusinessMetadataFormType"})
        form["content"] = json.dumps({"columnsBusinessMetadata": described}, ensure_ascii=False)
    return list(forms.values())


def _contents(forms: list[dict]) -> dict:
    return {f["formName"]: json.loads(f.get("content") or "{}") for f in forms}


def find_asset(client, domain: str, project: str, database: str, glue_table: str) -> str:
    """O identificador externo é arn:...:table/<database>/<tabela>[.<id do projeto>]."""
    wanted = f":table/{database}/{glue_table}"
    request = {"domainIdentifier": domain, "owningProjectIdentifier": project,
               "searchScope": "ASSET", "searchText": glue_table}
    while True:
        page = client.search(**request)
        for item in page.get("items", []):
            asset = item.get("assetItem") or {}
            external = asset.get("externalIdentifier", "")
            tail = external.partition(wanted)[2]
            if wanted in external and (tail == "" or tail.startswith(".")):
                return asset["identifier"]
        if not page.get("nextToken"):
            raise dz.SyncError(f"asset da tabela {database}.{glue_table} não encontrado no projeto; "
                               "confira se o data source inclui esse database")
        request["nextToken"] = page["nextToken"]


def update_asset(client, domain: str, asset_id: str, table: Table, origin: str,
                 sleep=time.sleep, attempts: int = 40) -> str:
    """Grava os metadados numa revisão nova e publica. Retorna 'atualizado' ou 'sem mudança'."""
    asset = client.get_asset(domainIdentifier=domain, identifier=asset_id)
    forms = build_forms(asset, table, origin)
    if (asset.get("description") == table.description
            and _contents(forms) == _contents(build_inputs(asset))
            and (asset.get("listing") or {}).get("listingStatus") == "ACTIVE"):
        return "sem mudança"

    request = {"domainIdentifier": domain, "identifier": asset_id, "name": asset["name"],
               "description": table.description, "formsInput": forms}
    if asset.get("glossaryTerms"):
        request["glossaryTerms"] = asset["glossaryTerms"]
    revision = client.create_asset_revision(**request)["revision"]
    change = client.create_listing_change_set(domainIdentifier=domain, entityIdentifier=asset_id,
                                              entityType="ASSET", entityRevision=revision, action="PUBLISH")
    status = change.get("status")
    for _ in range(attempts):
        if status == "ACTIVE":
            return "atualizado"
        sleep(3)
        status = client.get_listing(domainIdentifier=domain, identifier=change["listingId"],
                                    listingRevision=change["listingRevision"]).get("status")
    raise dz.SyncError(f"a publicação do asset {asset['name']} não ficou ACTIVE (status {status})")


def build_inputs(asset: dict) -> list[dict]:
    return [{"formName": f["formName"], "content": f.get("content")} for f in asset.get("formsOutput", [])]


def wait_glue_tables(glue, database: str, tables: list[Table], timeout: float, poll: float = 30,
                     sleep=time.sleep, clock=time.monotonic) -> None:
    """A tabela é criada pelo deploy da origem, que pode terminar depois deste pipeline começar."""
    deadline = clock() + timeout
    pending = [t.glue_table for t in tables]
    while True:
        missing = []
        for name in pending:
            try:
                glue.get_table(DatabaseName=database, Name=name)
            except glue.exceptions.EntityNotFoundException:
                missing.append(name)
        if not missing:
            return
        if clock() >= deadline:
            raise dz.SyncError(f"tabelas não encontradas no Glue ({database}): {', '.join(missing)}. "
                               "Faça o deploy da origem e execute o pipeline de novo")
        print(f"aguardando no Glue: {', '.join(missing)}", flush=True)
        pending = missing
        sleep(poll)


def personal_columns(table: Table, columns: list[str] = ()) -> set:
    """Colunas marcadas no arquivo e, no RAW, as técnicas que carregam o item inteiro.

    Sem glue_database_visao, o RAW é reconhecido pelas colunas da própria tabela (newimage/oldimage).
    """
    marked = {c["name"].lower() for c in table.columns if c["personal"]}
    technical = table.technical
    if not technical and {"newimage", "oldimage"} & {name.lower() for name in columns}:
        technical = raw_columns(table)
    return marked | {name for name, text in technical.items() if text.endswith(PERSONAL_MARK)}


def table_columns(glue, database: str, name: str) -> list[str]:
    table = glue.get_table(DatabaseName=database, Name=name)["Table"]
    columns = table["StorageDescriptor"]["Columns"] + table.get("PartitionKeys", [])
    return [c["Name"] for c in columns]


def apply_column_filter(client, domain: str, asset_id: str, columns: list[str], hidden: set) -> str:
    """Cria ou atualiza o filtro que libera o asset sem as colunas pessoais.

    O filtro não bloqueia nada sozinho: quem aprova a assinatura precisa escolhê-lo.
    Um filtro existente nunca é apagado aqui, porque pode estar em uso por uma assinatura.
    """
    visible = [name for name in columns if name.lower() not in hidden]
    if len(visible) == len(columns):
        return "sem coluna pessoal"
    if not visible:
        raise dz.SyncError(f"asset {asset_id}: todas as colunas são pessoais, o filtro ficaria vazio")

    asset = {"domainIdentifier": domain, "assetIdentifier": asset_id}
    existing, request = None, dict(asset)
    while existing is None:
        page = client.list_asset_filters(**request)
        existing = next((f["id"] for f in page.get("items", []) if f["name"] == PERSONAL_FILTER), None)
        if not page.get("nextToken"):
            break
        request["nextToken"] = page["nextToken"]

    configuration = {"columnConfiguration": {"includedColumnNames": visible}}
    if existing is None:
        result = client.create_asset_filter(**asset, name=PERSONAL_FILTER, configuration=configuration,
                                            description="Libera a tabela sem as colunas com dado pessoal")
        action = "criado"
    else:
        current = client.get_asset_filter(**asset, identifier=existing)
        included = current["configuration"].get("columnConfiguration", {}).get("includedColumnNames", [])
        if set(included) == set(visible) and current.get("status") != "INVALID":
            return "sem mudança"
        result = client.update_asset_filter(**asset, identifier=existing, configuration=configuration)
        action = "atualizado"
    if result.get("status") == "INVALID":
        raise dz.SyncError(f"filtro {PERSONAL_FILTER} inválido: {result.get('errorMessage', 'sem detalhe')}")
    return action


def datazone_client(region: str, role_arn: str):
    """Assume a role da conta de governança. Sem role (execução manual), usa a credencial atual."""
    import boto3
    from botocore.config import Config

    config = Config(retries={"max_attempts": 8, "mode": "adaptive"})
    if not role_arn:
        return boto3.client("datazone", region_name=region, config=config)
    credentials = boto3.client("sts", region_name=region).assume_role(
        RoleArn=role_arn, RoleSessionName="datazone-metadados", DurationSeconds=3600)["Credentials"]
    return boto3.client("datazone", region_name=region, config=config,
                        aws_access_key_id=credentials["AccessKeyId"],
                        aws_secret_access_key=credentials["SecretAccessKey"],
                        aws_session_token=credentials["SessionToken"])


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"variável de ambiente {name} não definida")
    return value


def raw_columns(table: Table) -> dict:
    """No RAW o item vem inteiro em JSON: essas colunas carregam o dado pessoal da tabela."""
    personal = {c["name"].lower() for c in table.columns if c["personal"]}
    marked = ["newimage", "oldimage"] if personal else []
    if personal & {k.lower() for k in table.keys}:
        marked.append("keys")
    return RAW_COLUMNS | {name: RAW_COLUMNS[name] + PERSONAL_MARK for name in marked}


def targets(database: str, view_database: str, table: Table) -> list[tuple[str, Table]]:
    """Assets que recebem os metadados: a tabela e, se a origem tiver, a visão tipada."""
    if not view_database:
        return [(database, table)]
    return [(database, replace(table, technical=raw_columns(table))),
            (view_database, replace(table, glue_table=table.view, technical=VIEW_COLUMNS))]


def publish(tables: list[Table], origin: str) -> None:
    import boto3

    cfg = dz.yamldecode_config()
    database = _env("GLUE_DATABASE")
    domain, role = _env("DATAZONE_DOMAIN_ID"), os.environ.get("DATAZONE_SYNC_ROLE_ARN", "").strip()
    glue = boto3.client("glue", region_name=os.environ.get("GLUE_REGIAO") or cfg["region"])
    view_database = os.environ.get("GLUE_DATABASE_VISAO", "").strip()
    timeout = float(os.environ.get("ESPERA_GLUE_SEGUNDOS") or 1800)
    wait_glue_tables(glue, database, tables, timeout)
    if view_database:
        wait_glue_tables(glue, view_database, [replace(t, glue_table=t.view) for t in tables], timeout)

    client = datazone_client(cfg["region"], role)
    project, data_source = dz.resolve(client, domain, database, os.environ.get("DATAZONE_PROJECT_ID", "").strip(),
                                      os.environ.get("DATAZONE_PROJECT", "").strip(),
                                      os.environ.get("DATAZONE_DATA_SOURCE_ID", "").strip())
    print(f"projeto {project}, data source {data_source}")
    summary = dz.sync(client, domain, data_source, cfg["sync"]["timeout_seconds"], cfg["sync"]["poll_seconds"])
    print(f"data source executado ({summary})")
    filtering = cfg.get("datazone", {}).get("filtro_dado_pessoal") is True
    for name, table in (item for t in tables for item in targets(database, view_database, t)):
        asset_id = find_asset(client, domain, project, name, table.glue_table)
        print(f"{name}.{table.glue_table}: {update_asset(client, domain, asset_id, table, origin)}", flush=True)
        if filtering:
            columns = table_columns(glue, name, table.glue_table)
            result = apply_column_filter(client, domain, asset_id, columns, personal_columns(table, columns))
            print(f"{name}.{table.glue_table}: filtro {PERSONAL_FILTER} {result}", flush=True)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv not in (["validar"], ["publicar"]):
        print("uso: publicar_metadados.py validar | publicar")
        return 2
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        origin = _env("ORIGEM_NOME")
        defaults = {key: os.environ.get(f"PADRAO_{key.upper()}", "") for key in ("owner", "domain", "classification")}
        views = bool(os.environ.get("GLUE_DATABASE_VISAO", "").strip())
        tables = load_tables(Path(_env("ORIGEM_DIR")), origin, os.environ.get("TABELA_PREFIXO", ""), defaults, views)
        print(f"{len(tables)} arquivo(s) válido(s): {', '.join(t.glue_table for t in tables)}")
        if argv == ["publicar"]:
            publish(tables, origin)
    except (ConfigError, dz.SyncError, BotoCoreError, ClientError) as exc:
        print(f"ERRO: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
